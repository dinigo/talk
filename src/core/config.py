"""Centralized application configuration.

Loads environment variables from the project's ``.env`` file once and
exposes them as module-level constants, so other modules can simply
``import config`` instead of each calling ``load_dotenv``/``os.getenv``
themselves.
"""
import os
import random
from pathlib import Path
from typing import Optional, Union

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

from src.core.errors import ConfigError

# Make Python's TLS verification use the operating system's native trust store
# (macOS Keychain / Windows cert store / Linux system CAs) instead of certifi's
# fixed Mozilla bundle. This is required behind TLS-inspecting corporate proxies
# (e.g. Microsoft Entra Global Secure Access, Zscaler), whose root CA is trusted
# by the OS but absent from certifi.
# Must run before any SSL context is created (i.e. before network imports).
try:
    import truststore

    truststore.inject_into_ssl()
except Exception:  # truststore unavailable or unsupported platform
    import certifi

    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())


# Load the .env file located at the project root, regardless of the
# current working directory or which module imports this file first.
load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _optional_path(env_var: str, default: Optional[Path] = None) -> Path | None:
    """Return `Path(os.environ[env_var])`, or None if the variable is unset/empty."""
    value = os.getenv(env_var)
    if not value:
        return default.expanduser().resolve(True) if default else None
    return Path(value).expanduser().resolve(True)


def _env_float(env_var: str, default: Optional[float] = None) -> Optional[float]:
    """Parse ``env_var`` as a float, returning ``default`` when unset/empty."""
    value = os.getenv(env_var)
    return float(value) if value else default


def _env_int(env_var: str, default: Optional[int] = None) -> Optional[int]:
    """Parse ``env_var`` as an int, returning ``default`` when unset/empty."""
    value = os.getenv(env_var)
    return int(value) if value else default


class TtsVoice(BaseModel):
    # Language codes this voice may speak (e.g. ["es"]). Empty/absent means the
    # voice is never auto-picked — it can only be chosen explicitly by name.
    lang: list[str] = []
    path: Path
    display: str
    transcript: str


class RssSource(BaseModel):
    """A named RSS feed declared under ``rss:`` in the config file.

    ``intro`` selects the musical entradilla prepended to every episode of the
    show: a clip name resolves to that clip, ``false`` disables the intro, and
    leaving it unset (``None``) picks a random clip so the show still gets one.
    ``voice``/``top``/``exclude`` override the defaults for this feed only.
    """
    url: str
    voice: Optional[str] = None
    intro: Optional[Union[bool, str]] = None
    top: Optional[int] = None
    exclude: Optional[list[str]] = None


class TtsConfig(BaseModel):
    voices: dict[str, TtsVoice]
    clips: dict[str, str] = {}
    rss: dict[str, RssSource] = {}


# --- TTS / speech generation -------------------------------------------------
TTS_MODEL = (os.getenv("TTS_MODEL") or "").strip() or "Qwen3-TTS"
TTS_API_BASE_URL = os.getenv("TTS_API_BASE_URL", "")
TTS_API_KEY_FILE = os.getenv("TTS_API_KEY_FILE")
TTS_VOICE = os.getenv("TTS_VOICE")
TTS_TEMPERATURE = _env_float("TTS_TEMPERATURE")
# Sampling knobs that control expressiveness/variety of the generated speech.
# Left as None when unset so each model keeps its own default instead of being
# clobbered by a value tuned for one specific model.
TTS_TOP_P = _env_float("TTS_TOP_P")
TTS_TOP_K = _env_int("TTS_TOP_K")
TTS_REPETITION_PENALTY = _env_float("TTS_REPETITION_PENALTY")
TTS_LANG = os.getenv("TTS_LANG")
TTS_REF_AUDIO = _optional_path("TTS_REF_AUDIO")
TTS_REF_TEXT = os.getenv("TTS_REF_TEXT")

# --- RSS ----------------------------------------------------------------------
TTS_RSS_TOP = _env_int("TTS_RSS_TOP") or 10

# --- Intro / entradilla (musical bed prepended to episodes) -------------------
# A short musical sting plays at full volume, ducks under the spoken title, then
# — if the music outlasts the title — swells back to full for a couple of
# seconds and fades out. The clip is never looped: if it ends first, it just
# ends. All knobs are env-overridable; see build_entradilla() in audio.py.
INTRO_LEAD_S = _env_float("TTS_INTRO_LEAD_S") or 3          # music at 100%
INTRO_FADE_S = _env_float("TTS_INTRO_FADE_S") or 0.8        # duck-in ramp
INTRO_BED_LEVEL = _env_float("TTS_INTRO_BED_LEVEL") or 0.2  # music under voice
INTRO_VOICE_LEVEL = _env_float("TTS_INTRO_VOICE_LEVEL") or 1.0  # title VO gain
INTRO_TAIL_HOLD_S = _env_float("TTS_INTRO_TAIL_HOLD_S") or 2    # play full after title
INTRO_TAIL_FADE_S = _env_float("TTS_INTRO_TAIL_FADE_S") or 1    # then fade to 0%
INTRO_GAP_S = _env_float("TTS_INTRO_GAP_S") or 1.5          # silence before body


def _output_path(default: str) -> Path:
    """Default folder for generated audio when no explicit -f/-o is given. """
    raw = os.getenv("TTS_OUTPUT_PATH") or default
    expanded = Path(raw).expanduser()
    expanded.mkdir(parents=True, exist_ok=True)
    return expanded


# Audiobook generation writes to its own folder (default ``output/audiobooks``)
# and ignores ``DEFAULT_OUTPUT_PATH`` (which now targets synthesized news).
AUDIOBOOK_OUTPUT_PATH = _output_path( "output/audiobooks")

# Synthesized news (RSS) default folder. Honours ``DEFAULT_OUTPUT_PATH``,
# defaulting to ``output/podcasts``.
PODCAST_OUTPUT_PATH = _output_path("output/podcasts")

# Backwards-compatible alias: audiobook code paths keep using TTS_OUTPUT_PATH.
TTS_OUTPUT_PATH = AUDIOBOOK_OUTPUT_PATH

# --- Text processing ------------------------------------------------------------
SPLITTER_MAX_CHARS = _env_int("SPLITTER_MAX_CHARS") or 400

# --- Audio / cache ----------------------------------------------------------------
TTS_MAX_CACHE_SIZE_MB = _env_int("TTS_MAX_CACHE_SIZE_MB") or 2048
TTS_STREAMING_QUALITY = os.getenv("TTS_STREAMING_QUALITY", "192k")
TTS_CACHE_FOLDER = Path(os.getenv("TTS_CACHE_FOLDER", "~/.cache/readify")) \
    .expanduser().resolve()
TTS_SYNTH_QUEUE_SIZE = _env_int("TTS_SYNTH_QUEUE_SIZE") or 0
TTS_CONFIG_FILE = Path(os.getenv("TTS_CONFIG_FILE", "config.yaml")).expanduser()
if not TTS_CONFIG_FILE.is_file():
    raise ConfigError(
        f"TTS_CONFIG_FILE not found: {TTS_CONFIG_FILE.resolve()}. "
        "Copy config.example.yaml to config.yaml or set TTS_CONFIG_FILE."
    )
TTS_CONFIG = yaml.safe_load(TTS_CONFIG_FILE.read_text()) or {}
# The typed, validated config is the single source of truth for voices/clips/rss.
try:
    CONFIG = TtsConfig(**TTS_CONFIG)
except Exception as exc:  # pydantic ValidationError -> our own error type
    raise ConfigError(f"Invalid {TTS_CONFIG_FILE}: {exc}") from exc

# Named reference voices declared under `voices:` in the config file.
VOICES: dict[str, TtsVoice] = CONFIG.voices

def _resolve_config_path(raw: str) -> Path:
    """Expand ``~`` and resolve relative paths against the config file dir."""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = TTS_CONFIG_FILE.expanduser().resolve().parent / path
    return path


# Named musical clips declared under `clips:` in the config file, used as
# podcast intros (entradillas). Paths are resolved like voice paths.
CLIPS: dict[str, Path] = {
    name: _resolve_config_path(raw)
    for name, raw in CONFIG.clips.items()
}

# Named RSS feeds declared under `rss:` in the config file.
RSS_SOURCES: dict[str, RssSource] = CONFIG.rss


def resolve_clip(name: str) -> Path:
    """Resolve a named clip from the config `clips` into an absolute path.
    Raises ``KeyError`` if unknown or ``FileNotFoundError`` if missing."""
    try:
        path = CLIPS[name]
    except KeyError:
        available = ", ".join(sorted(CLIPS)) or "(none configured)"
        raise KeyError(f"Clip '{name}' not found. Available: {available}")
    if not path.is_file():
        raise FileNotFoundError(f"Clip '{name}' file not found: {path}")
    return path


def random_clip() -> Optional[Path]:
    """Return a random configured clip path, or ``None`` if none are configured."""
    if not CLIPS:
        return None
    return CLIPS[random.choice(list(CLIPS))]


# Values that explicitly disable the intro when given as an ``intro`` spec.
_INTRO_OFF = {"false", "none", "no", "off", "0"}
# Values that request a random clip.
_INTRO_RANDOM = {"random", "rand", "any"}


def resolve_intro(spec: Optional[Union[bool, str]]) -> Optional[Path]:
    """Resolve an intro spec into a clip path (or ``None`` for no intro).

    - ``None`` or ``"random"`` -> a random configured clip (``None`` if none).
    - ``False`` / ``"false"`` / ``"none"`` / ``"off"`` -> no intro (``None``).
    - a clip name -> that clip's path (raises if unknown/missing).
    """
    if spec is None:
        return random_clip()
    if spec is False:
        return None
    if spec is True:
        return random_clip()
    text = str(spec).strip()
    if not text or text.lower() in _INTRO_OFF:
        return None
    if text.lower() in _INTRO_RANDOM:
        return random_clip()
    return resolve_clip(text)
