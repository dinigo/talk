import os
import re
from collections.abc import Iterator, Sequence
from urllib.parse import urlparse

import trafilatura
from langdetect import detect

from src.core.config import SPLITTER_MAX_CHARS
from src.core.logger import logger
from src.core.audio.metadata import AudioMetadata, file_metadata, plain_text_metadata

NEWLINE_RE = re.compile(r"\n+")
SENTENCE_RE = re.compile(r"[!?]|(?<!\w)\.|\.(?!\w)")
CLAUSE_RE = re.compile(r"[;:]|(?<!\d),|,(?!\d)")

# Markdown syntax that must never reach the TTS as literal characters
_MD_CODE_FENCE_RE = re.compile(r"^\s*(```|~~~).*$", re.MULTILINE)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_MD_SETEXT_RE = re.compile(r"^\s{0,3}(=|-){3,}\s*$", re.MULTILINE)
_MD_QUOTE_RE = re.compile(r"^\s{0,3}>\s?", re.MULTILINE)
_MD_TABLE_DIVIDER_RE = re.compile(r"^\s*\|?[\s:|-]*\|[\s:|-]*$", re.MULTILINE)
_MD_TABLE_ROW_RE = re.compile(r"^\s*\|(.*)\|\s*$", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s{0,3}([-*+]|\d+[.)])\s+", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*{1,3}|_{1,3}|`+|~~)")


def markdown_to_speech_text(markdown: str) -> str:
    """Strip markdown syntax so a TTS model reads prose, not punctuation soup.

    Headings keep their words (they are chapter/section titles worth reading),
    tables collapse to comma-separated cells, and links keep their label but
    drop the URL — nobody wants an https address read aloud.
    """
    text = _MD_CODE_FENCE_RE.sub("", markdown)
    text = _MD_IMAGE_RE.sub("", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _MD_TABLE_DIVIDER_RE.sub("", text)
    text = _MD_TABLE_ROW_RE.sub(
        lambda m: ", ".join(
            cell.strip() for cell in m.group(1).split("|") if cell.strip()),
        text)
    text = _MD_SETEXT_RE.sub("", text)
    text = _MD_HEADING_RE.sub("", text)
    text = _MD_QUOTE_RE.sub("", text)
    text = _MD_BULLET_RE.sub("", text)
    text = _MD_EMPHASIS_RE.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


def chunk_text(
        text: str,
        min_chars_ratio: float = 0.5,
        max_chars: int = SPLITTER_MAX_CHARS,
        separators: Sequence[re.Pattern | str] = (NEWLINE_RE, SENTENCE_RE),
) -> Iterator[str]:
    fixed_separators = [
        re.compile(re.escape(sep)) if isinstance(sep, str)
        else sep
        for sep in separators
    ]

    min_chars = int(max_chars * min_chars_ratio)

    # remove spaces or tabs at the beginning or end of the line
    text = re.sub(r"^[ \t]+|[ \t]+$", "", text, flags=re.MULTILINE)
    # replace multiple contiguous spaces or tabs with a single space
    text = re.sub(r"[ \t]+", " ", text)
    # replace multiple contiguous newlines with a single newline
    text = re.sub(r"\n+", "\n", text)
    # ensure if a line ends with a word character, then there's a dot at the end of the line
    text = re.sub(r"(\w)(\n|$)", r"\1.\n", text)
    # remove the very last line if it is a number like `/^\d+\.$/`
    text = re.sub(r"^\d+\.$", "", text, flags=re.MULTILINE)
    # remove surrounding spaces and new lines
    text = text.strip().strip("\n")

    while text:

        if len(text) <= max_chars:
            yield text.strip().strip("\n")
            break

        window = text[:max_chars]

        best = None

        for priority, sep in enumerate(fixed_separators):
            for match in sep.finditer(window):
                pos = match.end()

                if pos >= min_chars:
                    best = (priority, pos)

        if best:
            split_pos = best[1]
        else:
            # No separator in window — look just past max_chars for a nearby boundary
            lookahead = text[:max_chars + max_chars // 4]
            next_break = None
            for sep in fixed_separators:
                for match in sep.finditer(lookahead):
                    pos = match.end()
                    if pos >= max_chars and (next_break is None or pos < next_break):
                        next_break = pos

            if next_break is not None:
                split_pos = next_break
            else:
                # Fall back to last word boundary to avoid mid-word cuts
                last_space = window.rfind(' ')
                split_pos = last_space if last_space > min_chars else max_chars

        yield text[:split_pos].rstrip()

        text = text[split_pos:].lstrip()


def _build_url_metadata(url: str, downloaded: str) -> AudioMetadata:
    metadata = trafilatura.extract_metadata(downloaded)
    parsed = urlparse(metadata.url or url)
    segments = list(filter(None, parsed.path.split('/')))
    slug = segments[-1] if segments else (parsed.hostname or url)
    alternative_title = slug.replace('-', ' ').replace('_', ' ').title()
    return AudioMetadata(
        url=metadata.url or url,
        date=metadata.date,
        title=metadata.title or alternative_title,
        artist=metadata.author or parsed.hostname,
        album_artist=metadata.sitename,
        album=metadata.sitename,
        comment=metadata.description,
        language=metadata.language,
        publisher=parsed.hostname,
        copyright=metadata.license,
        categories=metadata.categories,
        tags=metadata.tags,
        image_url=metadata.image,
    )


def get_article_metadata(url: str) -> AudioMetadata:
    """Download ``url`` and extract only its metadata (no body text extraction)."""
    downloaded = trafilatura.fetch_url(url)
    if downloaded is None:
        raise RuntimeError(f"Failed to download: {url}")
    return _build_url_metadata(url, downloaded)


def get_article_text(url: str) -> tuple[str, AudioMetadata]:
    logger.info(f'⬇️  Fetching url: {url}')
    downloaded = trafilatura.fetch_url(url)
    if downloaded is None:
        raise RuntimeError(f"Failed to download: {url}")
    text = trafilatura.extract(downloaded)
    audio_metadata = _build_url_metadata(url, downloaded)
    logger.info(f"🛠️  Extracting article: {audio_metadata.title}")
    if not text or text is None:
        raise RuntimeError(f"No article content could be extracted from: {url}")
    return text, audio_metadata


def detect_language(text: str, sample_size: int = 500) -> str:
    # Use first sample_size chars to avoid timeout on very long texts
    sample = text[:sample_size].strip()
    if not sample or len(sample) < 10:
        raise RuntimeError(f"Sample size is too small: {sample}")

    lang_code = detect(sample)
    logger.info(f"🚩  Language detection: {lang_code}")
    return lang_code


def text_factory(txt: str) -> tuple[str, AudioMetadata]:
    if txt is None or not txt:
        raise RuntimeError('No input provided')
    if txt.lower().startswith(('http://', 'https://')):
        logger.info('🔗  Detected a URL')
        return get_article_text(txt)
    if os.path.isfile(txt):
        logger.info('🧾  Detected a file')
        with open(txt) as file:
            return file.read(), file_metadata(txt)
    return txt, plain_text_metadata(txt)
