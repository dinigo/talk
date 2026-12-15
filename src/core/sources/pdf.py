"""Parse PDF files into chapters + metadata for audiobook generation.

Exposes :class:`PdfBook`, the PDF counterpart to :class:`src.core.sources.epub.EpubBook`:
it yields ordered content chapters, extracts a cover image, and builds
:class:`AudioMetadata` for ID3 tagging.

The document is rendered to markdown **once** (``pymupdf4llm``) and chapters are
cut out of that single stream. Two more obvious strategies were tried and
rejected because they produce wrong output:

* Slicing by the outline's *page number* duplicates text whenever two chapters
  start on the same page.
* Slicing by the outline's *destination y-coordinate* is unreliable — plenty of
  real PDFs report ``Point(0.0, 0.0)`` for every entry.

Matching outline titles against the markdown stream avoids both problems.

Note: PyMuPDF and pymupdf4llm are AGPL-3.0 (a commercial license is available
from Artifex). Fine for private use; distributing this project or running it as
a public network service would require the commercial license, or swapping in a
BSD-licensed extractor such as ``pypdf`` at the cost of text quality.
"""
import re
import unicodedata
from pathlib import Path
from typing import Optional

import pymupdf
import pymupdf4llm

from src.core.audio.metadata import AudioMetadata
from src.core.sources.source import Chapter, FRONT_BACK_MATTER
from src.core.errors import ExtractionError
from src.core.logger import logger
from src.core.naming import safe_filename
from src.core.sources.text import markdown_to_speech_text

# points cropped from the top/bottom of every page, dropping running
# headers and footers (page numbers, book title) that would be read aloud
DEFAULT_MARGINS = (0, 50, 0, 50)

# below this many characters per page the PDF is almost certainly a scan
SCANNED_CHARS_PER_PAGE = 50
SCANNED_SAMPLE_PAGES = 20

COVER_RENDER_DPI = 150

_MD_HEADING_RE = re.compile(r"^\s{0,3}(#{1,3})\s+(.+?)\s*$", re.MULTILINE)


class ScannedPdfError(ExtractionError):
    """Raised for image-only PDFs that carry no extractable text layer."""


class PdfBook:
    def __init__(self, path: str | Path, margins=DEFAULT_MARGINS):
        self.path = Path(path).expanduser().resolve(True)
        self.margins = margins
        logger.info(f"📕  Reading pdf: {self.path.name}")
        self.doc = pymupdf.open(str(self.path))
        self._guard_scanned()
        self._markdown: Optional[str] = None
        self._chapters: Optional[list[Chapter]] = None

    # --- scanned detection --------------------------------------------------
    def _guard_scanned(self) -> None:
        sample = min(len(self.doc), SCANNED_SAMPLE_PAGES)
        if not sample:
            raise ScannedPdfError(f"PDF has no pages: {self.path.name}")
        chars = sum(len(self.doc[i].get_text()) for i in range(sample))
        if chars < SCANNED_CHARS_PER_PAGE * sample:
            raise ScannedPdfError(
                f"“{self.path.name}” has no usable text layer "
                f"({chars} chars across {sample} page(s)) — it looks like a "
                f"scanned PDF. Run it through OCR first, e.g. "
                f"`ocrmypdf in.pdf out.pdf`, then convert the result.")

    # --- metadata helpers ---------------------------------------------------
    def _meta(self, name: str) -> Optional[str]:
        value = (self.doc.metadata or {}).get(name)
        value = value.strip() if isinstance(value, str) else None
        return value or None

    @property
    def title(self) -> Optional[str]:
        return self._meta("title") or self._first_heading() or self.path.stem

    @property
    def author(self) -> Optional[str]:
        return self._meta("author")

    @property
    def language(self) -> Optional[str]:
        return None

    @property
    def publisher(self) -> Optional[str]:
        # the PDF "producer" field names the tool that wrote the file
        # ("Skia/PDF", "pdf-lib"), which is noise as an ID3 publisher tag
        return None

    @property
    def description(self) -> Optional[str]:
        return self._meta("subject")

    @property
    def date(self) -> Optional[str]:
        # PDF dates look like "D:20260622115737+00'00'"; keep the ISO-ish head
        raw = self._meta("creationDate") or self._meta("modDate")
        if not raw:
            return None
        digits = re.sub(r"^D:", "", raw)[:8]
        if len(digits) == 8 and digits.isdigit():
            return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
        return raw or None

    def _first_heading(self) -> Optional[str]:
        match = _MD_HEADING_RE.search(self.markdown)
        return _clean_title(match.group(2)) if match else None

    # --- markdown -----------------------------------------------------------
    @property
    def markdown(self) -> str:
        """Whole-document markdown, rendered once and cached."""
        if self._markdown is None:
            logger.info(f"📄  Rendering {len(self.doc)} page(s) to markdown")
            self._markdown = pymupdf4llm.to_markdown(
                self.doc, margins=self.margins, show_progress=False)
        return self._markdown

    # --- chapters -----------------------------------------------------------
    @property
    def content_chapters(self) -> list[Chapter]:
        if self._chapters is None:
            self._chapters = self._extract_chapters()
        return self._chapters or []

    def _extract_chapters(self) -> list[Chapter]:
        markdown = self.markdown
        sections = self._sections_from_outline(markdown)
        if len(sections) < 2:
            sections = self._sections_from_headings(markdown)
        if not sections:
            sections = [(self.title or self.path.stem, 0, len(markdown))]

        chapters: list[Chapter] = []
        for title, start, end in sections:
            if _normalize_key(title) in FRONT_BACK_MATTER:
                continue
            text = markdown_to_speech_text(markdown[start:end])
            if not text.strip():
                continue
            index = len(chapters) + 1
            chapters.append(Chapter(
                index=index,
                doc_id=f"section-{index}",
                href=f"{self.path.name}#{index}",
                title=_clean_title(title) or f"Capítulo {index}",
                text=text,
            ))
        logger.info(f"🔖  Found {len(chapters)} content chapter(s)")
        return chapters

    def _sections_from_outline(
            self, markdown: str) -> list[tuple[str, int, int]]:
        """Cut the markdown at the position of each outline title.

        The outline level used is the shallowest one holding at least two
        entries: books commonly have a single level-1 entry (the book title)
        with the real chapters one level down.
        """
        toc = self.doc.get_toc() or []
        if not toc:
            return []
        counts: dict[int, int] = {}
        for level, _title, _page in toc:
            counts[level] = counts.get(level, 0) + 1
        level = min((lvl for lvl in sorted(counts) if counts[lvl] >= 2),
                    default=min(counts))
        titles = [title for lvl, title, _page in toc if lvl == level]

        flat, offsets = _flatten(markdown)
        marks: list[tuple[str, int]] = []
        cursor = 0
        for title in titles:
            needle = _normalize(title)
            if not needle:
                continue
            found = flat.find(needle, cursor)
            if found < 0:
                continue
            marks.append((title, offsets[found]))
            cursor = found + len(needle)

        if len(marks) < 2:
            return []
        return _bounds(marks, len(markdown))

    @staticmethod
    def _sections_from_headings(markdown: str) -> list[tuple[str, int, int]]:
        """Fallback for PDFs without an outline: use markdown headings.

        Only the shallowest heading level present is used, so a document mixing
        ``#`` chapters with ``##`` subsections is not shredded into fragments.
        """
        matches = list(_MD_HEADING_RE.finditer(markdown))
        if len(matches) < 2:
            return []
        top = min(len(m.group(1)) for m in matches)
        marks = [(m.group(2), m.start())
                 for m in matches if len(m.group(1)) == top]
        if len(marks) < 2:
            return []
        return _bounds(marks, len(markdown))

    # --- cover --------------------------------------------------------------
    def extract_cover(self, dest_dir: str | Path) -> Optional[Path]:
        data = self._cover_bytes()
        if data is None:
            logger.warning("⚠️  No cover image could be produced from pdf")
            return None
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        cover_path = dest_dir / f"{self._safe(self.title or self.path.stem)} — cover.jpg"
        cover_path.write_bytes(data)
        logger.info(f"🖼️  Extracted cover: {cover_path.name}")
        return cover_path

    def _cover_bytes(self) -> Optional[bytes]:
        if not len(self.doc):
            return None
        page = self.doc[0]
        # 1) the largest image embedded on the first page, if there is one
        best: Optional[bytes] = None
        for xref, *_ in page.get_images(full=True):
            try:
                data = self.doc.extract_image(xref).get("image")
            except Exception:  # a broken image must not sink the whole book
                continue
            if data and (best is None or len(data) > len(best)):
                best = data
        if best is not None:
            return best
        # 2) otherwise render the first page as the cover
        try:
            return page.get_pixmap(dpi=COVER_RENDER_DPI).tobytes("jpeg")
        except Exception as err:
            logger.warning(f"⚠️  Could not render pdf cover: {err}")
            return None

    # --- metadata for tagging ----------------------------------------------
    def metadata_for(
            self, chapter: Chapter, cover: Optional[Path] = None
    ) -> AudioMetadata:
        return AudioMetadata(
            title=chapter.title,
            artist=self.author,
            album_artist=self.author,
            album=self.title,
            date=self.date,
            language=self.language,
            publisher=self.publisher,
            genre="Audiobook",
            comment=self.description,
            track=str(chapter.index),
            cover=cover,
        )

    @staticmethod
    def _safe(name: str) -> str:
        return safe_filename(name, fallback="")


def _bounds(marks: list[tuple[str, int]],
            end: int) -> list[tuple[str, int, int]]:
    return [(title, start, marks[i + 1][1] if i + 1 < len(marks) else end)
            for i, (title, start) in enumerate(marks)]


def _normalize(text: str) -> str:
    """Collapse whitespace and case so outline titles match the rendered text.

    NFKC folds the non-breaking spaces and ligatures that outlines and page
    content disagree about.
    """
    return _flatten(text)[0]


def _flatten(text: str) -> tuple[str, list[int]]:
    """Return normalised text plus a map from each of its characters back to
    the original ``text`` offset, so a match can be sliced out precisely.

    Normalisation is applied per character rather than to the whole string:
    NFKC can change a character's length (the ligature ``ﬁ`` becomes two
    characters), which would otherwise shift every offset after it and make the
    slice boundaries wrong.
    """
    out: list[str] = []
    offsets: list[int] = []
    previous_space = True
    for i, raw in enumerate(text):
        for char in unicodedata.normalize("NFKC", raw):
            if char.isspace():
                if previous_space:
                    continue
                out.append(" ")
                offsets.append(i)
                previous_space = True
            else:
                out.append(char.lower())
                offsets.append(i)
                previous_space = False
    while out and out[-1] == " ":
        out.pop()
        offsets.pop()
    return "".join(out), offsets


def _clean_title(title: str) -> str:
    cleaned = re.sub(r"\s+", " ", title.replace("*", "").replace("#", "")).strip()
    return (cleaned[:60] + "…") if len(cleaned) > 60 else cleaned


def _normalize_key(title: str) -> str:
    """Reduce a title to the bare word used by :data:`FRONT_BACK_MATTER`."""
    stripped = unicodedata.normalize("NFKD", _normalize(title))
    stripped = "".join(c for c in stripped if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", stripped)
