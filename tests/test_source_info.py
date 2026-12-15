from unittest.mock import patch

import pytest

from src.core.audio.metadata import AudioMetadata
from src.core.sources.source_info import (
    BookResource, DirectoryResource, FileResource, PlainTextResource,
    ResourceKind, ResourceMetadata, UrlResource, get_resource_metadata,
)


def test_url_is_article_with_lazy_title():
    with patch("src.core.sources.source_info.get_article_metadata",
               return_value=AudioMetadata(title="Hello")) as fetch:
        res = get_resource_metadata("https://example.com/a")
        assert isinstance(res, UrlResource)
        assert res.kind == ResourceKind.ARTICLE
        fetch.assert_not_called()
        assert res.title == "Hello"
        assert res.title == "Hello"
        fetch.assert_called_once()


def test_directory_is_audiobook(tmp_path):
    d = tmp_path / "My Book"
    d.mkdir()
    res = get_resource_metadata(str(d))
    assert isinstance(res, DirectoryResource)
    assert res.kind == ResourceKind.AUDIOBOOK
    assert res.title == "My Book"


def test_book_file_is_audiobook(tmp_path):
    f = tmp_path / "book.epub"
    f.write_bytes(b"x")

    class _Book:
        title = "Real Title"

    with patch("src.core.sources.source_info.open_book", return_value=_Book()):
        res = get_resource_metadata(str(f))
        assert isinstance(res, BookResource)
        assert res.kind == ResourceKind.AUDIOBOOK
        assert res.title == "Real Title"


def test_book_without_title_falls_back_to_stem(tmp_path):
    f = tmp_path / "untitled.pdf"
    f.write_bytes(b"x")

    class _Book:
        title = None

    with patch("src.core.sources.source_info.open_book", return_value=_Book()):
        assert get_resource_metadata(str(f)).title == "untitled"


def test_plain_file_is_article(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("hi")
    res = get_resource_metadata(str(f))
    assert isinstance(res, FileResource)
    assert res.kind == ResourceKind.ARTICLE
    assert res.title == "notes"


@pytest.mark.parametrize("text", ["", "one two three four five six"])
def test_plain_text_is_article(text):
    res = get_resource_metadata(text)
    assert isinstance(res, PlainTextResource)
    assert res.kind == ResourceKind.ARTICLE
    assert (res.title or "").startswith("Readify Audio - ")


def test_all_resources_satisfy_protocol(tmp_path):
    assert isinstance(get_resource_metadata("https://x.y"), ResourceMetadata)
    assert isinstance(get_resource_metadata("text"), ResourceMetadata)
