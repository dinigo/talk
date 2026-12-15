"""Application service layer.

A thin façade over the synthesis pipeline (:mod:`audio`), source extraction
(:mod:`text`) and configuration (:mod:`config`) so the front-ends — the CLI,
the RSS generator and the EPUB converter — depend on one small, testable
interface instead of each re-importing and re-wiring module internals and
config resolvers.

The web app keeps its own thin, patchable module-level seams (it has async /
streaming concerns) but reuses :meth:`SynthesisService.resolve_voice`.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Optional, Sequence

from src.core import config
from src.core.audio.audio import (
    audiobook as _audiobook,
    generate_audio as _generate_audio,
    speech as _speech,
)
from src.core.sources.text import text_factory as _text_factory
from src.core.audio.metadata import AudioMetadata
from src.core.errors import ModelError
from src.core.audio.voice import resolve_voice as _resolve_named_voice


@dataclass(frozen=True)
class Voice:
    """A resolved reference voice (cloning target) for synthesis."""
    ref_audio: Optional[Path] = None
    ref_text: Optional[str] = None


class SynthesisService:
    """Single entry point for turning text/URLs/files into speech.

    Instances carry a ``default_model`` (falling back to ``config.TTS_MODEL``)
    so callers can omit the model per call. All synthesis knobs are forwarded
    verbatim as ``**gen_kwargs`` to the underlying pipeline.
    """

    def __init__(self, default_model: Optional[str] = None):
        self.default_model = default_model or config.TTS_MODEL

    # --- resolution helpers -------------------------------------------------
    def _model(self, model_name: Optional[str]) -> str:
        model = model_name or self.default_model
        if not model:
            raise ModelError(
                "No TTS model specified (pass model_name or set TTS_MODEL)")
        return model

    def resolve_source(self, target: str) -> tuple[str, AudioMetadata]:
        """Resolve a URL / local file / raw text into ``(text, metadata)``."""
        return _text_factory(target)

    def resolve_voice(self, name: Optional[str]) -> Voice:
        """Resolve a named voice into a :class:`Voice`.

        An empty/unset ``name`` yields the model's default voice
        (``Voice(None, None)``). Unknown names raise ``KeyError``.
        """
        if not name:
            return Voice()
        ref_audio, ref_text = _resolve_named_voice(name)
        return Voice(ref_audio=ref_audio, ref_text=ref_text)

    def resolve_intro(self, spec) -> Optional[Path]:
        """Resolve a musical-intro spec into a clip path (or ``None``)."""
        return config.resolve_intro(spec)

    # --- synthesis ----------------------------------------------------------
    def to_file(
            self,
            text: str,
            *,
            model_name: Optional[str] = None,
            voice: Optional[Voice] = None,
            metadata: Optional[AudioMetadata] = None,
            output_dir: Optional[str] = None,
            output_file: Optional[Path] = None,
            audio_format: str = "mp3",
            separators: Optional[Sequence] = None,
            progress_callback: Optional[Callable[[dict], None]] = None,
            intro_clip: Optional[Path] = None,
            intro_title: Optional[str] = None,
            **gen_kwargs,
    ) -> Path:
        """Synthesize ``text`` to a tagged audio file and return its path."""
        voice = voice or Voice()
        location: dict = {}
        if output_dir is not None:
            location["output_dir"] = output_dir
        if output_file is not None:
            location["output_file"] = output_file
        return _audiobook(
            text=text,
            model_name=self._model(model_name),
            ref_audio=voice.ref_audio,
            ref_text=voice.ref_text,
            metadata=metadata if metadata is not None else AudioMetadata(title=""),
            audio_format=audio_format,
            separators=separators,
            progress_callback=progress_callback,
            intro_clip=intro_clip,
            intro_title=intro_title,
            **location,
            **gen_kwargs,
        )

    def to_speakers(
            self,
            text: str,
            *,
            model_name: Optional[str] = None,
            voice: Optional[Voice] = None,
            intro_clip: Optional[Path] = None,
            intro_title: Optional[str] = None,
            **gen_kwargs,
    ) -> None:
        """Synthesize ``text`` and play it through the speakers."""
        voice = voice or Voice()
        _speech(
            text=text,
            model_name=self._model(model_name),
            ref_audio=voice.ref_audio,
            ref_text=voice.ref_text,
            intro_clip=intro_clip,
            intro_title=intro_title,
            **gen_kwargs,
        )

    def stream(
            self,
            text: str,
            *,
            model_name: Optional[str] = None,
            voice: Optional[Voice] = None,
            stop_event=None,
            progress_callback: Optional[Callable[[dict], None]] = None,
            separators: Optional[Sequence] = None,
            **gen_kwargs,
    ) -> Iterator[Path]:
        """Yield per-chunk audio file paths as they are synthesized."""
        voice = voice or Voice()
        yield from _generate_audio(
            text=text,
            model_name=self._model(model_name),
            ref_audio_path=voice.ref_audio,
            ref_text=voice.ref_text,
            stop_event=stop_event,
            progress_callback=progress_callback,
            separators=separators,
            **gen_kwargs,
        )


# Default process-wide service instance used by the front-ends.
service = SynthesisService()
