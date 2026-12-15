import contextlib
import os
import signal
import sys
import threading
import time
import uuid
from functools import wraps
from pathlib import Path
from typing import Optional, Iterator, Callable

import readchar
import soundfile as sf
from ffmpeg import FFmpeg
from langdetect import DetectorFactory

from src.core.sources.text import chunk_text
from src.core.audio import omlx
from src.core.audio.metadata import AudioMetadata
from src.core.audio.player import AudioPlayer
from src.core.config import (
    TTS_MODEL, TTS_STREAMING_QUALITY,
    INTRO_LEAD_S, INTRO_FADE_S, INTRO_BED_LEVEL, INTRO_VOICE_LEVEL,
    INTRO_TAIL_HOLD_S, INTRO_TAIL_FADE_S, INTRO_GAP_S,
)
from src.core.errors import ConfigError, ConversionCancelled, SynthesisError
from src.core.logger import escape, logger
from src.core.naming import strip_title_prefix
from src.core.audio.tagging import write_id3_tags
from src.core.audio.cache import cache_path, entradilla_path, evict_cache, write_cached_audio

DetectorFactory.seed = 0

def _check_cancelled(should_cancel: Optional[Callable[[], bool]]) -> None:
    if should_cancel is not None and should_cancel():
        raise ConversionCancelled("Conversion cancelled")


def build_entradilla(
        title: str,
        clip_path: Path,
        model_name: str,
        sample_rate: Optional[int] = None,
        ref_audio=None,
        ref_text: Optional[str] = None,
        lead_s: float = INTRO_LEAD_S,
        fade_s: float = INTRO_FADE_S,
        bed_level: float = INTRO_BED_LEVEL,
        voice_level: float = INTRO_VOICE_LEVEL,
        tail_hold_s: float = INTRO_TAIL_HOLD_S,
        tail_fade_s: float = INTRO_TAIL_FADE_S,
        gap_s: float = INTRO_GAP_S,
        use_cache: bool = True,
        should_cancel: Optional[Callable[[], bool]] = None,
        **gen_kwargs,
) -> Path:
    """Build a musical intro ("entradilla") that speaks ``title`` over ``clip_path``.

    Timeline of the returned segment (all mixed down to ``sample_rate`` mono so
    it concatenates cleanly with the article body chunks):

      1. ``lead_s`` seconds of the clip at 100%.
      2. the clip ducks down to ``bed_level`` over ``fade_s`` while the
         synthesized title plays on top (the classic voiceover "ducking").
      3. once the title ends, *if the clip is still playing* it swells back to
         full, plays for ``tail_hold_s`` seconds and fades to 0% over
         ``tail_fade_s``. The clip is **never looped** — if it runs out earlier,
         the intro simply ends there.
      4. ``gap_s`` of silence separates the intro from the article body.

    The title is synthesized and cached like any other chunk.
    """
    _check_cancelled(should_cancel)
    logger.info(
        "🎼  Generating intro (entradilla) — title: "
        f"[bold]{escape(title)}[/] — clip: {escape(clip_path.name)}")

    # 1. Synthesize the spoken title using the regular (one-off) synthesis path.
    vo_path = cached_generate(
        title, model_name,
        ref_audio_path=ref_audio, ref_text=ref_text,
        use_cache=use_cache,
        **({"should_cancel": should_cancel} if should_cancel is not None else {}),
        **gen_kwargs,
    )
    _check_cancelled(should_cancel)
    vo_info = sf.info(str(vo_path))
    sample_rate = sample_rate or vo_info.samplerate
    vo_dur = vo_info.frames / vo_info.samplerate

    # Deterministic cache path for the mixed intro.
    out_path = entradilla_path(
        title, str(clip_path), model_name, str(ref_audio), sample_rate,
        lead_s, fade_s, bed_level, voice_level, tail_hold_s, tail_fade_s, gap_s,
        ref_text, str(vo_path), sorted(gen_kwargs.items()),
    )
    if use_cache and out_path.exists():
        logger.debug(
        f"🗂️  Reusing cached entradilla: [italic cyan]{escape(str(out_path))}[/]")
        return out_path

    # Timeline anchors.
    duck_end = lead_s + fade_s                  # music fully ducked from here
    voice_end = lead_s + vo_dur                 # title finishes here
    rise_s = min(0.3, tail_hold_s)              # quick un-duck to avoid a click
    rise_end = voice_end + rise_s               # back to full here
    hold_end = voice_end + tail_hold_s          # full-volume tail ends here
    music_end = hold_end + tail_fade_s          # music faded out by here (hard cap)
    lead_ms = int(lead_s * 1000)

    # Piecewise music volume automation (values escaped: commas separate filters).
    # After the title: swell bed->full, hold full, then fade full->0. If the clip
    # ends before any of these points, ffmpeg just stops — we never loop it.
    volume_expr = (
        f"if(lt(t,{lead_s}),1,"
        f"if(lt(t,{duck_end}),1-(1-{bed_level})*(t-{lead_s})/{fade_s},"
        f"if(lt(t,{voice_end}),{bed_level},"
        f"if(lt(t,{rise_end}),{bed_level}+(1-{bed_level})*(t-{voice_end})/{rise_s},"
        f"if(lt(t,{hold_end}),1,"
        f"if(lt(t,{music_end}),1-(t-{hold_end})/{tail_fade_s},0))))))"
    ).replace(",", "\\,")

    fmt = f"aformat=sample_rates={sample_rate}:channel_layouts=mono"
    filter_complex = (
        f"[0:a]{fmt},volume=volume={volume_expr}:eval=frame,"
        f"atrim=0:{music_end}[music];"
        f"[1:a]{fmt},adelay={lead_ms}:all=1,volume={voice_level}[vo];"
        f"[music][vo]amix=inputs=2:duration=longest:normalize=0,"
        f"apad=pad_dur={gap_s}[out]"
    )

    logger.debug(
        f"entradilla: lead {lead_s}s | duck->{bed_level} over {fade_s}s | "
        f"title {vo_dur:.1f}s | tail {tail_hold_s}s + fade {tail_fade_s}s | "
        f"gap {gap_s}s (music capped at {music_end:.1f}s, no loop)")

    _check_cancelled(should_cancel)
    staging = out_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        (
            FFmpeg()
            .option("y")
            .input(str(clip_path))  # never looped: if it ends, the intro ends
            .input(str(vo_path))
            .output(str(staging), {"f": "flac", "filter_complex": filter_complex, "map": "[out]"})
            .execute()
        )
        _check_cancelled(should_cancel)
        staging.replace(out_path)
    finally:
        staging.unlink(missing_ok=True)
    return out_path


def audiobook(
        text: str,
        # audio generation params
        model_name: str = TTS_MODEL,
        ref_audio=None,
        ref_text: Optional[str] = None,
        # file management params
        audio_format: str = "mp3",
        output_dir: Optional[str] = './',
        output_file: Optional[Path] = None,
        metadata: Optional[AudioMetadata] = None,
        progress_callback: Optional[Callable[[dict], None]] = None,
        separators=None,
        # optional musical intro (entradilla) prepended before the article body
        intro_clip: Optional[Path] = None,
        intro_title: Optional[str] = None,
        intro_text_prefix: Optional[str] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
        stop_event: Optional[threading.Event] = None,
        # keyword args for the model
        **gen_kwargs
) -> Path:
    if stop_event is not None:
        requested = should_cancel

        def should_cancel() -> bool:
            return stop_event.is_set() or (requested is not None and requested())
    _check_cancelled(should_cancel)
    cancellation = {"should_cancel": should_cancel} if should_cancel is not None else {}
    logger.info('🛠️  Generating audiobook')
    metadata = metadata or AudioMetadata(title="")
    audio_chunk_paths: list[Path] = []

    # Prepend the musical intro (entradilla), synthesizing the spoken title as a
    # separate chunk.
    if intro_clip is not None:
        title = (intro_title or metadata.title or "").strip()
        if title:
            try:
                intro_path = build_entradilla(
                    title=title,
                    clip_path=Path(intro_clip),
                    model_name=model_name,
                    ref_audio=ref_audio, ref_text=ref_text, **cancellation, **gen_kwargs,
                )
                audio_chunk_paths.append(intro_path)
                text = strip_title_prefix(
                    text, intro_text_prefix if intro_text_prefix is not None else title)
            except (ConversionCancelled, ConfigError, SynthesisError):
                raise
            except Exception as exc:  # A broken music bed need not block narration.
                logger.error(f"⚠️  Skipping intro (entradilla): {exc}")
        else:
            logger.warning("⚠️  No title available for the intro (entradilla); skipping")

    _check_cancelled(should_cancel)
    audio_chunk_paths.extend(generate_audio(
        text=text, model_name=model_name, ref_audio_path=ref_audio, ref_text=ref_text,
        progress_callback=progress_callback, separators=separators,
        **cancellation, **gen_kwargs,
    ))

    _check_cancelled(should_cancel)
    if not audio_chunk_paths:
        raise SynthesisError("No text to synthesize")
    if output_file is None:
        output_file = Path(
            f'{output_dir}/{metadata.date} — {metadata.artist} — {metadata.title}'
            f'.{audio_format}')
    Path(output_file).parent.mkdir(parents=True, exist_ok=True)
    logger.info(f'💾  Writing to file: {output_file}')
    ffmpeg_cmd = FFmpeg().option("y")
    for p in audio_chunk_paths:
        ffmpeg_cmd = ffmpeg_cmd.input(str(p))
    # Publish only complete, tagged files, preserving any existing chapter.
    staging = Path(output_file).with_name(
        f".{Path(output_file).stem}.{uuid.uuid4().hex}.part.{audio_format}")
    try:
        _check_cancelled(should_cancel)
        (
            ffmpeg_cmd
            .output(
                staging,
                {
                    "filter_complex": f"concat=n={len(audio_chunk_paths)}:v=0:a=1[out]",
                    "map": "[out]",
                    "b:a": TTS_STREAMING_QUALITY,
                },
            )
            .execute()
        )
        if audio_format == "mp3":
            logger.info('🏷️  Writing ID3 tags')
            write_id3_tags(staging, metadata)
        else:
            raise ValueError(f"Unsupported audio format: {audio_format}")
        _check_cancelled(should_cancel)
        staging.replace(output_file)
    finally:
        staging.unlink(missing_ok=True)
    return output_file


def speech(
        text: str,
        model_name: str = TTS_MODEL,
        ref_audio=None,
        ref_text: Optional[str] = None,
        intro_clip: Optional[Path] = None,
        intro_title: Optional[str] = None,
        **gen_kwargs
) -> None:
    logger.info('🔈  Reading text')

    def chunks() -> Iterator[Path]:
        intro_text = (intro_title or "").strip()
        body = text
        if intro_clip is not None and intro_text:
            try:
                intro_path = build_entradilla(
                    title=intro_text, clip_path=Path(intro_clip),
                    model_name=model_name,
                    ref_audio=ref_audio, ref_text=ref_text, **gen_kwargs,
                )
            except (ConfigError, SynthesisError):
                raise
            except Exception as exc:
                logger.error(f"⚠️  Skipping intro (entradilla): {exc}")
            else:
                yield intro_path
                body = strip_title_prefix(text, intro_text)
        yield from generate_audio(body, model_name, ref_audio, ref_text, **gen_kwargs)

    player = AudioPlayer()
    try:
        with keyboard_listener(player):
            for path in chunks():
                samples, sample_rate = sf.read(path, dtype="float32")
                player.queue_audio(samples, sample_rate=sample_rate)
            player.wait_for_drain()
    finally:
        player.stop()


def generate_audio(
        text: str,
        model_name: str = TTS_MODEL,
        ref_audio_path: Optional[Path] = None,
        ref_text: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
        progress_callback: Optional[Callable[[dict], None]] = None,
        separators=None,
        should_cancel: Optional[Callable[[], bool]] = None,
        **gen_kwargs,
) -> Iterator[Path]:
    """Generate cached chunks. ``should_cancel`` raises at chunk boundaries;
    legacy stream/player ``stop_event`` callers retain silent early termination."""
    _check_cancelled(should_cancel)
    if stop_event is not None and stop_event.is_set():
        return
    logger.info("🟢  Generating audio")
    chunk_kwargs = {"separators": separators} if separators is not None else {}
    chunks = [chunk for chunk in chunk_text(text, **chunk_kwargs) if chunk]
    total_chars = sum(map(len, chunks))
    consumed_chars = 0
    start_time = time.time()
    for i, text_chunk in enumerate(chunks):
        _check_cancelled(should_cancel)
        if stop_event is not None and stop_event.is_set():
            logger.info("🛑  Audio generation stopped by request")
            return
        audio_chunk_file = cached_generate(
            text_chunk, model_name,
            ref_audio_path=ref_audio_path, ref_text=ref_text,
            **({"should_cancel": should_cancel} if should_cancel is not None else {}),
            **gen_kwargs,
        )
        _check_cancelled(should_cancel)
        if stop_event is not None and stop_event.is_set():
            return
        consumed_chars += len(text_chunk)
        elapsed_time = time.time() - start_time
        percent = consumed_chars * 100 / total_chars
        eta = (elapsed_time / consumed_chars) * (total_chars - consumed_chars)
        eta_formatted = time.strftime('%H:%M:%S', time.gmtime(eta))
        header = escape(f"▶️  [#{i + 1} | {round(percent)}% | ETA: {eta_formatted}]")
        logger.info(
            f'[bold green]{header}[/] —— [italic bright_black]{escape(text_chunk)}[/]')
        _report_progress(
            progress_callback, chunk=i + 1, percent=percent, eta_s=eta)
        _check_cancelled(should_cancel)
        yield audio_chunk_file


_generation_lock = threading.RLock()


def _serialized_generation(function):
    """Serialize cache fills so simultaneous callers can reuse a completed chunk."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _generation_lock:
            return function(*args, **kwargs)
    return wrapped


@_serialized_generation
def cached_generate(
        text: str,
        model_name: str = TTS_MODEL,
        ref_audio_path: Optional[Path] = None,
        ref_text: Optional[str] = None,
        use_cache: bool = True,
        should_cancel: Optional[Callable[[], bool]] = None,
        **gen_kwargs,
) -> Path:
    _check_cancelled(should_cancel)
    url = omlx.speech_url()
    reference = omlx.read_reference(ref_audio_path, ref_text)
    cache_file = cache_path(str(url), text, model_name, reference, ref_text, gen_kwargs)
    logger.debug(f"🗂️  Cache file: [italic cyan]{escape(str(cache_file))}[/]")
    _check_cancelled(should_cancel)
    if use_cache and cache_file.exists():
        return cache_file
    samples, sample_rate = omlx.synthesize(url, model_name, text, reference, ref_text, gen_kwargs)
    # Keep a completed chunk if cancellation was requested during the HTTP call.
    write_cached_audio(cache_file, samples, sample_rate)
    _check_cancelled(should_cancel)
    evict_cache()
    return cache_file


def _report_progress(
        progress_callback: Optional[Callable[[dict], None]],
        chunk: int,
        percent: float,
        eta_s: float,
) -> None:
    """Emit a progress event, never letting a bad callback abort generation."""
    if progress_callback is None:
        return
    try:
        progress_callback({
            "chunk": chunk,
            "percent": round(percent, 1),
            "eta_seconds": round(eta_s, 1),
            "eta": time.strftime('%H:%M:%S', time.gmtime(eta_s)),
        })
    except ConversionCancelled:
        raise
    except Exception as e:
        logger.error(f"⚠️  Error in progress callback: {e}")


@contextlib.contextmanager
def keyboard_listener(player: AudioPlayer):
    # PyCharm/CI runners may not expose a TTY, so key reading is unavailable.
    if not sys.stdin.isatty():
        logger.warning("⚠️  Warning: TTY not available, keybindings not available")
        yield
        return

    stop = threading.Event()

    def _listen():
        while not stop.is_set():
            ch = readchar.readkey()
            if ch == readchar.key.CTRL_C or ch == 'q':
                logger.info("🛑  Exiting...")
                os.kill(os.getpid(), signal.SIGINT)
            elif ch == readchar.key.SPACE:
                player.toggle_pause()
            elif ch == readchar.key.LEFT:
                player.skip_back()
            elif ch == readchar.key.RIGHT:
                player.skip_forward()
            elif ch == readchar.key.UP:
                player.speed += 0.1
            elif ch == readchar.key.DOWN:
                player.speed -= 0.1

    t = threading.Thread(target=_listen, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join(timeout=0.5)
