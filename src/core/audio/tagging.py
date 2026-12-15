"""Write ID3v2 tags (and embedded cover art) to an MP3 file.

Extracted verbatim from ``audio.py`` so the tagging concern lives on its own and
can be unit-tested without pulling in the TTS/MLX stack.
"""
import urllib.request
from pathlib import Path
from typing import Optional

from mutagen.id3 import (
    APIC, COMM, ID3, ID3NoHeaderError, TALB, TCON, TCOP, TDRC, TIT2, TLAN,
    TPE1, TPE2, TPUB, TRCK, TXXX, WOAS,
)

from src.core.audio.metadata import AudioMetadata


def write_id3_tags(mp3_path: Path, metadata: AudioMetadata) -> None:
    """Write ID3v2 tags to an MP3 file using the provided AudioMetadata."""
    try:
        tags = ID3(str(mp3_path))
    except ID3NoHeaderError:
        tags = ID3()

    if metadata.title:
        tags.add(TIT2(encoding=3, text=metadata.title))
    if metadata.artist:
        tags.add(TPE1(encoding=3, text=metadata.artist))
    if metadata.album_artist:
        tags.add(TPE2(encoding=3, text=metadata.album_artist))
    if metadata.album:
        tags.add(TALB(encoding=3, text=metadata.album))
    if metadata.date:
        tags.add(TDRC(encoding=3, text=metadata.date))
    if metadata.language:
        tags.add(TLAN(encoding=3, text=metadata.language))
    if metadata.track:
        tags.add(TRCK(encoding=3, text=metadata.track))
    if metadata.genre:
        tags.add(TCON(encoding=3, text=metadata.genre))
    if metadata.publisher:
        tags.add(TPUB(encoding=3, text=metadata.publisher))
    if metadata.copyright:
        tags.add(TCOP(encoding=3, text=metadata.copyright))
    if metadata.comment:
        tags.add(COMM(encoding=3, lang="eng", desc="", text=metadata.comment))
    if metadata.url:
        tags.add(WOAS(url=metadata.url))
    if metadata.categories:
        tags.add(TXXX(encoding=3, desc="categories",
                      text="; ".join(metadata.categories)))
    if metadata.tags:
        tags.add(TXXX(encoding=3, desc="tags", text="; ".join(metadata.tags)))

    cover_data: Optional[bytes] = None
    if metadata.cover and metadata.cover.exists():
        cover_data = metadata.cover.read_bytes()
    elif metadata.image_url:
        try:
            with urllib.request.urlopen(metadata.image_url, timeout=10) as resp:
                cover_data = resp.read()
        except Exception:
            pass
    if cover_data:
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover",
                      data=cover_data))

    tags.save(str(mp3_path), v2_version=4)
