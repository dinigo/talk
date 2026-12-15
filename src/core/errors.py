"""Application exception hierarchy.

A small, principled set of exceptions so the different front-ends (CLI, RSS,
EPUB, web) can map failures to exit codes / HTTP statuses consistently instead
of catching bare ``RuntimeError``/``ValueError``/``Exception``.
"""


class TalkError(Exception):
    """Base class for all application-specific errors."""


class ConfigError(TalkError):
    """Invalid or missing configuration (config.yaml, .env, voices, clips)."""


class ExtractionError(TalkError):
    """Failed to obtain readable text from a source (URL, file, epub)."""


class SynthesisError(TalkError):
    """Text-to-speech generation or audio post-processing failed."""


class ModelError(SynthesisError):
    """The requested TTS model is unavailable or unsupported."""


class ConversionCancelled(TalkError):
    """Cooperative cancellation acknowledged at a safe generation boundary."""
