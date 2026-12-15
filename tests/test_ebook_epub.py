"""Tests for :mod:`ebook.epub`.

EPUB fixtures are built at runtime with :mod:`zipfile` so no binary blobs are
committed.
"""
import zipfile

import pytest
from bs4 import BeautifulSoup

from src.core.sources.epub import EpubBook

_CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />
  </rootfiles>
</container>"""

_NAV = '<html><body><nav epub:type="toc"><ol>{toc}</ol></nav></body></html>'


def _opf(manifest_items: str, spine_items: str, meta: str = "",
         nav_href: str = "nav.xhtml") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">urn:uuid:test</dc:identifier>
    <dc:title>Test Book</dc:title>
    <dc:creator>Test Author</dc:creator>
    <dc:language>es</dc:language>
    {meta}
  </metadata>
  <manifest>
    <item id="nav" href="{nav_href}" media-type="application/xhtml+xml" properties="nav" />
    {manifest_items}
  </manifest>
  <spine>
    {spine_items}
  </spine>
</package>"""


def _make_epub(path, docs: dict[str, str], manifest_extra: str = "", meta: str = "",
               toc: str = "", nav_href: str = "nav.xhtml"):
    """Write spine documents and an explicitly supplied TOC (empty by default)."""
    manifest_items = "".join(
        f'<item id="doc{i}" href="{href}" media-type="application/xhtml+xml" />'
        for i, href in enumerate(docs)
    ) + manifest_extra
    spine_items = "".join(f'<itemref idref="doc{i}" />' for i in range(len(docs)))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OEBPS/content.opf", _opf(manifest_items, spine_items, meta, nav_href))
        z.writestr(f"OEBPS/{nav_href}", _NAV.format(toc=toc))
        for href, body in docs.items():
            z.writestr(f"OEBPS/{href}", f"<html><body>{body}</body></html>")
    return path


def _assert_text_conserved(chapters, bodies):
    expected = "".join(BeautifulSoup(body, "html.parser").get_text() for body in bodies)
    assert "".join("".join(c.text.split()) for c in chapters) == "".join(expected.split())


class TestChapterExtraction:
    def test_splits_one_chapter_per_spine_document(self, tmp_path):
        epub = _make_epub(tmp_path / "book.epub", {
            "text/c1.xhtml": "<h1>Alpha Chapter</h1><p>alpha text</p>",
            "text/c2.xhtml": "<h1>Beta Chapter</h1><p>beta text</p>",
        })
        chapters = EpubBook(epub).content_chapters

        assert [c.title for c in chapters] == ["Alpha Chapter", "Beta Chapter"]
        assert [c.index for c in chapters] == [1, 2]
        assert "alpha text" in chapters[0].text
        assert "beta text" not in chapters[0].text

    def test_splits_single_document_packing_the_whole_book_on_headings(self, tmp_path):
        """Some exports (e.g. one long web page) pack every chapter into a
        single spine document instead of one file per chapter; the internal
        headings must still be split into separate chapters."""
        body = (
            "<h1>INTRODUCCIÓN</h1><p>intro text</p>"
            "<h1>CAPÍTULO PRIMERO</h1><p>alpha text</p>"
            "<h1>CAPÍTULO SEGUNDO</h1><p>beta text</p>"
        )
        epub = _make_epub(tmp_path / "book.epub", {"text/content.xhtml": body})
        chapters = EpubBook(epub).content_chapters

        assert [c.title for c in chapters] == [
            "INTRODUCCIÓN", "CAPÍTULO PRIMERO", "CAPÍTULO SEGUNDO"]
        assert [c.index for c in chapters] == [1, 2, 3]
        assert "alpha text" in chapters[1].text
        assert "beta text" not in chapters[1].text
        assert "beta text" in chapters[2].text

    def test_uses_shallowest_heading_level_with_at_least_two_occurrences(self, tmp_path):
        """A lone <h1> is the book title, not a chapter heading: the real
        chapters are the <h2>s underneath it and must not collapse into one."""
        body = (
            "<h1>Whole Book Title</h1><p>Opening before the first subheading.</p>"
            "<h2>Alpha Chapter</h2><p>alpha text</p>"
            "<h2>Beta Chapter</h2><p>beta text</p>"
        )
        epub = _make_epub(tmp_path / "book.epub", {"text/content.xhtml": body})
        chapters = EpubBook(epub).content_chapters

        assert [c.title for c in chapters] == ["Alpha Chapter", "Beta Chapter"]
        assert "Whole Book Title" in chapters[0].text
        assert "Opening before the first subheading." in chapters[0].text
        assert [c.narration_prefix for c in chapters] == ["", "Beta Chapter"]
        _assert_text_conserved(chapters, [body])

    def test_single_heading_document_stays_one_chapter(self, tmp_path):
        epub = _make_epub(tmp_path / "book.epub", {
            "text/content.xhtml": "<h1>Only Chapter</h1><p>alpha text</p>",
        })
        chapters = EpubBook(epub).content_chapters

        assert len(chapters) == 1
        assert chapters[0].title == "Only Chapter"
        assert chapters[0].narration_prefix == "Only Chapter"

    def test_single_toc_chapter_keeps_opening_and_repeated_subheadings(self, tmp_path):
        body = (
            "<h1>Principal chapter</h1><p>Opening prose before any subsection.</p>"
            "<h2><small>F</small><span>irst subsection</span></h2><p>First prose.</p>"
            "<h2><small>S</small><span>econd subsection</span></h2><p>Last prose.</p>"
        )
        path = _make_epub(tmp_path / "book.epub", {"text/content.xhtml": body},
                          toc='<li><a href="text/content.xhtml">Book</a></li>')
        chapters = EpubBook(path).content_chapters

        assert [c.title for c in chapters] == ["Book"]
        _assert_text_conserved(chapters, [body])

    def test_toc_hierarchy_and_spine_order_preserve_complete_principal_chapters(self, tmp_path):
        docs = {
            "text/cover.xhtml": "<p>Excluded cover.</p>",
            "text/epigraph.xhtml": "<p>Epigraph before the TOC chapters.</p>",
            "text/one.xhtml": (
                "<h1>One</h1><p>Chapter one opening.</p>"
                '<h2 id="a"><small>A</small><span>lpha</span></h2><p>Alpha prose.</p>'
                '<h2 id="b">Beta</h2><p>Beta prose.</p>'
            ),
            "text/acknowledgements.xhtml": "<p>Excluded acknowledgements.</p>",
            "text/two.xhtml": "<h1>Two</h1><p>Chapter two opening.</p>",
            "text/notes.xhtml": "<p>Excluded notes.</p>",
        }
        toc = (
            '<li><a href="text/two.xhtml">Second chapter</a></li>'
            '<li><a href="text/one.xhtml">First chapter</a><ol>'
            '<li><a href="text/one.xhtml#a">Alpha</a><ol>'
            '<li><a href="text/one.xhtml#b">Nested Beta</a></li></ol></li>'
            '<li><a href="text/one.xhtml#b">Beta</a></li></ol></li>'
            '<li><a href="text/cover.xhtml">Cover</a></li>'
            '<li><a href="text/notes.xhtml">Notes</a></li>'
        )
        chapters = EpubBook(_make_epub(tmp_path / "book.epub", docs, toc=toc)).content_chapters

        assert [c.title for c in chapters] == ["Capítulo 1", "First chapter", "Second chapter"]
        assert [c.href for c in chapters] == [
            "text/epigraph.xhtml", "text/one.xhtml", "text/two.xhtml"]
        _assert_text_conserved(chapters, [
            docs["text/epigraph.xhtml"], docs["text/one.xhtml"], docs["text/two.xhtml"]])

    def test_top_level_fragments_resolve_encoded_relative_links_in_document_order(self, tmp_path):
        body = (
            "<p>Opening before the first anchor.</p>"
            '<h1><span id="priméro">First</span> chapter</h1><p>First prose.</p>'
            "<h2>Not another chapter</h2><p>Still first.</p>"
            '<h1><a name="segúndo"></a>Second chapter</h1><p>Second prose.</p>'
        )
        toc = (
            '<li><a href="../text/caf%C3%A9.xhtml#seg%C3%BAndo">Second TOC title</a></li>'
            '<li><a href="../text/caf%C3%A9.xhtml#prim%C3%A9ro">First TOC title</a></li>'
        )
        chapters = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/café.xhtml": body}, toc=toc,
            nav_href="navigation/nav.xhtml",
        )).content_chapters

        assert [c.title for c in chapters] == ["First TOC title", "Second TOC title"]
        assert "Opening before the first anchor." in chapters[0].text
        assert "Second prose." not in chapters[0].text
        assert [c.doc_id for c in chapters] == ["doc0", "doc0"]
        assert [c.narration_prefix for c in chapters] == ["", "Second chapter"]
        _assert_text_conserved(chapters, [body])

    def test_toc_chapter_continues_across_spine_documents_until_next_anchor(self, tmp_path):
        docs = {
            "text/one.xhtml": "<h1>One</h1><p>Opening.</p>",
            "text/continuation.xhtml": (
                "<h2>First subsection</h2><p>Continued prose.</p>"
                "<h2>Second subsection</h2><p>More continuation.</p>"
            ),
            "text/shared.xhtml": (
                "<p>End of chapter one.</p>"
                '<h1 id="two">Two</h1><p>Opening of chapter two.</p>'
            ),
            "text/end.xhtml": "<p>End of chapter two.</p>",
        }
        toc = (
            '<li><a href="text/one.xhtml">One</a></li>'
            '<li><a href="text/shared.xhtml#two">Two</a></li>'
        )
        chapters = EpubBook(_make_epub(tmp_path / "book.epub", docs, toc=toc)).content_chapters

        assert [c.title for c in chapters] == ["One", "Two"]
        assert "End of chapter one." in chapters[0].text
        assert "Opening of chapter two." not in chapters[0].text
        assert "End of chapter two." in chapters[1].text
        _assert_text_conserved(chapters, docs.values())

    @pytest.mark.parametrize("toc", [
        "",
        '<li><a href="missing.xhtml">Missing document</a></li>',
        '<li><a href="text/content.xhtml#missing">Missing anchor</a></li>',
        '<li><a href="https://example.com/text/content.xhtml">External link</a></li>',
        '<li><a href="../text/content.xhtml">Outside package</a></li>',
    ])
    def test_unusable_toc_falls_back_to_complete_headings_without_losing_prose(self, tmp_path, toc):
        body = (
            "<p>Preserve this opening.</p>"
            "<h1><small>A</small><span>lpha chapter</span></h1><p>Alpha prose.</p>"
            "<h1><small>B</small><span>eta chapter</span></h1><p>Beta prose.</p>"
        )
        chapters = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body}, toc=toc,
        )).content_chapters

        assert [c.title for c in chapters] == ["A lpha chapter", "B eta chapter"]
        alpha_prefix, beta_prefix = (c.narration_prefix for c in chapters)
        assert alpha_prefix is not None and beta_prefix is not None
        assert ["".join(prefix.split()) for prefix in (alpha_prefix, beta_prefix)] == ["", "Betachapter"]
        assert "\n" in beta_prefix
        _assert_text_conserved(chapters, [body])

    def test_unlinked_toc_group_uses_its_principal_children(self, tmp_path):
        docs = {
            "text/one.xhtml": "<h1>One</h1><p>First prose.</p>",
            "text/two.xhtml": "<h1>Two</h1><p>Second prose.</p>",
        }
        toc = (
            "<li><span>Part One</span><ol>"
            '<li><a href="text/one.xhtml">First chapter</a></li>'
            '<li><a href="text/two.xhtml">Second chapter</a></li>'
            "</ol></li>"
        )
        chapters = EpubBook(_make_epub(tmp_path / "book.epub", docs, toc=toc)).content_chapters

        assert [c.title for c in chapters] == ["First chapter", "Second chapter"]
        _assert_text_conserved(chapters, docs.values())

    def test_toc_boundary_in_empty_document_owns_following_prose(self, tmp_path):
        docs = {
            "text/one.xhtml": "<p>First chapter prose.</p>",
            "text/two.xhtml": "",
            "text/continuation.xhtml": "<p>Second chapter prose.</p>",
        }
        toc = (
            '<li><a href="text/one.xhtml">First</a></li>'
            '<li><a href="text/two.xhtml">Second</a></li>'
        )
        chapters = EpubBook(_make_epub(tmp_path / "book.epub", docs, toc=toc)).content_chapters

        assert [c.title for c in chapters] == ["First", "Second"]
        assert "Second chapter prose." not in chapters[0].text
        _assert_text_conserved(chapters, docs.values())

    def test_epub2_ncx_hierarchy_and_relative_encoded_paths(self, tmp_path):
        body = (
            "<h1>Complete chapter</h1><p>Opening prose.</p>"
            '<h2 id="subsection">Subsection</h2><p>More prose.</p>'
            "<h2>Another subsection</h2><p>Last prose.</p>"
        )
        opf = _opf(
            '<item id="doc0" href="text/café.xhtml" media-type="application/xhtml+xml" />'
            '<item id="ncx" href="navigation/toc.ncx" media-type="application/x-dtbncx+xml" />',
            '<itemref idref="doc0" />',
        ).replace(
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />',
            "",
        ).replace('<spine>', '<spine toc="ncx">').replace('version="3.0"', 'version="2.0"')
        ncx = """<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
          <navMap><navPoint id="one"><navLabel><text>Principal chapter</text></navLabel>
            <content src="../text/caf%C3%A9.xhtml" />
            <navPoint id="sub"><navLabel><text>Subsection</text></navLabel>
              <content src="../text/caf%C3%A9.xhtml#subsection" />
            </navPoint>
          </navPoint></navMap>
        </ncx>"""
        path = tmp_path / "book.epub"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", _CONTAINER)
            z.writestr("OEBPS/content.opf", opf)
            z.writestr("OEBPS/navigation/toc.ncx", ncx)
            z.writestr("OEBPS/text/café.xhtml", f"<html><body>{body}</body></html>")
        chapters = EpubBook(path).content_chapters

        assert [c.title for c in chapters] == ["Principal chapter"]
        _assert_text_conserved(chapters, [body])

    @pytest.mark.parametrize("toc_title", [
        "Capítulo Uno. ¿Para amar o para comer?",
        "Capitulo Uno. ¿Para amar o para comer?",
    ])
    def test_narration_prefix_includes_real_formatted_heading_and_explicit_subtitle(self, tmp_path, toc_title):
        body = (
            '<h1 title="Capítulo Uno. ¿Para amar o para comer?">C<small>APÍTULO UNO</small></h1>'
            '<p class="subtitulo">¿Para amar o para comer?</p>'
            '<div class="epigrafe"><p>Keep this quotation.</p></div>'
            "<p>The chapter opening must remain untouched.</p>"
        )
        toc = f'<li><a href="text/content.xhtml">{toc_title}</a></li>'
        book = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body}, toc=toc))
        chapter, = book.content_chapters

        prefix = chapter.narration_prefix
        assert prefix is not None
        assert "".join(prefix.split()) == "CAPÍTULOUNO¿Paraamaroparacomer?"
        assert "\n" in prefix
        assert chapter.text.lstrip().startswith(prefix)
        assert "Keep this quotation." not in prefix
        assert "The chapter opening" not in prefix
        original = book.book.get_item_with_id("doc0")
        assert chapter.text.strip() == book._soup_to_text(
            BeautifulSoup(original.get_content(), "html.parser")).strip()
        _assert_text_conserved([chapter], [body])

    @pytest.mark.parametrize("subtitle", [
        '<p class="subtitulo">Different subtitle</p>',
        "<p>TOC subtitle</p>",
        '<p>Intervening prose.</p><p class="subtitulo">TOC subtitle</p>',
    ])
    def test_narration_prefix_does_not_consume_nonmatching_or_noncontiguous_subtitle(self, tmp_path, subtitle):
        body = "<h1>Source heading</h1>" + subtitle + "<p>Body prose.</p>"
        toc = '<li><a href="text/content.xhtml">Source heading: TOC subtitle</a></li>'
        chapter, = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body}, toc=toc,
        )).content_chapters

        assert chapter.narration_prefix == "Source heading"
        _assert_text_conserved([chapter], [body])

    def test_narration_prefix_uses_source_heading_even_when_toc_label_differs(self, tmp_path):
        body = "<h1><small>Actual</small> source heading</h1><p>Opening prose.</p>"
        toc = '<li><a href="text/content.xhtml">Different display title</a></li>'
        chapter, = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body}, toc=toc,
        )).content_chapters

        assert chapter.title == "Different display title"
        prefix = chapter.narration_prefix
        assert prefix is not None
        assert "".join(prefix.split()) == "Actualsourceheading"
        assert "\n" in prefix
        _assert_text_conserved([chapter], [body])

    @pytest.mark.parametrize("body,href", [
        ("<p>Display title starts this prose.</p>", "text/content.xhtml"),
        ('<p id="start">Display title</p><h1>Display title</h1><p>More prose.</p>',
         "text/content.xhtml#start"),
        ('<div id="start"><p>Display title</p><h1>Display title</h1></div>',
         "text/content.xhtml#start"),
        ('<a id="start"></a><p>Display title</p><h1>Display title</h1>',
         "text/content.xhtml#start"),
        ('<p>Display title</p><h1 id="start">Display title</h1>',
         "text/content.xhtml#start"),
    ])
    def test_narration_prefix_never_matches_prose_instead_of_a_leading_heading(self, tmp_path, body, href):
        toc = f'<li><a href="{href}">Display title</a></li>'
        chapter, = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body}, toc=toc,
        )).content_chapters

        assert chapter.narration_prefix == ""
        _assert_text_conserved([chapter], [body])

    @pytest.mark.parametrize("body", [
        '<div id="start"><h1><span>Actual heading</span></h1><p>Body prose.</p></div>',
        '<a id="start"></a><h1>Actual heading</h1><p>Body prose.</p>',
        '<h1><span id="start">Actual heading</span></h1><p>Body prose.</p>',
    ])
    def test_narration_prefix_follows_arbitrary_toc_anchor_to_its_leading_heading(self, tmp_path, body):
        toc = '<li><a href="text/content.xhtml#start">Display title</a></li>'
        chapter, = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body}, toc=toc,
        )).content_chapters

        assert chapter.narration_prefix == "Actual heading"
        _assert_text_conserved([chapter], [body])

    def test_narration_prefix_preserves_heading_only_start_and_continuation(self, tmp_path):
        docs = {
            "text/one.xhtml": "<h1>C<small>HAPTER ONE</small></h1>",
            "text/continuation.xhtml": "<p>Chapter one opening prose.</p>",
            "text/two.xhtml": "<h1>Two</h1><p>Chapter two prose.</p>",
        }
        toc = (
            '<li><a href="text/one.xhtml">Chapter One</a></li>'
            '<li><a href="text/two.xhtml">Chapter Two</a></li>'
        )
        chapters = EpubBook(_make_epub(tmp_path / "book.epub", docs, toc=toc)).content_chapters

        first_prefix, second_prefix = (c.narration_prefix for c in chapters)
        assert first_prefix is not None and second_prefix is not None
        assert ["".join(prefix.split()) for prefix in (first_prefix, second_prefix)] == ["CHAPTERONE", "Two"]
        assert "Chapter one opening prose." in chapters[0].text
        _assert_text_conserved(chapters, docs.values())

    def test_empty_toc_document_captures_heading_from_initial_continuation(self, tmp_path):
        docs = {
            "text/start.xhtml": "",
            "text/content.xhtml": "<h1>Actual heading</h1><p>Prose.</p>",
        }
        toc = '<li><a href="text/start.xhtml">TOC title</a></li>'
        chapter, = EpubBook(_make_epub(tmp_path / "book.epub", docs, toc=toc)).content_chapters

        assert chapter.narration_prefix == "Actual heading"
        _assert_text_conserved([chapter], docs.values())

    def test_heading_fallback_does_not_remove_opening_prose_identical_to_heading(self, tmp_path):
        body = "<p>One</p><h1>One</h1><p>First prose.</p><h1>Two</h1><p>Second prose.</p>"
        chapters = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body},
        )).content_chapters

        assert [c.narration_prefix for c in chapters] == ["", "Two"]
        _assert_text_conserved(chapters, [body])

    def test_heading_fallback_without_headings_marks_prefix_explicitly_absent(self, tmp_path):
        body = "<p>Opening prose only.</p>"
        chapter, = EpubBook(_make_epub(
            tmp_path / "book.epub", {"text/content.xhtml": body},
        )).content_chapters

        assert chapter.narration_prefix == ""
        _assert_text_conserved([chapter], [body])


class TestCover:
    def test_finds_epub3_cover_item_declared_via_opf_meta(self, tmp_path):
        """Regression test: ebooklib classifies a <meta name="cover"> image as
        ITEM_COVER (not ITEM_IMAGE), and files the OPF reference under a
        "meta" tag rather than a "cover" tag."""
        manifest_extra = (
            '<item id="cover-image" href="images/cover.png" '
            'media-type="image/png" properties="cover-image" />'
        )
        meta = '<meta name="cover" content="cover-image" />'
        epub = _make_epub(
            tmp_path / "book.epub",
            {"text/content.xhtml": "<h1>Chapter</h1><p>text</p>"},
            manifest_extra=manifest_extra, meta=meta,
        )
        with zipfile.ZipFile(epub, "a") as z:
            z.writestr("OEBPS/images/cover.png", b"\x89PNG\r\n\x1a\nfake-cover-bytes")

        cover = EpubBook(epub).extract_cover(tmp_path / "out")

        assert cover is not None
        assert cover.is_file()
        assert cover.stat().st_size > 0

    def test_returns_none_without_any_image(self, tmp_path):
        epub = _make_epub(tmp_path / "book.epub", {
            "text/content.xhtml": "<h1>Chapter</h1><p>text</p>",
        })

        cover = EpubBook(epub).extract_cover(tmp_path / "out")

        assert cover is None
