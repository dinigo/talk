"""Cached, JSON-safe inspection of audio files for the library API."""

from copy import deepcopy
from datetime import datetime
import hashlib
import math
from pathlib import Path
from threading import Lock
from typing import Any

from mutagen import File as MutagenFile

_SAMPLE_BYTES = 64 * 1024
_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_CACHE_LOCK = Lock()


def _first(tags: Any, *keys: str) -> str | None:
    if tags is None:
        return None
    for key in keys:
        value = tags.get(key)
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if value is not None:
            text = str(value).strip()
            if text:
                return text
    return None


def _text_tags(tags: Any) -> dict[str, str]:
    if tags is None:
        return {}
    values: dict[str, str] = {}
    for key, value in tags.items():
        if key.lower().startswith(("apic", "covr", "metadata_block_picture", "chap", "ctoc")):
            continue
        if isinstance(value, (bytes, bytearray)):
            continue
        if isinstance(value, (list, tuple)):
            text = ", ".join(str(item) for item in value)
        else:
            text = str(value)
        if text:
            values[str(key)] = text
    return values


def _artwork(tags: Any) -> dict[str, Any]:
    if tags is None:
        return {"present": False, "type": None}
    for key, value in tags.items():
        if key.lower().startswith("apic"):
            mime = getattr(value, "mime", None)
            return {"present": True, "type": mime or None}
        if key == "covr":
            image = value[0] if isinstance(value, (list, tuple)) and value else value
            image_format = getattr(image, "imageformat", None)
            mime = {13: "image/jpeg", 14: "image/png"}.get(image_format)
            return {"present": True, "type": mime}
        if key.lower() == "metadata_block_picture":
            return {"present": True, "type": None}
    return {"present": False, "type": None}


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        first = stream.read(_SAMPLE_BYTES)
        digest.update(first)
        if path.stat().st_size > _SAMPLE_BYTES:
            stream.seek(-_SAMPLE_BYTES, 2)
            digest.update(stream.read(_SAMPLE_BYTES))
    return digest.hexdigest()


def _creation_time(path: Path) -> str:
    stat = path.stat()
    timestamp = getattr(stat, "st_birthtime", stat.st_mtime)
    return datetime.fromtimestamp(timestamp).astimezone().isoformat()


def _chapters(audio: Any, warnings: list[str]) -> list[dict[str, Any]]:
    entries = [(chapter.start, chapter.title) for chapter in (getattr(audio, "chapters", None) or [])]
    tags = audio.tags
    if tags is not None and hasattr(tags, "getall"):
        entries.extend(
            (frame.start_time / 1000, _first(frame.sub_frames, "TIT2"))
            for frame in tags.getall("CHAP")
        )
    duration = getattr(audio.info, "length", None)
    chapters: dict[float, dict[str, Any]] = {}
    for start, title in entries:
        if (not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0
                or (isinstance(duration, (int, float)) and math.isfinite(duration) and start >= duration)
                or start in chapters):
            warnings.append("Ignored invalid or duplicate embedded chapter timestamp")
            continue
        chapters[start] = {"title": str(title).strip() if title else "", "startTime": start}
    return [chapters[start] for start in sorted(chapters)]


def _inspect(path: Path) -> dict[str, Any]:
    fallback_title = path.stem
    fallback_source = path.parent.name
    result: dict[str, Any] = {
        "normalized": {
            "title": fallback_title,
            "artist": None,
            "album": None,
            "source": fallback_source,
            "date": None,
            "genre": None,
            "track": None,
        },
        "tags": {},
        "technical": {},
        "duration_seconds": None,
        "fingerprint_sha256": _fingerprint(path),
        "created_at": _creation_time(path),
        "artwork": {"present": False, "type": None},
        "chapters": [],
        "warnings": [],
    }
    try:
        audio = MutagenFile(path)
        if audio is None:
            raise ValueError("unsupported or unrecognized audio")
        tags = audio.tags
        source = _first(tags, "TALB", "©alb", "album")
        result["normalized"].update({
            "title": _first(tags, "TIT2", "©nam", "title") or fallback_title,
            "artist": _first(tags, "TPE1", "©ART", "artist"),
            "album": source,
            "source": source or _first(tags, "TPE2", "aART", "albumartist") or fallback_source,
            "date": _first(tags, "TDRC", "©day", "date"),
            "genre": _first(tags, "TCON", "©gen", "genre"),
            "track": _first(tags, "TRCK", "trkn", "tracknumber"),
        })
        result["tags"] = _text_tags(tags)
        info = audio.info
        result["technical"] = {
            key: value for key, value in {
                "codec": getattr(info, "codec", None) or type(info).__name__,
                "bitrate": getattr(info, "bitrate", None),
                "sample_rate": getattr(info, "sample_rate", None),
                "channels": getattr(info, "channels", None),
            }.items() if value is not None
        }
        length = getattr(info, "length", None)
        result["duration_seconds"] = length if length is not None else None
        result["artwork"] = _artwork(tags)
        result["chapters"] = _chapters(audio, result["warnings"])
    except Exception as error:
        result["warnings"].append(f"Could not read metadata: {error}")
    return result


def inspect_audio(path: Path) -> dict[str, Any]:
    """Return JSON-safe audio details cached by file path, size, and modification time."""
    stat = path.stat()
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            return deepcopy(cached)
    inspected = _inspect(path)
    with _CACHE_LOCK:
        path_key = key[0]
        for cached_key in tuple(_CACHE):
            if cached_key[0] == path_key and cached_key != key:
                del _CACHE[cached_key]
        _CACHE[key] = inspected
    return deepcopy(inspected)
