"""Parse Markdown files into chapters + metadata for audiobook generation.

Exposes :class:`MarkdownBook`, mirroring :class:`~src.core.sources.epub.EpubBook`
and :class:`~src.core.sources.pdf.PdfBook`. Optional YAML front matter supplies
``title``/``author``; chapters are split on the shallowest heading level present
and cleaned into plain prose by :func:`markdown_to_speech_text`.
"""
import re
import shutil
from pathlib import Path
from typing import Optional

import yaml

from src.core.audio.metadata import AudioMetadata
from src.core.logger import logger
from src.core.naming import safe_filename
from src.core.sources.source import Chapter, FRONT_BACK_MATTER
from src.core.sources.text import markdown_to_speech_text

_FRONT_MATTER_RE = re.compile(r"\A\ufeff?---[ \t]*\n(.*?)\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.DOTALL)
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>\n]*>")
_LOCAL_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)")
# intro text shorter than this is a title blurb, not content
_MIN_INTRO_CHARS = 80


class MarkdownBook:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve(True)
        logger.info(f"📖  Reading markdown: {self.path.name}")
        raw = self.path.read_text(encoding="utf-8")
        self._meta, self._body = self._split_front_matter(raw)
        self._chapters: Optional[list[Chapter]] = None

    @staticmethod
    def _split_front_matter(raw: str) -> tuple[dict, str]:
        match = _FRONT_MATTER_RE.match(raw)
        if not match:
            return {}, raw
        try:
            meta = yaml.safe_load(match.group(1))
        except yaml.YAMLError:
            return {}, raw
        if not isinstance(meta, dict):
            return {}, raw
        return meta, raw[match.end():]

    def _meta_str(self, key: str) -> Optional[str]:
        value = self._meta.get(key)
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        value = str(value).strip() if value is not None else ""
        return value or None

    @property
    def title(self) -> Optional[str]:
        return (self._meta_str("title")
                or next((t for lvl, t, _ in self._headings() if lvl == 1), None)
                or self.path.stem)

    @property
    def author(self) -> Optional[str]:
        return self._meta_str("author")

    @property
    def language(self) -> Optional[str]:
        return self._meta_str("language") or self._meta_str("lang")

    @property
    def date(self) -> Optional[str]:
        return self._meta_str("date")

    @property
    def description(self) -> Optional[str]:
        return self._meta_str("description")

    # --- chapters -----------------------------------------------------------
    def _headings(self) -> list[tuple[int, str, int]]:
        """(level, title, line index) for each ATX heading outside code fences."""
        found, in_fence = [], False
        for i, line in enumerate(self._body.splitlines()):
            if _FENCE_RE.match(line):
                in_fence = not in_fence
            elif not in_fence and (m := _HEADING_RE.match(line)):
                found.append((len(m.group(1)), self._clean_title(m.group(2)), i))
        return found

    @staticmethod
    def _clean_title(title: str) -> str:
        return " ".join(markdown_to_speech_text(_HTML_TAG_RE.sub("", title)).split())

    @property
    def content_chapters(self) -> list[Chapter]:
        if self._chapters is None:
            self._chapters = self._extract_chapters()
        return self._chapters

    @staticmethod
    def _clean(markdown: str) -> str:
        markdown = _HTML_COMMENT_RE.sub("", markdown)
        markdown = _HTML_TAG_RE.sub("", markdown)
        return markdown_to_speech_text(markdown)

    def _extract_chapters(self) -> list[Chapter]:
        lines = self._body.splitlines()
        headings = self._headings()
        book_title = self.title or self.path.stem
        sections: list[tuple[str, str]] = []

        if not headings:
            sections.append((book_title, "\n".join(lines)))
        else:
            level = min(lvl for lvl, _, _ in headings)
            chosen = [(t, i) for lvl, t, i in headings if lvl == level]
            intro = self._clean("\n".join(lines[:chosen[0][1]]))
            # a lone H1 matching the book title is the title line, not intro
            if len(intro) >= _MIN_INTRO_CHARS:
                sections.append((book_title, intro))
            for n, (title, start) in enumerate(chosen):
                end = chosen[n + 1][1] if n + 1 < len(chosen) else len(lines)
                sections.append((title, "\n".join(lines[start:end])))

        chapters: list[Chapter] = []
        for title, md in sections:
            if title.strip().lower() in FRONT_BACK_MATTER:
                continue
            text = self._clean(md)
            if not text:
                continue
            index = len(chapters) + 1
            chapters.append(Chapter(
                index=index,
                doc_id=f"md-{index}",
                href=self.path.name,
                title=title or f"Capítulo {index}",
                text=text,
            ))
        logger.info(f"🔖  Found {len(chapters)} content chapter(s)")
        return chapters

    # --- cover --------------------------------------------------------------
    def extract_cover(self, dest_dir: str | Path) -> Optional[Path]:
        """Copy the first locally referenced image, if any; else None."""
        for ref in _LOCAL_IMAGE_RE.findall(self._body):
            if "://" in ref or ref.startswith("data:"):
                continue
            src = (self.path.parent / ref.split("#")[0].split("?")[0]).resolve()
            if src.is_file() and src.suffix.lower() in (".jpg", ".jpeg", ".png"):
                dest_dir = Path(dest_dir)
                dest_dir.mkdir(parents=True, exist_ok=True)
                name = safe_filename(self.title or self.path.stem, fallback="")
                dest = dest_dir / f"{name} — cover{src.suffix.lower()}"
                shutil.copyfile(src, dest)
                return dest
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
            genre="Audiobook",
            comment=self.description,
            track=str(chapter.index),
            cover=cover,
        )
