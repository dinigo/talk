"""Filename and title helpers shared across the front-ends.

Two small utilities that were previously copy-pasted (and, in the case of the
title stripping, subtly buggy) across ``audio.py``, ``cli.py`` and ``rss.py``.
"""
import re

# Characters that are illegal in filenames on common filesystems (Windows/macOS)
# — matches the sanitizer previously duplicated in cli.py, rss.py and ebook.epub.
_ILLEGAL_FS_CHARS = re.compile(r'[<>:"/\\|?*]')


def safe_filename(name: str, fallback: str = "Podcast") -> str:
    """Return ``name`` with filesystem-illegal characters replaced by ``_``.

    Falls back to ``fallback`` when the result is empty after stripping.
    """
    cleaned = _ILLEGAL_FS_CHARS.sub("_", name).strip()
    return cleaned or fallback


def strip_title_prefix(text: str, title: str) -> str:
    """Remove a leading ``title`` from ``text`` so the body doesn't repeat it.

    Unlike ``str.lstrip(title)`` — which strips any leading *characters* that
    appear in ``title`` and can therefore corrupt the start of the body — this
    removes ``title`` only when it is an actual leading prefix (ignoring
    surrounding whitespace), then strips leftover leading whitespace.
    """
    if not title:
        return text
    stripped = text.lstrip()
    title = title.strip()
    if title and stripped.startswith(title):
        return stripped[len(title):].lstrip()
    return text
