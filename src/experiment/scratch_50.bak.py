from frozendict import frozendict
from ffmpeg import FFmpeg

import soundfile as sf

from src.core.audio.audio import (
    cached_generate,
    keyboard_listener,
)
from src.core.audio.metadata import AudioMetadata
from src.core.audio.player import AudioPlayer
from src.core.config import (
    AUDIOBOOK_OUTPUT_PATH,
    PODCAST_OUTPUT_PATH,
    TTS_CACHE_FOLDER,
    TTS_STREAMING_QUALITY,
    TTS_SYNTH_QUEUE_SIZE,
)
from src.core.sources.epub import EpubBook
from src.core.logger import logger
from src.core.naming import safe_filename
from src.core.audio.tagging import write_id3_tags
from src.core.sources.text import chunk_text, text_factory
from src.core.audio.cache import _digest


import argparse
import re
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from queue import Empty, PriorityQueue, Queue
from typing import Any, Callable, Iterator, Mapping, Sequence



@dataclass(frozen=True, kw_only=True)
class MusicalSegmentConfig:
    lead_s: float = 3.0
    fade_s: float = 0.8
    bed_level: float = 0.15
    voice_level: float = 1.0
    tail_hold_s: float = 1.0
    tail_fade_s: float = 2.0
    gap_s: float = 1.5


@dataclass(frozen=True, kw_only=True)
class SynthParams:
    """Model configuration shared by compatible synthesis jobs."""

    model_name: str
    ref_audio_path: Path | None
    ref_text: str | None
    use_cache: bool = True
    gen_kwargs: Mapping[str, Any] = field(default_factory=dict)

    def compatibility_key(self) -> str:
        """Identifies jobs that have compatible parameters and can be batched together."""
        return _digest(
            self.model_name,
            self.ref_audio_path,
            self.ref_text,
            self.use_cache,
            sorted(self.gen_kwargs.items()),
        )



@dataclass(frozen=True, kw_only=True)
class TextJob:
    """Data-only leaf operation. Priority follows playback order."""

    text: str
    synth_params: SynthParams
    priority: int
    id: int = field(default_factory=count().__next__)


@dataclass(frozen=True, kw_only=True)
class MusicalBundleJob:
    """Composition operation: mix an already synthesized child with music."""

    voice: TextJob
    background: Path
    config: MusicalSegmentConfig


@dataclass(frozen=True, kw_only=True)
class ConcatJob:
    """Composition operation: concatenate child outputs in declared order."""

    children: tuple["PlanJob", ...]


PlanJob = TextJob | MusicalBundleJob | ConcatJob

@dataclass(frozen=True)
class JobResult:
    job: TextJob
    path: Path | None = None
    error: BaseException | None = None


def concat_audio(output_file: Path, audio_chunk_paths: Sequence[Path]) -> None:
    if not audio_chunk_paths:
        raise ValueError("Cannot concatenate an empty audio sequence")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_cmd = FFmpeg().option("y")
    for path in audio_chunk_paths:
        ffmpeg_cmd = ffmpeg_cmd.input(str(path))
    (
        ffmpeg_cmd.output(
            str(output_file),
            {
                "filter_complex": f"concat=n={len(audio_chunk_paths)}:v=0:a=1[out]",
                "map": "[out]",
                "b:a": TTS_STREAMING_QUALITY,
            },
        ).execute()
    )


def transcode_audio(
    source: Path, output_file: Path, quality: str = TTS_STREAMING_QUALITY
) -> None:
    """Re-encode a single already-rendered file without the concat filter graph."""
    output_file.parent.mkdir(parents=True, exist_ok=True)
    (
        FFmpeg()
        .option("y")
        .input(str(source))
        .output(str(output_file), {"b:a": quality})
        .execute()
    )


def bundle_musical_segment(
    segment: Path,
    background: Path,
    output: Path,
    config: MusicalSegmentConfig,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    segment_info = sf.info(str(segment))
    duck_end = config.lead_s + config.fade_s
    voice_end = config.lead_s + segment_info.duration
    rise_s = min(0.3, config.tail_hold_s)
    rise_end = voice_end + rise_s
    hold_end = voice_end + config.tail_hold_s
    music_end = hold_end + config.tail_fade_s
    lead_ms = int(config.lead_s * 1000)
    volume_expr = (
        f"if(lt(t,{config.lead_s}),1,"
        f"if(lt(t,{duck_end}),1-(1-{config.bed_level})*(t-{config.lead_s})/{config.fade_s},"
        f"if(lt(t,{voice_end}),{config.bed_level},"
        f"if(lt(t,{rise_end}),{config.bed_level}+(1-{config.bed_level})*(t-{voice_end})/{rise_s},"
        f"if(lt(t,{hold_end}),1,"
        f"if(lt(t,{music_end}),1-(t-{hold_end})/{config.tail_fade_s},0))))))"
    ).replace(",", "\\,")
    fmt = f"aformat=sample_rates={segment_info.samplerate}:channel_layouts=mono"
    filter_complex = (
        f"[0:a]{fmt},volume=volume={volume_expr}:eval=frame,atrim=0:{music_end}[music];"
        f"[1:a]{fmt},adelay={lead_ms}:all=1,volume={config.voice_level}[voice];"
        f"[music][voice]amix=inputs=2:duration=longest:normalize=0,"
        f"apad=pad_dur={config.gap_s}[out]"
    )
    (
        FFmpeg()
        .option("y")
        .input(str(background))
        .input(str(segment))
        .output(str(output), {"filter_complex": filter_complex, "map": "[out]"})
        .execute()
    )


def text_jobs(job: PlanJob) -> Iterator[TextJob]:
    if isinstance(job, TextJob):
        yield job
    elif isinstance(job, MusicalBundleJob):
        yield job.voice
    else:
        for child in job.children:
            yield from text_jobs(child)


def part_jobs(job: PlanJob) -> Iterator[PlanJob]:
    """Yield renderable part units (leaf/musical) in playback order.

    Recurses through ``ConcatJob`` grouping so a whole ``Production`` plan
    flattens to the same ordered part stream a single segment would emit.
    """
    if isinstance(job, ConcatJob):
        for child in job.children:
            yield from part_jobs(child)
    else:
        yield job


def execute_plan(job: PlanJob, paths: Mapping[int, Path]) -> Path:
    """Resolve a composition op into one rendered file, given synthesized leaf paths.

    Recurses through the plan tree; leaf ``TextJob``s look up their already
    synthesized path, ``MusicalBundleJob``/multi-child ``ConcatJob`` render to
    the cache, and a single-child ``ConcatJob`` short-circuits to its child.
    """
    if isinstance(job, TextJob):
        return paths[job.id]
    if isinstance(job, MusicalBundleJob):
        voice_path = execute_plan(job.voice, paths)
        output_path = (
            TTS_CACHE_FOLDER / f"{_digest(voice_path, job.background, job.config)}.flac"
        )
        if not output_path.exists():
            bundle_musical_segment(voice_path, job.background, output_path, job.config)
        return output_path
    child_paths = [execute_plan(child, paths) for child in job.children]
    if len(child_paths) == 1:
        return child_paths[0]
    output_path = TTS_CACHE_FOLDER / f"{_digest(*child_paths)}.flac"
    if not output_path.exists():
        concat_audio(output_path, child_paths)
    return output_path


class Scheduler:
    """Threaded priority scheduler. It never waits for jobs to fill a batch."""

    _SENTINEL_PRIORITY = float("inf")

    def __init__(self, batch_size: int, queue_size: int = TTS_SYNTH_QUEUE_SIZE):
        self.batch_size = max(1, batch_size)
        self._jobs: PriorityQueue[tuple[float, int, TextJob | None]] = PriorityQueue(
            queue_size
        )
        self._results: Queue[JobResult | None] = Queue()
        self._sequence = count()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._closed = False

    def synthesize(self, plan: PlanJob) -> dict[int, Path]:
        """Drain a plan to completion; return every leaf job's path by id."""
        paths: dict[int, Path] = {}
        for result in self.stream(plan):
            if result.error is not None:
                raise result.error
            assert result.path is not None
            paths[result.job.id] = result.path
        return paths

    def stream(self, plan: PlanJob) -> Iterator[JobResult]:
        """Yield results as leaf jobs finish; owns the worker lifecycle end to end."""
        jobs = list(text_jobs(plan))
        if not jobs:
            return
        self._start()
        for job in jobs:
            self._submit(job)
        self._close()
        try:
            while True:
                result = self._results.get()
                if result is None:
                    break
                yield result
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Idempotent: stop the worker and unblock any pending caller."""
        self._stop.set()
        self._close()
        if self._worker is not None:
            self._worker.join(timeout=1.0)

    def _start(self) -> None:
        if self._worker is not None:
            return
        self._worker = threading.Thread(
            target=self._run, name="tts-scheduler", daemon=True
        )
        self._worker.start()

    def _submit(self, job: TextJob) -> None:
        if self._closed:
            raise RuntimeError("Scheduler is closed")
        self._jobs.put((job.priority, next(self._sequence), job))

    def _close(self) -> None:
        if not self._closed:
            self._closed = True
            self._jobs.put((self._SENTINEL_PRIORITY, next(self._sequence), None))

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                _, _, head = self._jobs.get()
                if head is None:
                    break
                batch = self._take_ready_compatible_jobs(head)
                self._generate(batch)
        finally:
            self._results.put(None)

    def _take_ready_compatible_jobs(self, head: TextJob) -> list[TextJob]:
        """Take already-ready compatible jobs only; head always starts immediately."""
        batch = [head]
        deferred: list[tuple[float, int, TextJob | None]] = []
        while len(batch) < self.batch_size:
            try:
                item = self._jobs.get_nowait()
            except Empty:
                break
            if item[2] is None:
                deferred.append(item)
                break
            if (
                item[2].synth_params.compatibility_key()
                == head.synth_params.compatibility_key()
            ):
                batch.append(item[2])
            else:
                deferred.append(item)
        for item in deferred:
            self._jobs.put(item)
        return batch

    def _generate(self, batch: Sequence[TextJob]) -> None:
        for job in batch:
            try:
                self._results.put(JobResult(job=job, path=self._generate_single(job)))
            except BaseException as exc:
                self._results.put(JobResult(job=job, error=exc))

    def _generate_single(self, job: TextJob) -> Path:
        params = job.synth_params
        return cached_generate(
            text=job.text,
            model_name=params.model_name,
            ref_audio_path=params.ref_audio_path,
            ref_text=params.ref_text,
            use_cache=params.use_cache,
            **dict(params.gen_kwargs),
        )


@dataclass(kw_only=True)
class AudioNode(ABC):
    @abstractmethod
    def plan(self, synth_params: SynthParams, priority: int = 0) -> PlanJob:
        """Return data describing work; never synthesize from this method."""


@dataclass(kw_only=True)
class AudioPart(AudioNode, ABC):
    pass


@dataclass(kw_only=True)
class TextPart(AudioPart):
    text: str

    def plan(self, synth_params: SynthParams, priority: int = 0) -> TextJob:
        return TextJob(text=self.text, synth_params=synth_params, priority=priority)


@dataclass(kw_only=True)
class MusicalPart(AudioPart):
    background: Path
    text_part: TextPart
    config: MusicalSegmentConfig = field(default_factory=MusicalSegmentConfig)

    def plan(self, synth_params: SynthParams, priority: int = 0) -> MusicalBundleJob:
        return MusicalBundleJob(
            voice=self.text_part.plan(synth_params, priority),
            background=self.background,
            config=self.config,
        )


@dataclass(kw_only=True)
class AudioSegment(AudioNode):
    parts: list[AudioPart]
    metadata: AudioMetadata

    def plan(self, synth_params: SynthParams, priority: int = 0) -> ConcatJob:
        return ConcatJob(
            children=tuple(
                part.plan(synth_params, priority + index)
                for index, part in enumerate(self.parts)
            )
        )


@dataclass(frozen=True)
class SegmentPlan:
    """A segment's plan paired with the metadata that names its output file.

    Keeps naming and audio travelling together, so a consumer never re-joins
    ``segments()`` to ``plan().children`` by index.
    """

    metadata: AudioMetadata
    plan: ConcatJob


@dataclass(kw_only=True)
class Production(AudioNode, ABC):
    output_dir: Path
    audio_format: str = "mp3"

    @abstractmethod
    def segments(self) -> Sequence[AudioSegment]:
        pass

    def segment_plans(
        self, synth_params: SynthParams, priority: int = 0
    ) -> list[SegmentPlan]:
        plans: list[SegmentPlan] = []
        for segment in self.segments():
            plans.append(
                SegmentPlan(
                    metadata=segment.metadata,
                    plan=segment.plan(synth_params, priority),
                )
            )
            priority += len(segment.parts)
        return plans

    def plan(self, synth_params: SynthParams, priority: int = 0) -> ConcatJob:
        return ConcatJob(
            children=tuple(
                sp.plan for sp in self.segment_plans(synth_params, priority)
            )
        )


@dataclass(kw_only=True)
class Podcast(Production):
    segment: AudioSegment

    @classmethod
    def from_content(
        cls,
        text: str,
        metadata: AudioMetadata,
        intro_background_clip: Path | None = None,
        output_dir: Path = PODCAST_OUTPUT_PATH,
    ) -> "Podcast":
        parts: list[AudioPart] = [TextPart(text=part) for part in chunk_text(text)]
        if metadata.title and intro_background_clip is not None:
            parts.insert(
                0,
                MusicalPart(
                    background=intro_background_clip,
                    text_part=TextPart(text=metadata.title),
                ),
            )
        if not parts:
            raise ValueError("Podcast content has no synthesizable text")
        return cls(
            segment=AudioSegment(parts=parts, metadata=metadata), output_dir=output_dir
        )

    def segments(self) -> Sequence[AudioSegment]:
        return [self.segment]


@dataclass(kw_only=True)
class Audiobook(Production):
    chapter_segments: list[AudioSegment]

    @classmethod
    def from_content(
        cls, chapters: Sequence[tuple[str, AudioMetadata]], output_dir: Path
    ) -> "Audiobook":
        segments = [
            AudioSegment(
                parts=[TextPart(text=part) for part in chunk_text(text)],
                metadata=metadata,
            )
            for text, metadata in chapters
        ]
        segments = [segment for segment in segments if segment.parts]
        if not segments:
            raise ValueError("Audiobook has no synthesizable chapters")
        return cls(chapter_segments=segments, output_dir=output_dir)

    def segments(self) -> Sequence[AudioSegment]:
        return self.chapter_segments


ValidationFunction = Callable[[str], bool]


class ProductionFactory:
    """Routes raw input; parsing stays outside concrete production classes."""

    def __init__(self) -> None:
        self.registry: list[
            tuple[ValidationFunction, Callable[[str, Path | None], Production]]
        ] = [
            (
                lambda source: (
                    Path(source).is_file() and Path(source).suffix.lower() == ".epub"
                ),
                self._audiobook,
            ),
            (lambda source: bool(re.match(r"https?://", source)), self._podcast),
            (
                lambda source: (
                    Path(source).is_file() and Path(source).suffix.lower() == ".txt"
                ),
                self._podcast,
            ),
            (lambda source: bool(source.strip()), self._podcast),
        ]

    def create(
        self, source: str, intro_background_clip: Path | None = None
    ) -> Production:
        for validates, assemble in self.registry:
            if validates(source):
                return assemble(source, intro_background_clip)
        raise ValueError("No production matches empty input")

    @staticmethod
    def _podcast(source: str, intro_background_clip: Path | None) -> Podcast:
        text, metadata = text_factory(source)
        return Podcast.from_content(text, metadata, intro_background_clip)

    @staticmethod
    def _audiobook(source: str, _: Path | None) -> Audiobook:
        book = EpubBook(source)
        output_dir = AUDIOBOOK_OUTPUT_PATH / safe_filename(
            book.title or Path(source).stem
        )
        cover = book.extract_cover(output_dir)
        chapters = [
            (chapter.text, book.metadata_for(chapter, cover))
            for chapter in book.content_chapters
        ]
        return Audiobook.from_content(chapters, output_dir)


def render_in_order(
    units: Sequence[PlanJob], scheduler: Scheduler
) -> Iterator[tuple[int, Path]]:
    """Yield ``(index, rendered_path)`` for each unit, in playback order, as ready.

    The deep seam between synthesis and any sink: it owns the paths bookkeeping,
    the ``text_jobs ⊆ done`` readiness check, and the composition resolution, so a
    consumer is a single loop. A unit is emitted only once every earlier unit has
    been emitted, so out-of-order batch completion never reorders output.
    """
    combined = ConcatJob(children=tuple(units))
    paths: dict[int, Path] = {}
    emitted = 0
    for result in scheduler.stream(combined):
        if result.error is not None:
            raise result.error
        assert result.path is not None
        paths[result.job.id] = result.path
        while emitted < len(units):
            required = {job.id for job in text_jobs(units[emitted])}
            if not required.issubset(paths):
                break
            yield emitted, execute_plan(units[emitted], paths)
            emitted += 1


class Consumer(ABC):
    """Strategy interface: turn a planned ``Production`` into output.

    Interchangeable behaviors (``FileWriter`` batches to files, ``Player``
    streams to speakers) so a ``Pipeline`` can bind either one.
    """

    @abstractmethod
    def consume(self, production: Production, synth_params: SynthParams) -> list[Path]:
        """Synthesize the production; return any files written (empty if none)."""


class FileWriter(Consumer):
    def __init__(self, batch_size: int):
        self.batch_size = batch_size

    def consume(self, production: Production, synth_params: SynthParams) -> list[Path]:
        production.output_dir.mkdir(parents=True, exist_ok=True)
        segment_plans = production.segment_plans(synth_params)
        job_count = sum(len(list(text_jobs(sp.plan))) for sp in segment_plans)
        logger.info(
            f"📝  Planned {job_count} synthesis job(s) across "
            f"{len(segment_plans)} segment(s)"
        )
        units = [sp.plan for sp in segment_plans]
        written: list[Path] = []
        for index, rendered in render_in_order(units, Scheduler(self.batch_size)):
            metadata = segment_plans[index].metadata
            output_file = self._output_path(production, metadata)
            transcode_audio(rendered, output_file, TTS_STREAMING_QUALITY)
            if production.audio_format == "mp3":
                write_id3_tags(output_file, metadata)
            logger.info(f"💾  Wrote {output_file}")
            written.append(output_file)
        return written

    @staticmethod
    def _output_path(production: Production, metadata: AudioMetadata) -> Path:
        if isinstance(production, Podcast):
            publisher = safe_filename(
                metadata.album_artist
                or metadata.album
                or metadata.publisher
                or "Podcast"
            )
            date = safe_filename(metadata.date or "no-date")
            title = safe_filename(metadata.title or "untitled")
            return (
                production.output_dir
                / publisher
                / f"{date} — {title}.{production.audio_format}"
            )
        track = safe_filename(metadata.track or "00")
        title = safe_filename(metadata.title or "untitled")
        return production.output_dir / f"{track} — {title}.{production.audio_format}"


class Player(Consumer):
    """Streams rendered parts while the Scheduler synthesizes future parts."""

    def __init__(self, batch_size: int):
        self.batch_size = batch_size

    def consume(self, production: Production, synth_params: SynthParams) -> list[Path]:
        self.play(production, synth_params)
        return []

    def play(self, node: AudioNode, synth_params: SynthParams) -> None:
        """Stream any node — a single ``AudioSegment`` or a whole ``Production``."""
        units = list(part_jobs(node.plan(synth_params)))
        logger.info(f"▶️  Streaming {len(units)} part(s)")
        audio_paths: Queue[Path | BaseException | None] = Queue()
        scheduler = Scheduler(self.batch_size)

        def produce() -> None:
            try:
                for _, rendered in render_in_order(units, scheduler):
                    audio_paths.put(rendered)
            except BaseException as exc:
                audio_paths.put(exc)
            finally:
                audio_paths.put(None)

        producer = threading.Thread(
            target=produce, name="tts-player-producer", daemon=True
        )
        producer.start()
        player = AudioPlayer()
        try:
            with keyboard_listener(player):
                while True:
                    item = audio_paths.get()
                    if item is None:
                        break
                    if isinstance(item, BaseException):
                        raise item
                    audio, sample_rate = sf.read(item, dtype="float32")
                    player.queue_audio(audio, sample_rate=sample_rate)
                player.wait_for_drain()
        finally:
            scheduler.shutdown()
            producer.join(timeout=1.0)
            player.stop()


class Pipeline:
    """Binds a source-routing factory to an interchangeable ``Consumer``.

    Swap the strategy (``FileWriter`` ↔ ``Player``) without touching the
    parse/plan/synthesize stages: ``Pipeline(Player(...)).run(source, params)``.
    """

    def __init__(self, consumer: Consumer, factory: ProductionFactory | None = None):
        self.consumer = consumer
        self.factory = factory or ProductionFactory()

    def run(
        self,
        source: str,
        synth_params: SynthParams,
        intro_background_clip: Path | None = None,
        output_dir: Path | None = None,
    ) -> list[Path]:
        production = self.factory.create(
            source, intro_background_clip=intro_background_clip
        )
        if output_dir is not None:
            production.output_dir = output_dir
        return self.consumer.consume(production, synth_params)


def _build_params(args: argparse.Namespace) -> SynthParams:
    ref_audio: Path | None = args.ref_audio
    ref_text: str | None = args.ref_text
    if args.voice:
        from src.core.audio.voice import resolve_voice

        ref_audio, ref_text = resolve_voice(args.voice)
    gen_kwargs: dict[str, Any] = {}
    for name in ("temperature", "top_p", "top_k", "repetition_penalty"):
        value = getattr(args, name)
        if value is not None:
            gen_kwargs[name] = value
    return SynthParams(
        model_name=args.model,
        ref_audio_path=ref_audio,
        ref_text=ref_text,
        gen_kwargs=frozendict(gen_kwargs),
    )


def build_arg_parser() -> argparse.ArgumentParser:
    from src.core.config import TTS_MODEL, TTS_REF_AUDIO, TTS_REF_TEXT, TTS_VOICE

    parser = argparse.ArgumentParser(
        prog="scratch_50",
        description="Plan-and-synthesize TTS pipeline (podcast or audiobook).",
    )
    parser.add_argument(
        "source",
        nargs="?",
        default="Hola mundo. Este episodio demuestra síntesis por trabajos.",
        help="URL, .txt/.epub file, or literal text.",
    )
    parser.add_argument(
        "-m",
        "--model",
        default=TTS_MODEL,
        help="TTS model name (or set TTS_MODEL).",
    )
    parser.add_argument(
        "-v",
        "--voice",
        default=TTS_VOICE,
        help="Voice name from config.yaml; overrides --ref-audio/--ref-text.",
    )
    parser.add_argument(
        "-r",
        "--ref-audio",
        type=Path,
        default=TTS_REF_AUDIO,
        help="Reference audio path for voice cloning.",
    )
    parser.add_argument(
        "-t", "--ref-text", default=TTS_REF_TEXT, help="Transcript of --ref-audio."
    )
    parser.add_argument(
        "-b",
        "--batch-size",
        type=int,
        default=1,
        help="Max jobs per compatible batch.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Override the production output directory.",
    )
    parser.add_argument(
        "--intro",
        type=Path,
        default=None,
        help="Musical intro clip prepended to a podcast title.",
    )
    parser.add_argument(
        "-p",
        "--play",
        action="store_true",
        help="Stream through speakers instead of writing files.",
    )
    parser.add_argument("-e", "--temperature", type=float, default=None)
    parser.add_argument("--top-p", type=float, default=None)
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--repetition-penalty", type=float, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    if not args.model:
        raise SystemExit("A model is required (pass --model or set TTS_MODEL).")
    if args.ref_audio and not args.ref_text and not args.voice:
        raise SystemExit("--ref-audio requires --ref-text.")

    params = _build_params(args)
    consumer: Consumer = (
        Player(batch_size=args.batch_size)
        if args.play
        else FileWriter(batch_size=args.batch_size)
    )
    written = Pipeline(consumer).run(
        args.source,
        params,
        intro_background_clip=args.intro,
        output_dir=args.output,
    )
    if written:
        logger.info("✅  Done:\n" + "\n".join(str(path) for path in written))


if __name__ == "__main__":
    main()
