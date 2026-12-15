"""Parse EPUB files into chapters + metadata for audiobook generation.

Exposes :class:`EpubBook`, which reads an ``.epub`` and yields ordered content
chapters (spine order, front/back matter filtered out), extracts the cover
image, and builds :class:`AudioMetadata` for ID3 tagging.

The provided TOC defines principal chapters, including fragment boundaries and
chapters spanning spine documents. Only books without a usable TOC fall back
to splitting documents on the shallowest repeated heading level.
"""
import posixpath
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup, CData, Comment, NavigableString, Tag
from ebooklib import epub, ITEM_COVER, ITEM_DOCUMENT, ITEM_IMAGE

from src.core.audio.metadata import AudioMetadata
from src.core.sources.source import Chapter, FRONT_BACK_MATTER
from src.core.logger import logger
from src.core.naming import safe_filename

_HEADING_TAGS = ("h1", "h2", "h3", "h4")

# inserted right before a chosen heading so it survives get_text() as a
# splittable marker; NUL bytes never occur in real epub prose
_SECTION_BREAK = "\x00\x00SECTION-BREAK\x00\x00"

# kept as an alias so existing imports of ``EpubChapter`` keep working
EpubChapter = Chapter


class EpubBook:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve(True)
        logger.info(f"📖  Reading epub: {self.path.name}")
        self.book = epub.read_epub(str(self.path))
        self._chapters: Optional[list[EpubChapter]] = None

    # --- Dublin Core metadata helpers ---------------------------------------
    def _dc(self, name: str) -> Optional[str]:
        vals = self.book.get_metadata("DC", name)
        return vals[0][0] if vals else None

    @property
    def title(self) -> Optional[str]:
        return self._dc("title")

    @property
    def author(self) -> Optional[str]:
        return self._dc("creator")

    @property
    def language(self) -> Optional[str]:
        return self._dc("language")

    @property
    def publisher(self) -> Optional[str]:
        return self._dc("publisher")

    @property
    def description(self) -> Optional[str]:
        return self._dc("description")

    @property
    def date(self) -> Optional[str]:
        dates = self.book.get_metadata("DC", "date")
        if not dates:
            return None
        # prefer the publication event over modification, else first entry
        for value, attrs in dates:
            if str(attrs.get("{http://www.idpf.org/2007/opf}event", "")) == "publication":
                return value
        return dates[0][0]

    # --- chapters -----------------------------------------------------------
    @property
    def content_chapters(self) -> list[EpubChapter]:
        if self._chapters is None:
            self._chapters = self._extract_chapters()
        return self._chapters or []

    def _extract_chapters(self) -> list[EpubChapter]:
        documents: list[tuple[str, epub.EpubHtml, BeautifulSoup]] = []
        for idref, _linear in self.book.spine:
            item = self.book.get_item_with_id(idref)
            if item is None or item.get_type() != ITEM_DOCUMENT:
                continue
            stem = Path(item.get_name()).stem.lower()
            if stem in FRONT_BACK_MATTER:
                continue
            soup = BeautifulSoup(item.get_content(), "html.parser")
            documents.append((idref, item, soup))

        boundaries = self._toc_boundaries(documents)
        chapters: list[EpubChapter] = []
        active = None
        for idref, item, soup in documents:
            if not boundaries:
                sections = self._sections(soup)
            else:
                entries = boundaries.get(idref, [])
                titles = {}
                starts = {}
                for number, (node, title) in enumerate(entries):
                    marker = f"{_SECTION_BREAK}{number}\x00"
                    titles[marker] = title
                    starts[marker] = node if node is not None else soup
                    if node is None:
                        soup.insert(0, marker)
                    else:
                        node.insert_before(marker)
                pattern = "(" + "|".join(re.escape(m) for m in titles) + ")"
                parts = re.split(pattern, self._soup_to_text(soup)) if titles else [
                    self._soup_to_text(soup)]
                prefix = parts[0]
                preserved_opening = None
                if prefix.strip():
                    if active is not None:
                        if not active.text.strip():
                            active.narration_prefix = self._narration_prefix(
                                soup, active.title, prefix)
                        active.text += "\n" + prefix
                    elif titles:
                        # A leading fragment must not erase the chapter opening.
                        parts[2] = prefix + "\n" + parts[2]
                        preserved_opening = parts[1]
                    else:
                        title = self._chapter_title(soup) or f"Capítulo {len(chapters) + 1}"
                        chapters.append(EpubChapter(
                            index=len(chapters) + 1, doc_id=idref,
                            href=item.get_name(),
                            title=title,
                            text=prefix,
                            narration_prefix=self._narration_prefix(soup, title, prefix),
                        ))
                sections = [(titles[parts[i]], parts[i + 1],
                             "" if parts[i] == preserved_opening else self._narration_prefix(
                                 starts[parts[i]], titles[parts[i]], parts[i + 1]))
                            for i in range(1, len(parts), 2)]

            for title, text, narration_prefix in sections:
                if not text.strip() and not boundaries:
                    continue
                index = len(chapters) + 1
                chapters.append(EpubChapter(
                    index=index,
                    doc_id=idref,
                    href=item.get_name(),
                    title=title or f"Capítulo {index}",
                    text=text,
                    narration_prefix=narration_prefix,
                ))
                if boundaries:
                    active = chapters[-1]
        chapters = [chapter for chapter in chapters if chapter.text.strip()]
        for index, chapter in enumerate(chapters, 1):
            chapter.index = index
        logger.info(f"🔖  Found {len(chapters)} content chapter(s)")
        return chapters

    def _toc_boundaries(
            self, documents: list[tuple[str, epub.EpubHtml, BeautifulSoup]]
    ) -> dict[str, list[tuple[Optional[Tag], Optional[str]]]]:
        """Resolve the outermost usable TOC entries, never their subsections."""
        by_path = {
            posixpath.normpath(unquote(item.get_name())): (idref, soup)
            for idref, item, soup in documents
        }
        # ebooklib resolves EPUB3 nav paths against their directory, but leaves
        # EPUB2 NCX links relative to the NCX file.
        base = ""
        if not any(isinstance(item, epub.EpubNav) for item in self.book.get_items()):
            ncx = next((item for item in self.book.get_items()
                        if isinstance(item, epub.EpubNcx)), None)
            if ncx is not None:
                base = posixpath.dirname(ncx.get_name())
        boundaries = {}
        seen = set()

        def visit(entries):
            for entry in entries:
                node, children = entry if isinstance(entry, tuple) else (entry, [])
                href = getattr(node, "href", "") or ""
                target = urlsplit(href)
                path = posixpath.normpath(posixpath.join(base, unquote(target.path)))
                document = by_path.get(path)
                if (not href or target.scheme or target.netloc
                        or path.startswith(("/", "../")) or document is None):
                    visit(children)
                    continue
                idref, soup = document
                fragment = unquote(target.fragment)
                anchor = (soup.find(id=fragment) or soup.find("a", attrs={"name": fragment})
                          if fragment else None)
                if fragment and anchor is None:
                    visit(children)
                    continue
                if anchor is not None:
                    heading = anchor.find_parent(_HEADING_TAGS)
                    if heading is not None:
                        anchor = heading
                identity = (idref, id(anchor) if anchor is not None else None)
                if identity in seen:
                    continue
                seen.add(identity)
                title = " ".join((getattr(node, "title", "") or "").split())
                heading_title = (anchor.get_text(" ", strip=True)
                                 if anchor is not None and anchor.name in _HEADING_TAGS
                                 else self._chapter_title(soup))
                boundaries.setdefault(idref, []).append((anchor, title or heading_title))

        visit(self.book.toc)
        return boundaries

    def _sections(self, soup: BeautifulSoup) -> list[tuple[Optional[str], str, str]]:
        """Split one spine document into (title, text, narration prefix) sections.

        Normally a document is a single section. But if it contains headings
        at some level with two or more occurrences, split it there instead —
        this is what long single-file documents use to mark chapters.
        """
        headings = soup.find_all(_HEADING_TAGS)
        counts = Counter(h.name for h in headings)
        level = next((tag for tag in _HEADING_TAGS if counts.get(tag, 0) >= 2), None)
        chosen = [h for h in headings if h.name == level] if level else []
        if len(chosen) < 2:
            text = self._soup_to_text(soup)
            title = self._chapter_title(soup)
            return [(title, text, self._narration_prefix(soup, title, text))]

        titles = [heading.get_text(" ", strip=True) or None for heading in chosen]
        for heading in chosen:
            heading.insert_before(_SECTION_BREAK)
        text = self._soup_to_text(soup)
        prefix, *parts = text.split(_SECTION_BREAK)
        if prefix.strip():
            parts[0] = prefix + "\n" + parts[0]
        return [(title, part,
                 "" if number == 0 and prefix.strip() else self._narration_prefix(
                     heading, title, part))
                for number, (heading, title, part) in enumerate(zip(chosen, titles, parts))]

    @staticmethod
    def _narration_prefix(start: Tag, title: Optional[str], text: str) -> str:
        """Return only an actual leading heading, never a matching prose prefix."""
        elements = start.descendants if isinstance(start, BeautifulSoup) else start.next_elements
        heading = None
        for element in elements:
            if not isinstance(element, NavigableString):
                continue
            if (type(element) not in (NavigableString, CData)
                    or not element.strip() or _SECTION_BREAK in element
                    or element.find_parent(("head", "script", "style")) is not None):
                continue
            heading = element.find_parent(_HEADING_TAGS)
            break
        if heading is None:
            return ""
        opening = text.lstrip()
        prefix = heading.get_text("\n").strip()
        if not prefix or not opening.startswith(prefix):
            return ""

        # A subtitle is removable only when explicitly marked and, together
        # with the heading, it is the title the TOC actually announces.
        subtitle = None
        for sibling in heading.next_siblings:
            if isinstance(sibling, Comment) or (
                    isinstance(sibling, NavigableString) and not sibling.strip()):
                continue
            if isinstance(sibling, Tag):
                subtitle = sibling
            break
        if subtitle is not None:
            class_value = subtitle.get("class")
            classes = {value.casefold() for value in (
                class_value.split() if isinstance(class_value, str) else class_value or [])}
            explicit = (bool(classes & {"subtitle", "subtitulo", "subtítulo"})
                        or subtitle.get("epub:type") == "subtitle"
                        or subtitle.get("role") == "doc-subtitle")
            def normalize(value: str) -> str:
                return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKD", value.casefold()))

            combined = heading.get_text("", strip=True) + subtitle.get_text("", strip=True)
            if explicit and normalize(combined) == normalize(title or ""):
                tail = opening[len(prefix):]
                subtitle_text = subtitle.get_text("\n").strip()
                if subtitle_text and tail.lstrip().startswith(subtitle_text):
                    end = len(prefix) + len(tail) - len(tail.lstrip()) + len(subtitle_text)
                    prefix = opening[:end]
        return prefix

    @staticmethod
    def _soup_to_text(soup: BeautifulSoup) -> str:
        for tag in soup(["script", "style"]):
            tag.decompose()
        # newline between block elements so the splitter can see paragraph breaks
        return soup.get_text("\n")

    @staticmethod
    def _chapter_title(soup: BeautifulSoup) -> Optional[str]:
        for heading in _HEADING_TAGS:
            node = soup.find(heading)
            if node:
                title = node.get_text(" ", strip=True)
                if title:
                    return title
        return None

    @staticmethod
    def _first_line(text: str) -> Optional[str]:
        for line in text.splitlines():
            line = line.strip()
            if line:
                return (line[:60] + "…") if len(line) > 60 else line
        return None

    # --- cover --------------------------------------------------------------
    def extract_cover(self, dest_dir: str | Path) -> Optional[Path]:
        data = self._cover_bytes()
        if data is None:
            logger.warning("⚠️  No cover image found in epub")
            return None
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        cover_path = dest_dir / f"{self._safe(self.title or self.path.stem)} — cover.jpg"
        cover_path.write_bytes(data)
        logger.info(f"🖼️  Extracted cover: {cover_path.name}")
        return cover_path

    def _cover_bytes(self) -> Optional[bytes]:
        # 1) OPF <meta name="cover" content="id"> reference — ebooklib files this
        # under the "meta" tag, not a "cover" tag, so filter by attribute instead.
        for _, attrs in self.book.get_metadata("OPF", "meta"):
            if attrs.get("name") == "cover":
                cover_id = attrs.get("content")
                item = self.book.get_item_with_id(cover_id) if cover_id else None
                if item is not None:
                    return item.get_content()
        # 2) any item ebooklib already classified as the cover (ITEM_COVER),
        # or a plain image whose name/id looks like a cover
        for item in (*self.book.get_items_of_type(ITEM_COVER),
                     *self.book.get_items_of_type(ITEM_IMAGE)):
            name = item.get_name().lower()
            if "cover" in name or "cubierta" in name or "portada" in name:
                return item.get_content()
        # 3) largest image as a last resort
        images = [*self.book.get_items_of_type(ITEM_COVER),
                  *self.book.get_items_of_type(ITEM_IMAGE)]
        if images:
            return max(images, key=lambda i: len(i.get_content())).get_content()
        return None

    # --- metadata for tagging ----------------------------------------------
    def metadata_for(
            self, chapter: EpubChapter, cover: Optional[Path] = None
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
