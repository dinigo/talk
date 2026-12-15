"""Chapter-boundary generation policy and durable book conversion options."""

import importlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.core.sources import convert
from src.core.sources.source import Chapter


@pytest.fixture
def book():
    return SimpleNamespace(
        title="The Book", author="Writer", path=Path("book.epub"),
        content_chapters=[
            Chapter(1, "one", "one.xhtml", "First", "First chapter prose."),
            Chapter(2, "two", "two.xhtml", "Second", "Second chapter prose."),
        ],
        extract_cover=lambda output: None,
        metadata_for=lambda chapter, cover: SimpleNamespace(title=chapter.title),
    )


def test_default_book_keeps_reference_voice_and_has_no_intro(book, tmp_path, monkeypatch):
    synthesize = MagicMock(side_effect=lambda **kw: kw["output_file"])
    choose = MagicMock()
    intro = MagicMock()
    monkeypatch.setattr(convert, "open_book", lambda path: book)
    monkeypatch.setattr(convert, "audiobook", synthesize)
    monkeypatch.setattr(convert, "select_voice", choose)
    monkeypatch.setattr(convert, "resolve_intro", intro)

    convert.epub_to_audiobook("book.epub", "model", tmp_path,
                             ref_audio=Path("selected.wav"), ref_text="selected")

    assert synthesize.call_count == 2
    choose.assert_not_called()
    intro.assert_not_called()
    for call in synthesize.call_args_list:
        assert call.kwargs["ref_audio"] == Path("selected.wav")
        assert call.kwargs["ref_text"] == "selected"
        assert "intro_clip" not in call.kwargs


def test_random_voice_resolves_once_per_chapter_and_intro_shares_it(book, tmp_path, monkeypatch):
    synthesize = MagicMock(side_effect=lambda **kw: kw["output_file"])
    choose = MagicMock(side_effect=["voice-one", "voice-two"])
    resolve = MagicMock(side_effect=lambda name: (Path(name + ".wav"), name))
    monkeypatch.setattr(convert, "open_book", lambda path: book)
    monkeypatch.setattr(convert, "audiobook", synthesize)
    monkeypatch.setattr(convert, "select_voice", choose)
    monkeypatch.setattr(convert, "resolve_voice", resolve)
    monkeypatch.setattr(convert, "resolve_intro", lambda spec: Path("music.wav"))

    convert.epub_to_audiobook(
        "book.epub", "model", tmp_path, ref_audio=Path("ignored.wav"),
        ref_text="ignored", random_voice_per_chapter=True, book_intros=True,
    )

    assert choose.call_count == resolve.call_count == synthesize.call_count == 2
    for i, call in enumerate(synthesize.call_args_list):
        kwargs = call.kwargs
        name = ["voice-one", "voice-two"][i]
        assert choose.call_args_list[i].kwargs == {
            "text": book.content_chapters[i].text, "fallback": None,
        }
        assert kwargs["ref_audio"] == Path(name + ".wav")
        assert kwargs["ref_text"] == name
        assert kwargs["intro_clip"] == Path("music.wav")
        assert kwargs["intro_title"] == book.content_chapters[i].title
        assert "random_voice_per_chapter" not in kwargs
        assert "book_intros" not in kwargs


def test_default_without_reference_selects_one_automatic_voice_for_whole_book(book, tmp_path, monkeypatch):
    synthesize = MagicMock(side_effect=lambda **kw: kw["output_file"])
    choose = MagicMock(return_value="automatic")
    resolve = MagicMock(return_value=(Path("automatic.wav"), "transcript"))
    monkeypatch.setattr(convert, "open_book", lambda path: book)
    monkeypatch.setattr(convert, "audiobook", synthesize)
    monkeypatch.setattr(convert, "select_voice", choose)
    monkeypatch.setattr(convert, "resolve_voice", resolve)

    convert.epub_to_audiobook("book.epub", "model", tmp_path)

    choose.assert_called_once_with(
        text="First chapter prose.\nSecond chapter prose.", fallback=None)
    resolve.assert_called_once_with("automatic")
    assert synthesize.call_count == 2
    for call in synthesize.call_args_list:
        assert call.kwargs["ref_audio"] == Path("automatic.wav")
        assert call.kwargs["ref_text"] == "transcript"


def test_web_default_without_explicit_voice_resolves_once_for_whole_book(book, tmp_path, monkeypatch):
    from src.web import web
    from src.core.sources import source

    chapter_convert = MagicMock()
    resolve = MagicMock(return_value=(Path("automatic.wav"), "transcript"))
    monkeypatch.setattr(source, "open_book", lambda path: book)
    monkeypatch.setattr(convert, "convert_chapter", chapter_convert)
    monkeypatch.setattr(web, "_resolve_voice_for_text", resolve)
    monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", tmp_path)
    monkeypatch.setattr(web, "update_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "_zip_for_folder", lambda path: None)
    web._generate_audiobook("job", "book.epub", "model", "")
    resolve.assert_called_once_with("", "First chapter prose.\nSecond chapter prose.")
    assert chapter_convert.call_count == 2
    for call in chapter_convert.call_args_list:
        assert call.kwargs["ref_audio"] == Path("automatic.wav")
        assert call.kwargs["ref_text"] == "transcript"


def test_intro_can_be_enabled_without_randomizing_voice(book, tmp_path, monkeypatch):
    synthesize = MagicMock(side_effect=lambda **kw: kw["output_file"])
    monkeypatch.setattr(convert, "audiobook", synthesize)
    monkeypatch.setattr(convert, "resolve_intro", lambda spec: Path("music.wav"))
    convert.convert_chapter(book, book.content_chapters[0], "model", tmp_path, None,
                            ref_audio=Path("selected.wav"), ref_text="selected", book_intros=True)
    assert synthesize.call_args.kwargs["ref_audio"] == Path("selected.wav")
    assert synthesize.call_args.kwargs["intro_clip"] == Path("music.wav")
    assert synthesize.call_args.kwargs["intro_title"] == "First"


@pytest.fixture
def chapter_audio(monkeypatch):
    """Exercise the real intro/body policy without sending requests or running ffmpeg."""
    audio = importlib.import_module("src.core.audio.audio")
    intro = MagicMock(return_value=Path("intro.wav"))
    narration = MagicMock(return_value=iter([Path("body.wav")]))
    ffmpeg = MagicMock()
    ffmpeg.option.return_value = ffmpeg
    ffmpeg.input.return_value = ffmpeg
    ffmpeg.output.return_value = ffmpeg
    ffmpeg.execute.side_effect = lambda: Path(ffmpeg.output.call_args.args[0]).write_bytes(b"audio")
    monkeypatch.setattr(audio, "build_entradilla", intro)
    monkeypatch.setattr(audio, "generate_audio", narration)
    monkeypatch.setattr(audio, "FFmpeg", lambda: ffmpeg)
    monkeypatch.setattr(audio, "write_id3_tags", MagicMock())
    monkeypatch.setattr(convert, "audiobook", audio.audiobook)
    return intro, narration, ffmpeg


@pytest.mark.parametrize("intro_state", ["off", "on", "missing", "unconfigured", "failed"])
def test_chapter_heading_is_removed_only_after_successful_intro(
        book, tmp_path, monkeypatch, chapter_audio, intro_state):
    intro, narration, ffmpeg = chapter_audio
    chapter = book.content_chapters[0]
    chapter.text = "First\n\nThe story starts here."
    resolver = MagicMock(return_value=Path("music.wav"))
    if intro_state == "missing":
        resolver.side_effect = FileNotFoundError("missing music")
    elif intro_state == "unconfigured":
        resolver.return_value = None
    elif intro_state == "failed":
        intro.side_effect = RuntimeError("intro generation failed")
    monkeypatch.setattr(convert, "resolve_intro", resolver)

    output = convert.convert_chapter(
        book, chapter, "model", tmp_path, None,
        ref_audio=Path("selected.wav"), ref_text="selected",
        book_intros=intro_state != "off",
    )

    assert output.name == "01 — First.mp3"
    assert narration.call_args.kwargs["text"] == (
        "The story starts here." if intro_state == "on" else chapter.text)
    assert narration.call_args.kwargs["ref_audio_path"] == Path("selected.wav")
    assert "intro_text_prefix" not in narration.call_args.kwargs
    if intro_state in {"on", "failed"}:
        assert intro.call_args.kwargs["title"] == "First"
        assert intro.call_args.kwargs["ref_audio"] == Path("selected.wav")
        assert "intro_text_prefix" not in intro.call_args.kwargs
    else:
        intro.assert_not_called()
    if intro_state == "off":
        resolver.assert_not_called()
    assert ffmpeg.input.call_args_list[-1].args == ("body.wav",)


@pytest.mark.parametrize("title, prefix", [
    ("First", "\n  FIRST \t\n\n"),
    ("Capítulo uno: Una nueva vida", "C\nAPÍTULO UNO\n\n"),
    ("Capítulo uno: Una nueva vida", "C\nAPÍTULO UNO\nUna nueva vida\n\n"),
])
@pytest.mark.parametrize("intro_state", ["on", "off", "failed", "missing"])
def test_exact_source_heading_can_differ_from_spoken_toc_title(
        book, tmp_path, monkeypatch, chapter_audio, title, prefix, intro_state):
    intro, narration, _ = chapter_audio
    prose = "The story starts here."
    chapter = Chapter(1, "one", "one.xhtml", title, prefix + prose, narration_prefix=prefix)
    resolver = MagicMock(return_value=Path("music.wav"))
    if intro_state == "missing":
        resolver.side_effect = FileNotFoundError("missing music")
    monkeypatch.setattr(convert, "resolve_intro", resolver)
    if intro_state == "failed":
        intro.side_effect = RuntimeError("intro generation failed")

    convert.convert_chapter(
        book, chapter, "model", tmp_path, None, book_intros=intro_state != "off")

    assert narration.call_args.kwargs["text"] == (
        prose if intro_state == "on" else chapter.text)
    if intro_state in {"on", "failed"}:
        assert intro.call_args.kwargs["title"] == title
    else:
        intro.assert_not_called()


def test_intro_preserves_prose_when_source_has_no_leading_heading(
        book, tmp_path, monkeypatch, chapter_audio):
    intro, narration, _ = chapter_audio
    chapter = Chapter(
        1, "one", "one.xhtml", "First", "First came the rain, then the story.",
        narration_prefix="")
    monkeypatch.setattr(convert, "resolve_intro", lambda spec: Path("music.wav"))

    convert.convert_chapter(
        book, chapter, "model", tmp_path, None, book_intros=True)

    assert intro.call_args.kwargs["title"] == "First"
    assert narration.call_args.kwargs["text"] == chapter.text


@pytest.mark.parametrize("intro_state", ["on", "off", "failed"])
def test_epub_toc_title_and_formatted_heading_reach_intro_without_duplicate(
        tmp_path, monkeypatch, chapter_audio, intro_state):
    from src.core.sources.epub import EpubBook
    from tests.test_ebook_epub import _make_epub

    title = "Capítulo Uno. Una nueva vida"
    path = _make_epub(
        tmp_path / "book.epub",
        {"text/one.xhtml": (
            '<h1 title="Capítulo Uno. Una nueva vida">C<small>APÍTULO UNO</small></h1>'
            '<p class="subtitulo">Una nueva vida</p>'
            '<div class="epigrafe">Keep this quotation.</div>'
            "<p>Narration starts here.</p>"
        )},
        toc=f'<li><a href="text/one.xhtml">{title}</a></li>',
    )
    book = EpubBook(path)
    chapter = book.content_chapters[0]
    intro, narration, _ = chapter_audio
    monkeypatch.setattr(convert, "resolve_intro", lambda spec: Path("music.wav"))
    if intro_state == "failed":
        intro.side_effect = RuntimeError("intro generation failed")

    convert.convert_chapter(
        book, chapter, "model", tmp_path / "audio", None,
        book_intros=intro_state != "off")

    text = narration.call_args.kwargs["text"]
    assert "Keep this quotation." in text
    assert "Narration starts here." in text
    if intro_state == "on":
        assert "APÍTULO UNO" not in text
        assert "Una nueva vida" not in text
        assert intro.call_args.kwargs["title"] == title
    else:
        assert text == chapter.text
    assert book.metadata_for(chapter).title == title
    assert book.metadata_for(chapter).album == "Test Book"


@pytest.mark.parametrize("error", [None, FileNotFoundError("missing clip")])
def test_missing_intro_does_not_block_chapter(book, tmp_path, monkeypatch, error):
    synthesize = MagicMock(side_effect=lambda **kw: kw["output_file"])
    monkeypatch.setattr(convert, "audiobook", synthesize)
    monkeypatch.setattr(convert, "resolve_intro", MagicMock(return_value=None, side_effect=error))
    convert.convert_chapter(book, book.content_chapters[0], "model", tmp_path, None,
                            book_intros=True)
    assert synthesize.call_args.kwargs.get("intro_clip") is None


def test_random_voice_without_matching_candidate_does_not_generate_without_reference(book, tmp_path, monkeypatch):
    synthesize = MagicMock(side_effect=lambda **kw: kw["output_file"])
    monkeypatch.setattr(convert, "audiobook", synthesize)
    monkeypatch.setattr(convert, "select_voice", lambda **kwargs: None)
    with pytest.raises(ValueError, match="No compatible reference voice found for chapter 1"):
        convert.convert_chapter(book, book.content_chapters[0], "model", tmp_path, None,
                                ref_audio=Path("ignored.wav"), ref_text="ignored",
                                random_voice_per_chapter=True)
    synthesize.assert_not_called()


def test_existing_chapter_is_skipped_before_voice_or_intro_selection(book, tmp_path, monkeypatch):
    output = tmp_path / "01 — First.mp3"
    output.write_bytes(b"ID3")
    choose = MagicMock()
    intro = MagicMock()
    monkeypatch.setattr(convert, "select_voice", choose)
    monkeypatch.setattr(convert, "resolve_intro", intro)
    assert convert.convert_chapter(
        book, book.content_chapters[0], "model", tmp_path, None,
        random_voice_per_chapter=True, book_intros=True,
    ) == output
    choose.assert_not_called()
    intro.assert_not_called()


def test_old_job_schema_is_migrated_without_losing_jobs(tmp_path, monkeypatch):
    from src.web import job_store

    path = tmp_path / "old-jobs.db"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE convert_jobs (
            job_id TEXT PRIMARY KEY, status TEXT NOT NULL, progress_json JSON NOT NULL,
            element TEXT, model TEXT, voice TEXT, kind TEXT, title TEXT, file TEXT,
            filename TEXT, error TEXT, enqueued_at REAL, start_time REAL, updated_at REAL NOT NULL
        )""")
        for status in ("queued", "running", "done"):
            db.execute("""INSERT INTO convert_jobs
                (job_id, status, progress_json, element, model, voice, kind, title, file, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (status, status, '{"percent": 42}', "/uploads/book.epub", "model", "chosen",
                 "audiobook", "Saved title", "/library/chapter.mp3", 1))

    # The web worker may already exist: hold the shared lock while rebinding the DB.
    with job_store._lock:
        with monkeypatch.context() as patcher:
            patcher.setattr(job_store, "_engine", job_store._engine)
            job_store.init_db(path)
            job_store.init_db(path)  # Migration is idempotent.
            for status in ("queued", "running", "done"):
                job = job_store.get_job(status)
                assert job is not None
                assert job["status"] == status
                assert job["title"] == "Saved title"
                assert job["file"] == "/library/chapter.mp3"
                assert job["voice"] == "chosen"
                assert job["voices"] == []
                assert job["progress"] == {"percent": 42}
                assert job["random_voice_per_chapter"] is False
                assert job["book_intros"] is False
            job_store.create_job("new", "book.epub", "model", "chosen", "audiobook",
                                 random_voice_per_chapter=True, book_intros=True,
                                 voices=["second", "first"])
            job_store.init_db(path)
            job = job_store.get_job("new")
            assert job is not None
            assert job["random_voice_per_chapter"] is True
            assert job["book_intros"] is True
            assert job["voices"] == ["second", "first"]


def test_web_book_generation_passes_options_to_every_chapter(book, tmp_path, monkeypatch):
    from src.web import web
    from src.core.sources import source

    chapter_convert = MagicMock()
    resolve = MagicMock()
    monkeypatch.setattr(source, "open_book", lambda path: book)
    monkeypatch.setattr(convert, "convert_chapter", chapter_convert)
    monkeypatch.setattr(web, "_resolve_voice_for_text", resolve)
    monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", tmp_path)
    monkeypatch.setattr(web, "update_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "_zip_for_folder", lambda path: None)

    web._generate_audiobook("job", "book.epub", "model", "ignored",
                             random_voice_per_chapter=True, book_intros=True)
    resolve.assert_not_called()
    assert chapter_convert.call_count == 2
    for call in chapter_convert.call_args_list:
        assert call.kwargs["random_voice_per_chapter"] is True
        assert call.kwargs["book_intros"] is True


@pytest.mark.parametrize("options", [{}, {"random_voice_per_chapter": True, "book_intros": True}])
def test_worker_forwards_stored_options_with_legacy_defaults(options, tmp_path, monkeypatch):
    from src.web import web

    generate = MagicMock(return_value=(tmp_path, "book"))
    monkeypatch.setattr(web, "_generate_audiobook", generate)
    monkeypatch.setattr(web, "get_job", lambda job_id: {})
    monkeypatch.setattr(web, "update_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "_delete_upload_dir", lambda job_id: None)
    web._run_job({"job_id": "job", "kind": "audiobook", "element": "book.epub",
                  "model": "model", "voice": "chosen", **options})
    assert generate.call_args.kwargs == {
        "random_voice_per_chapter": options.get("random_voice_per_chapter", False),
        "book_intros": options.get("book_intros", False),
        "voices": [],
        "intros": [],
    }


@pytest.mark.parametrize("voices, random_per_chapter, expected", [
    (["voice-z", "voice-a"], False, ["voice-z", "voice-a", "voice-z"]),
    (["voice-z", "voice-a"], True, ["voice-z", "voice-a", "voice-z"]),
    (["voice-z"], False, ["voice-z", "voice-z", "voice-z"]),
])
def test_web_book_cycles_selected_voices_in_order(
        book, tmp_path, monkeypatch, voices, random_per_chapter, expected):
    from src.web import web
    from src.core.sources import source

    book.content_chapters.append(Chapter(3, "three", "three.xhtml", "Third", "Third chapter prose."))
    chapter_convert = MagicMock()
    resolve = MagicMock(side_effect=lambda name, text: (Path(name + ".wav"), name))
    monkeypatch.setattr(source, "open_book", lambda path: book)
    monkeypatch.setattr(convert, "convert_chapter", chapter_convert)
    monkeypatch.setattr(web, "_resolve_voice_for_text", resolve)
    monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", tmp_path)
    monkeypatch.setattr(web, "update_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "_zip_for_folder", lambda path: None)
    web._generate_audiobook("job", "book.epub", "model", "legacy", voices=voices, book_intros=True,
                            random_voice_per_chapter=random_per_chapter)

    assert [call.kwargs["ref_text"] for call in chapter_convert.call_args_list] == expected
    assert [call.kwargs["ref_audio"] for call in chapter_convert.call_args_list] == [
        Path(name + ".wav") for name in expected]
    assert all(call.kwargs["book_intros"] for call in chapter_convert.call_args_list)
    assert all(not call.kwargs["random_voice_per_chapter"] for call in chapter_convert.call_args_list)


@pytest.mark.parametrize("kind", ["audiobook", "article"])
def test_worker_forwards_selected_voices_and_uses_first_for_text(tmp_path, monkeypatch, kind):
    from src.web import web

    generate = MagicMock(return_value=(tmp_path, "output"))
    monkeypatch.setattr(web, "_generate_audiobook" if kind == "audiobook" else "_generate_article", generate)
    monkeypatch.setattr(web, "get_job", lambda job_id: {})
    monkeypatch.setattr(web, "update_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "_delete_upload_dir", lambda job_id: None)
    web._run_job({"job_id": "job", "kind": kind, "element": "input", "model": "model",
                  "voice": "legacy", "voices": ["second", "first"]})
    if kind == "audiobook":
        assert generate.call_args.kwargs["voices"] == ["second", "first"]
    else:
        assert generate.call_args.args[-1] == "second"
