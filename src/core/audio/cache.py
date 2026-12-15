"""FLAC synthesis cache: deterministic cache paths and size-based eviction.

Extracted from ``audio.py``. Cache keys are built with ``json`` (stable, human
inspectable) rather than ``pickle`` (whose byte output is not guaranteed stable
across Python/object versions and is a poor cache key).
"""
import hashlib
import json
import os
import tempfile
from pathlib import Path

from src.core.config import TTS_CACHE_FOLDER, TTS_MAX_CACHE_SIZE_MB
from src.core.logger import logger

os.makedirs(TTS_CACHE_FOLDER, exist_ok=True)


def _digest(*parts: object) -> str:
    """Stable hex digest of ``parts`` via canonical JSON."""
    raw = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def cache_path(
        endpoint: str,
        text: str,
        model_name: str,
        reference: bytes | None,
        ref_text: str | None,
        gen_kwargs: dict,
) -> Path:
    """Key a remote result from the same reference bytes sent to oMLX."""
    fingerprint = hashlib.sha256(reference).hexdigest() if reference is not None else None
    stem = _digest("omlx-v1", endpoint, text, model_name, fingerprint, ref_text, gen_kwargs)
    return TTS_CACHE_FOLDER / f"{stem}.flac"


def write_cached_audio(path: Path, audio, sample_rate: int) -> None:
    """Publish only complete FLAC files, including when synthesis is retried."""
    import soundfile as sf

    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
        temporary = Path(file.name)
    try:
        sf.write(temporary, audio, sample_rate, format="FLAC")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def entradilla_path(*key_parts: object) -> Path:
    """Deterministic cache path for a mixed musical intro (entradilla)."""
    return TTS_CACHE_FOLDER / f"entradilla_{_digest(*key_parts)}.flac"


def evict_cache() -> None:
    """Remove oldest cache files until total size is under TTS_MAX_CACHE_SIZE_MB."""
    # Temporary files are unpublished writes owned by another synthesis call.
    files = []
    for path in TTS_CACHE_FOLDER.glob("*.flac"):
        try:
            info = path.stat()
        except FileNotFoundError:  # Another Talk process may also be evicting.
            continue
        files.append((info.st_mtime, info.st_size, path))
    files.sort()
    total_bytes = sum(size for _, size, _ in files)
    limit_bytes = TTS_MAX_CACHE_SIZE_MB * 1024 * 1024
    removed = 0
    for _, size, path in files:
        if total_bytes <= limit_bytes:
            break
        total_bytes -= size
        path.unlink(missing_ok=True)
        removed += 1
    if removed:
        logger.debug(
            f"[italic yellow]🗑️  Cache evicted {removed} file(s) — now "
            f"{total_bytes / 1024 / 1024:.1f} MB / {TTS_MAX_CACHE_SIZE_MB} MB[/]"
        )
