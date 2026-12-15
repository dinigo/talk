import re

from src.core.sources.text import chunk_text, markdown_to_speech_text, NEWLINE_RE, SENTENCE_RE


def _strip_ws(s: str) -> str:
    return re.sub(r"\s+", "", s)


def test_text_factory_recognizes_url_schemes_case_insensitively(monkeypatch):
    from src.core.sources import text

    requested = []
    result = ("Article body", object())

    def extract(url):
        requested.append(url)
        return result

    monkeypatch.setattr(text, "get_article_text", extract)
    for url in ("HTTP://example.com/one", "Https://example.com/two"):
        assert text.text_factory(url) is result
    assert requested == ["HTTP://example.com/one", "Https://example.com/two"]


def test_chunk_text_single_short_chunk():
    chunks = list(chunk_text("Short sentence.", max_chars=400))
    assert chunks == ["Short sentence."]


def test_chunk_text_splits_long_text():
    sentence = "This is a fairly long sentence used for testing the splitter. "
    text = sentence * 40
    chunks = list(chunk_text(text, max_chars=200))
    assert len(chunks) > 1
    # No chunk is empty.
    assert all(c.strip() for c in chunks)


def test_chunk_text_respects_max_chars_with_lookahead_tolerance():
    sentence = "Alpha beta gamma delta epsilon zeta eta theta. "
    text = sentence * 30
    max_chars = 120
    chunks = list(chunk_text(text, max_chars=max_chars))
    # The splitter may look a little past max_chars for a boundary; allow slack.
    assert all(len(c) <= int(max_chars * 1.5) for c in chunks)


def test_chunk_text_preserves_content():
    text = "One two three. Four five six. Seven eight nine. Ten eleven twelve."
    chunks = list(chunk_text(text, max_chars=25))
    # All the visible characters survive the round trip (whitespace may differ).
    assert _strip_ws("".join(chunks)) == _strip_ws(text.replace("\n", ""))


def test_chunk_text_accepts_custom_separators():
    text = "a; b; c; d; e; f; g; h; i; j; k; l; m; n; o; p; q; r; s; t"
    chunks = list(chunk_text(text, max_chars=15, separators=(NEWLINE_RE, SENTENCE_RE)))
    assert len(chunks) > 1


# --- markdown_to_speech_text -------------------------------------------------

def test_markdown_strips_heading_markers_but_keeps_the_words():
    assert markdown_to_speech_text("## Chapter One") == "Chapter One"


def test_markdown_strips_emphasis_and_code_ticks():
    result = markdown_to_speech_text("A **bold** and _italic_ and `code` word.")
    assert result == "A bold and italic and code word."


def test_markdown_keeps_link_label_and_drops_url():
    result = markdown_to_speech_text("See [the docs](https://example.com/a/b).")
    assert result == "See the docs."


def test_markdown_drops_images_entirely():
    result = markdown_to_speech_text("Before ![alt text](img.png) after.")
    assert "img.png" not in result
    assert "alt text" not in result
    assert "Before" in result and "after." in result


def test_markdown_collapses_table_rows_to_comma_separated_cells():
    table = "| Name | Age |\n| --- | --- |\n| Ada | 36 |"
    result = markdown_to_speech_text(table)
    assert "|" not in result
    assert "Name, Age" in result
    assert "Ada, 36" in result


def test_markdown_strips_bullet_and_quote_markers():
    result = markdown_to_speech_text("- first item\n> quoted line\n1. numbered")
    assert result == "first item\nquoted line\nnumbered"


def test_markdown_removes_code_fences():
    result = markdown_to_speech_text("Text.\n```python\nx = 1\n```\nMore.")
    assert "```" not in result
    assert "python" not in result
    assert "Text." in result and "More." in result


def test_markdown_leaves_plain_prose_untouched():
    prose = "A plain sentence, with a comma; and a semicolon."
    assert markdown_to_speech_text(prose) == prose
