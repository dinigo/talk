import getpass
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from pwd import getpwuid
from typing import Optional

import yaml


@dataclass
class AudioMetadata:
    title: str
    cover: Optional[Path] = None
    artist: Optional[str] = None
    album_artist: Optional[str] = None
    album: Optional[str] = None
    date: Optional[str] = None
    comment: Optional[str] = None
    genre: Optional[str] = None
    url: Optional[str] = None
    language: Optional[str] = None
    track: Optional[str] = None  # TRCK — chapter/track number
    # Extended ID3v2 fields
    publisher: Optional[str] = None  # TPUB — sitename/hostname
    copyright: Optional[str] = None  # TCOP — license text
    categories: Optional[list] = None  # TXXX:categories
    tags: Optional[list] = None  # TXXX:tags
    image_url: Optional[str] = None  # APIC — fetched from URL and embedded

    def __str__(self) -> str:
        return yaml.dump(self.__dict__)


def file_metadata(path: str | Path) -> AudioMetadata:
    return AudioMetadata(
        title=Path(path).stem,
        artist=getpwuid(os.stat(path).st_uid).pw_name,
        date=datetime.fromtimestamp(os.path.getctime(path)).strftime("%Y-%m-%d"),
    )


def plain_text_metadata(text: str) -> AudioMetadata:
    return AudioMetadata(
        title=f"Readify Audio - {' '.join(text.split()[:5])}",
        artist=getpass.getuser(),
        date=datetime.now().strftime("%Y-%m-%d"),
        comment="Readify Audio generated from plain text input",
    )
