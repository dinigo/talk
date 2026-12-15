"""Voice resolution and selection policy, shared by the CLI, the web app and
the other entry points.

Kept apart from ``config`` (which owns the raw voice catalogue) and ``text``
(which owns language detection) so the precedence rules can be unit tested
without importing the TTS stack.
"""
import hashlib
import random
from pathlib import Path
from typing import Optional

from src.core.sources.text import detect_language
from src.core import config
from src.core.config import TTS_VOICE, TtsVoice
from src.core.logger import logger, escape


def voices_for_language(
        lang: Optional[str],
        voices: Optional[dict[str, TtsVoice]] = None,
) -> dict[str, TtsVoice]:
    """Voices eligible to be auto-picked for language ``lang``.

    A voice qualifies only when its ``lang`` list contains ``lang``. Voices
    with no/empty ``lang`` are never auto-picked (explicit-only). Returns an
    empty dict when ``lang`` is falsy or nothing matches.
    """
    pool = config.VOICES if voices is None else voices
    if not lang:
        return {}
    return {name: v for name, v in pool.items() if lang in (v.lang or [])}


def random_voice(
        lang: Optional[str] = None,
        voices: Optional[dict[str, TtsVoice]] = None,
) -> Optional[str]:
    """Random voice name eligible for ``lang`` (``None`` if none match)."""
    candidates = voices_for_language(lang, voices)
    if not candidates:
        return None
    return random.choice(sorted(candidates))


def deterministic_voice(
        target: str,
        voices: Optional[dict[str, TtsVoice]] = None,
) -> Optional[str]:
    """Voice name picked pseudo-randomly but deterministically for ``target``.

    Used when the caller wants "no voice preference" to still resolve to the
    same voice every time for the same ``target`` (e.g. a URL or file path),
    instead of a fresh random pick per call. Returns ``None`` when there is no
    configured voice to pick from.
    """
    pool = config.VOICES if voices is None else voices
    if not pool or not target:
        return None
    names = sorted(pool)
    digest = hashlib.sha256(target.encode("utf-8")).hexdigest()
    return names[int(digest, 16) % len(names)]


def resolve_voice(name: str) -> tuple[Path, str]:
    """Resolve a named voice from the config `voices` into a
    ``(ref_audio_path, transcript)`` pair. Relative voice paths are resolved
    against the config file's directory. Raises ``KeyError`` if unknown."""
    try:
        voice = config.VOICES[name]
    except KeyError:
        available = ", ".join(sorted(config.VOICES)) or "(none configured)"
        raise KeyError(f"Voice '{name}' not found. Available: {available}")
    path = voice.path
    if not path.is_absolute():
        path = config.TTS_CONFIG_FILE.expanduser().resolve().parent / path
    return path, voice.transcript


def select_voice(
        explicit: Optional[str] = None,
        text: Optional[str] = None,
        fallback: Optional[str] = TTS_VOICE,
) -> Optional[str]:
    """Pick the voice name to synthesize ``text`` with.

    Precedence:

    1. ``explicit`` — a voice passed on the command line always wins.
    2. a random voice whose ``lang`` matches the language detected in ``text``.
    3. ``fallback`` — the configured default (``TTS_VOICE``), used only when
       detection fails or no voice speaks the detected language.
    4. ``None`` — let the model use its own default voice.

    ``fallback`` deliberately ranks *below* detection: it is a configured
    default, not an explicit request, and honouring it first made English
    articles read out with a Spanish voice.
    """
    if explicit:
        return explicit

    if text:
        try:
            lang = detect_language(text)
        except Exception as exc:
            logger.warning(f"⚠️  Language detection failed: {exc}")
        else:
            picked = random_voice(lang)
            if picked:
                return picked
            logger.warning(f"⚠️  No voice configured for language '{lang}'")

    return fallback or None


def voice_gen_args(
        explicit: Optional[str] = None,
        text: Optional[str] = None,
        fallback: Optional[str] = TTS_VOICE,
) -> dict:
    """``{'ref_audio': ..., 'ref_text': ...}`` for the voice chosen for ``text``.

    ``text`` must be the *extracted* text to synthesize, never a URL or file
    path, since the language is detected from it. Returns an empty dict when no
    voice applies (model default). Raises ``KeyError`` for an unknown name.
    """
    picked = select_voice(explicit, text, fallback)
    if not picked:
        return {}
    ref_audio, ref_text = resolve_voice(picked)
    if not explicit:
        logger.info(f'🎙️  Auto-selected voice: [bold]{escape(str(picked))}[/]')
    return {"ref_audio": ref_audio, "ref_text": ref_text}
