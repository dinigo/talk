"""Tests for :mod:`src.core.sources.markdown`."""
import pytest

from src.core.sources.markdown import MarkdownBook
from src.core.sources.source import Book, is_supported, open_book

DOC = """---
title: My Book
author: Ana Autora
---
# Chapter One

Some **bold** and *italic* text with a [link](https://example.com/x) and `code`.

![pic](img.png)

> quoted line

- item one
- item two

| a | b |
|---|---|
| 1 | 2 |

```python
# not a heading
print("x")
```

<div>html</div>

# Chapter Two

Second chapter body.
"""


def _write(tmp_path, text, name="book.md"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_dispatch_and_support(tmp_path):
    assert is_supported("a.MD") and is_supported("a.markdown")
    book = open_book(_write(tmp_path, DOC))
    assert isinstance(book, MarkdownBook) and isinstance(book, Book)
    with pytest.raises(ValueError, match="markdown"):
        open_book(tmp_path / "x.txt")


def test_front_matter_and_chapters(tmp_path):
    book = MarkdownBook(_write(tmp_path, DOC))
    assert (book.title, book.author) == ("My Book", "Ana Autora")
    chapters = book.content_chapters
    assert [c.title for c in chapters] == ["Chapter One", "Chapter Two"]
    assert [c.index for c in chapters] == [1, 2]
    text = chapters[0].text
    for bad in ("**", "`", "](", "http", "![", ">", "|", "<div>", "- item"):
        assert bad not in text
    assert "link" in text and "item one" in text and "print" in text.lower()
    assert chapters[1].text.endswith("Second chapter body.")


def test_code_fence_hash_not_heading(tmp_path):
    book = MarkdownBook(_write(tmp_path, DOC))
    assert len(book.content_chapters) == 2


def test_title_fallbacks(tmp_path):
    assert MarkdownBook(_write(tmp_path, "# Heading Title\n\nbody\n")).title == "Heading Title"
    assert MarkdownBook(_write(tmp_path, "just text\n", "stem_name.md")).title == "stem_name"


def test_no_headings_single_chapter(tmp_path):
    book = MarkdownBook(_write(tmp_path, "plain *text* only\n", "plain.md"))
    chapters = book.content_chapters
    assert len(chapters) == 1
    assert chapters[0].title == "plain" and chapters[0].text == "plain text only"


def test_shallowest_level_and_intro(tmp_path):
    intro = "Intro paragraph that is long enough to count as real content. " * 2
    book = MarkdownBook(_write(tmp_path, f"{intro}\n\n## A\n\nx\n\n### sub\n\ny\n\n## B\n\nz\n"))
    assert [c.title for c in book.content_chapters] == ["book", "A", "B"]
    assert "sub" in book.content_chapters[1].text


def test_trivial_intro_dropped_and_front_matter_filtered(tmp_path):
    book = MarkdownBook(_write(tmp_path, "tiny\n\n# Notes\n\nskip\n\n# Real\n\nkeep\n"))
    assert [c.title for c in book.content_chapters] == ["Real"]


def test_metadata_and_cover(tmp_path):
    (tmp_path / "img.png").write_bytes(b"png")
    book = MarkdownBook(_write(tmp_path, DOC))
    cover = book.extract_cover(tmp_path / "out")
    assert cover is not None and cover.read_bytes() == b"png"
    md = book.metadata_for(book.content_chapters[1], cover)
    assert (md.title, md.album, md.track) == ("Chapter Two", "My Book", "2")
    assert MarkdownBook(_write(tmp_path, "# T\n\nx\n", "n.md")).extract_cover(tmp_path) is None
