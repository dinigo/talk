"""Cheap, early description of a conversion source (URL, file, book, folder, text).

``get_resource_metadata`` resolves an address to a :class:`ResourceMetadata` without
loading or converting the content, so the dashboard can show a title and kind as soon
as a job is enqueued instead of waiting for the conversion worker.
"""
from enum import StrEnum
from pathlib import Path
from typing import Optional, Protocol, runtime_checkable

from src.core.audio.metadata import plain_text_metadata
from src.core.sources.source import is_supported, open_book
from src.core.sources.text import get_article_metadata


class ResourceKind(StrEnum):
    ARTICLE = "article"
    AUDIOBOOK = "audiobook"


@runtime_checkable
class ResourceMetadata(Protocol):
    """What the job queue needs to know about a source up front."""

    @property
    def kind(self) -> ResourceKind: ...

    @property
    def title(self) -> Optional[str]: ...


def is_url(address: str) -> bool:
    return address.startswith(("http://", "https://"))


class UrlResource:
    kind = ResourceKind.ARTICLE

    def __init__(self, url: str):
        self.url = url
        self._title: Optional[str] = None

    @property
    def title(self) -> Optional[str]:
        """Downloads the page on first access (blocking); call off the event loop."""
        if self._title is None:
            self._title = get_article_metadata(self.url).title
        return self._title


class DirectoryResource:
    kind = ResourceKind.AUDIOBOOK

    def __init__(self, path: Path):
        self.path = path

    @property
    def title(self) -> Optional[str]:
        return self.path.name


class BookResource:
    kind = ResourceKind.AUDIOBOOK

    def __init__(self, path: Path):
        self.path = path
        self._title: Optional[str] = None

    @property
    def title(self) -> Optional[str]:
        if self._title is None:
            self._title = open_book(self.path).title or self.path.stem
        return self._title


class FileResource:
    kind = ResourceKind.ARTICLE

    def __init__(self, path: Path):
        self.path = path

    @property
    def title(self) -> Optional[str]:
        return self.path.stem


class PlainTextResource:
    kind = ResourceKind.ARTICLE

    def __init__(self, text: str):
        self.text = text

    @property
    def title(self) -> Optional[str]:
        return plain_text_metadata(self.text).title


def get_resource_metadata(address: str) -> ResourceMetadata:
    if not address:
        return PlainTextResource("")
    if is_url(address):
        return UrlResource(address)
    try:
        path = Path(address)
        if path.is_dir():
            return DirectoryResource(path)
        if path.is_file():
            return BookResource(path) if is_supported(path) else FileResource(path)
    except (OSError, ValueError):
        pass
    return PlainTextResource(address)
