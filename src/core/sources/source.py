"""Shared book-reading surface for the audiobook pipeline.

Holds the pieces that :mod:`src.core.sources.epub`, :mod:`src.core.sources.pdf` and
:mod:`src.core.sources.markdown` need — the
:class:`Chapter` record, the front/back matter filter, and :func:`open_book`,
which picks the right reader for a given file.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol, runtime_checkable

from src.core.audio.metadata import AudioMetadata

# spine documents / outline entries whose name is one of these are not reading content
FRONT_BACK_MATTER = {
    "cover", "cubierta", "portada", "titulo", "title", "autor", "author",
    "info", "colofon", "dedicatoria", "sinopsis", "synopsis", "nav", "toc",
    "index", "notas", "notas1", "notas2", "notes", "acknowledgements",
    "agradecimientos", "copyright", "creditos", "credits",
}


@dataclass
class Chapter:
    index: int  # 1-based position within the content chapters
    doc_id: str
    href: str
    title: str
    text: str
    # Exact source heading consumed only after a successful spoken intro.
    narration_prefix: Optional[str] = None


@runtime_checkable
class Book(Protocol):
    """What :mod:`src.core.sources.convert` needs from a book reader."""
    path: Path

    @property
    def title(self) -> Optional[str]: ...

    @property
    def author(self) -> Optional[str]: ...

    @property
    def content_chapters(self) -> list[Chapter]: ...

    def extract_cover(self, dest_dir: str | Path) -> Optional[Path]: ...

    def metadata_for(
            self, chapter: Chapter, cover: Optional[Path] = None
    ) -> AudioMetadata: ...


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in (".epub", ".pdf", ".md", ".markdown")


def open_book(path: str | Path) -> Book:
    """Return the reader matching ``path``'s extension (.epub, .pdf, .md or .markdown)."""
    suffix = Path(path).suffix.lower()
    if suffix == ".epub":
        from src.core.sources.epub import EpubBook
        return EpubBook(path)
    if suffix == ".pdf":
        from src.core.sources.pdf import PdfBook
        return PdfBook(path)
    if suffix in (".md", ".markdown"):
        from src.core.sources.markdown import MarkdownBook
        return MarkdownBook(path)
    raise ValueError(
        f"Unsupported book format “{suffix or Path(path).name}”; "
        f"expected .epub, .pdf, .md or .markdown")
