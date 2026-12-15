"""EPUB/PDF reading and audiobook conversion.

- :mod:`src.core.sources.source` — the shared :class:`Book`/:class:`Chapter` surface and
  :func:`open_book`, which picks the reader for a given file.
- :mod:`src.core.sources.epub` / :mod:`src.core.sources.pdf` — the readers themselves.
- :mod:`src.core.sources.convert` — turns a book into per-chapter audiobook MP3s.
"""
from typing import TYPE_CHECKING

from src.core.sources.source import (
    FRONT_BACK_MATTER,
    Book,
    Chapter,
    is_supported,
    open_book,
)

if TYPE_CHECKING:
    from src.core.sources.convert import (
        CHAPTER_SEPARATORS,
        convert_chapter,
        epub_to_audiobook,
    )

_CONVERT_EXPORTS = {"CHAPTER_SEPARATORS", "convert_chapter", "epub_to_audiobook"}


def __getattr__(name: str):
    # Lazy: convert imports src.core.audio, which imports src.core.sources.text.
    if name in _CONVERT_EXPORTS:
        from src.core.sources import convert

        return getattr(convert, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CHAPTER_SEPARATORS",
    "FRONT_BACK_MATTER",
    "Book",
    "Chapter",
    "convert_chapter",
    "epub_to_audiobook",
    "is_supported",
    "open_book",
]
