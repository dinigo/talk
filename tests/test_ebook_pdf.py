"""Tests for :mod:`ebook.pdf`.

PDF fixtures are built at runtime with PyMuPDF so no binary blobs are committed.
"""
import pytest

pymupdf = pytest.importorskip("pymupdf")

from src.core.sources.source import open_book
from src.core.sources.pdf import PdfBook, ScannedPdfError


def _make_pdf(path, pages, toc=None, metadata=None):
    """Write a PDF whose ``pages`` is a list of (title, body) tuples.

    The title is drawn large so pymupdf4llm renders it as a markdown heading,
    the body as normal prose below it.
    """
    doc = pymupdf.open()
    for title, body in pages:
        page = doc.new_page()
        page.insert_text((72, 90), title, fontsize=24)
        page.insert_textbox(
            pymupdf.Rect(72, 120, 540, 700), body, fontsize=11)
    if toc:
        doc.set_toc(toc)
    if metadata:
        doc.set_metadata(metadata)
    doc.save(str(path))
    doc.close()
    return path


def _paragraph(word: str) -> str:
    return " ".join([f"{word} sentence number {i}." for i in range(12)])


class TestChapterExtraction:
    def test_splits_on_outline_titles(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha")),
             ("Beta Chapter", _paragraph("beta")),
             ("Gamma Chapter", _paragraph("gamma"))],
            toc=[[1, "Alpha Chapter", 1],
                 [1, "Beta Chapter", 2],
                 [1, "Gamma Chapter", 3]],
        )
        chapters = PdfBook(pdf).content_chapters

        assert [c.title for c in chapters] == [
            "Alpha Chapter", "Beta Chapter", "Gamma Chapter"]
        assert [c.index for c in chapters] == [1, 2, 3]
        assert "alpha sentence" in chapters[0].text
        assert "beta sentence" not in chapters[0].text

    def test_uses_shallowest_level_with_at_least_two_entries(self, tmp_path):
        """A lone level-1 entry is the book title, not a chapter: the real
        chapters live one level down and must not collapse into one."""
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha")),
             ("Beta Chapter", _paragraph("beta")),
             ("Gamma Chapter", _paragraph("gamma"))],
            toc=[[1, "The Whole Book", 1],
                 [2, "Alpha Chapter", 1],
                 [2, "Beta Chapter", 2],
                 [2, "Gamma Chapter", 3]],
        )
        chapters = PdfBook(pdf).content_chapters

        assert [c.title for c in chapters] == [
            "Alpha Chapter", "Beta Chapter", "Gamma Chapter"]

    def test_two_chapters_on_one_page_do_not_duplicate_text(self, tmp_path):
        """Splitting by outline *page number* would hand both chapters the whole
        page. Splitting on the title position in the text must not."""
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 90), "First Half", fontsize=24)
        page.insert_textbox(pymupdf.Rect(72, 110, 540, 330),
                            _paragraph("alpha"), fontsize=11)
        page.insert_text((72, 380), "Second Half", fontsize=24)
        page.insert_textbox(pymupdf.Rect(72, 400, 540, 700),
                            _paragraph("beta"), fontsize=11)
        doc.set_toc([[1, "First Half", 1], [1, "Second Half", 1]])
        pdf = tmp_path / "shared.pdf"
        doc.save(str(pdf))
        doc.close()

        chapters = PdfBook(pdf).content_chapters

        assert len(chapters) == 2
        assert "alpha sentence" in chapters[0].text
        assert "beta sentence" not in chapters[0].text
        assert "beta sentence" in chapters[1].text
        assert "alpha sentence" not in chapters[1].text

    def test_falls_back_to_markdown_headings_without_outline(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha")),
             ("Beta Chapter", _paragraph("beta"))],
        )
        chapters = PdfBook(pdf).content_chapters

        assert len(chapters) == 2
        assert "alpha sentence" in chapters[0].text
        assert "beta sentence" in chapters[1].text

    def test_single_chapter_when_nothing_to_split_on(self, tmp_path):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(72, 72, 540, 700),
                            _paragraph("lonely"), fontsize=11)
        pdf = tmp_path / "flat.pdf"
        doc.save(str(pdf))
        doc.close()

        chapters = PdfBook(pdf).content_chapters

        assert len(chapters) == 1
        assert "lonely sentence" in chapters[0].text

    def test_drops_front_and_back_matter(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha")),
             ("Notes", _paragraph("endnote"))],
            toc=[[1, "Alpha Chapter", 1], [1, "Notes", 2]],
        )
        chapters = PdfBook(pdf).content_chapters

        assert [c.title for c in chapters] == ["Alpha Chapter"]

    def test_chapter_text_has_no_markdown_syntax(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha")),
             ("Beta Chapter", _paragraph("beta"))],
            toc=[[1, "Alpha Chapter", 1], [1, "Beta Chapter", 2]],
        )
        text = PdfBook(pdf).content_chapters[0].text

        assert "#" not in text
        assert "**" not in text


class TestMetadata:
    def test_prefers_document_metadata(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha"))],
            metadata={"title": "Real Title", "author": "Ada Lovelace"},
        )
        book = PdfBook(pdf)

        assert book.title == "Real Title"
        assert book.author == "Ada Lovelace"

    def test_falls_back_to_first_heading_then_filename(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "Fallback Name.pdf",
            [("Alpha Chapter", _paragraph("alpha"))],
            metadata={"title": "", "author": ""},
        )
        book = PdfBook(pdf)

        assert book.title == "Alpha Chapter"
        assert book.author is None

    def test_falls_back_to_filename_without_any_heading(self, tmp_path):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(72, 72, 540, 700),
                            _paragraph("plain"), fontsize=11)
        doc.set_metadata({"title": "", "author": ""})
        pdf = tmp_path / "Fallback Name.pdf"
        doc.save(str(pdf))
        doc.close()

        assert PdfBook(pdf).title == "Fallback Name"

    def test_formats_pdf_date(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha"))],
            metadata={"creationDate": "D:20260622115737+00'00'"},
        )

        assert PdfBook(pdf).date == "2026-06-22"

    def test_metadata_for_tags_chapter(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf",
            [("Alpha Chapter", _paragraph("alpha")),
             ("Beta Chapter", _paragraph("beta"))],
            toc=[[1, "Alpha Chapter", 1], [1, "Beta Chapter", 2]],
            metadata={"title": "Real Title", "author": "Ada Lovelace"},
        )
        book = PdfBook(pdf)
        chapter = book.content_chapters[1]
        metadata = book.metadata_for(chapter)

        assert metadata.title == "Beta Chapter"
        assert metadata.album == "Real Title"
        assert metadata.artist == "Ada Lovelace"
        assert metadata.track == "2"
        assert metadata.genre == "Audiobook"


class TestCover:
    def test_renders_first_page_when_no_embedded_image(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf", [("Alpha Chapter", _paragraph("alpha"))])
        cover = PdfBook(pdf).extract_cover(tmp_path / "out")

        assert cover is not None
        assert cover.is_file()
        assert cover.stat().st_size > 0
        assert cover.suffix == ".jpg"


class TestScannedPdf:
    def test_rejects_pdf_without_text_layer(self, tmp_path):
        doc = pymupdf.open()
        doc.new_page()
        pdf = tmp_path / "scan.pdf"
        doc.save(str(pdf))
        doc.close()

        with pytest.raises(ScannedPdfError, match="ocrmypdf"):
            PdfBook(pdf)


class TestOpenBook:
    def test_dispatches_pdf(self, tmp_path):
        pdf = _make_pdf(
            tmp_path / "book.pdf", [("Alpha Chapter", _paragraph("alpha"))])

        assert isinstance(open_book(pdf), PdfBook)

    def test_rejects_unknown_extension(self, tmp_path):
        other = tmp_path / "notes.txt"
        other.write_text("hello")

        with pytest.raises(ValueError, match="Unsupported book format"):
            open_book(other)


class TestFlatten:
    """The offset map must survive NFKC expanding a character.

    Whole-string normalisation would shift every offset after a ligature and
    cut chapters at the wrong place.
    """

    def test_offsets_point_back_at_original_characters(self):
        from src.core.sources.pdf import _flatten

        original = "The \ufb01rst Chapter"  # "ﬁ" expands to "fi" under NFKC
        flat, offsets = _flatten(original)

        assert flat == "the first chapter"
        assert len(flat) == len(offsets)
        found = flat.find("chapter")
        assert original[offsets[found]:] == "Chapter"

    def test_collapses_whitespace_and_trims_edges(self):
        from src.core.sources.pdf import _flatten

        flat, offsets = _flatten("  Alpha \n\n  Beta  ")

        assert flat == "alpha beta"
        assert len(flat) == len(offsets)


def test_publisher_is_not_the_pdf_producer_tool(tmp_path):
    """The PDF "producer" names the writing tool, not a publisher."""
    pdf = _make_pdf(
        tmp_path / "book.pdf",
        [("Alpha Chapter", _paragraph("alpha"))],
        metadata={"producer": "Skia/PDF m151"},
    )

    assert PdfBook(pdf).publisher is None
