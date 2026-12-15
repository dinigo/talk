"""Cooperative cancellation, using isolated SQLite state and fake synthesis."""
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest

from src.core.errors import ConversionCancelled


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    from src.web import web
    from src.web import job_store

    monkeypatch.setattr(web, "claim_next_queued", lambda: None)
    monkeypatch.setattr(job_store, "_engine", job_store._engine)
    job_store.init_db(tmp_path / "jobs.db")
    monkeypatch.setattr(web, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(web, "DOWNLOADS_DIR", tmp_path / "downloads")
    monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", tmp_path / "books")
    monkeypatch.setattr(web, "PODCAST_OUTPUT_PATH", tmp_path / "podcasts")
    return web, job_store


def create(store, job_id="job", status="running", kind="article"):
    store.create_job(job_id, element="text", model="fake", voice="", kind=kind)
    if status != "queued":
        store.update_job(job_id, status=status)
    return store.get_job(job_id)


@pytest.mark.parametrize("initial, expected", [
    ("running", "cancelling"), ("queued", "cancelled"),
    ("cancelling", "cancelling"), ("cancelled", "cancelled"),
    ("done", "done"), ("error", "error"),
])
async def test_cancel_endpoint_is_idempotent_and_terminal_race_safe(jobs, initial, expected):
    web, store = jobs
    create(store, status=initial)
    transport = httpx.ASGITransport(app=web.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for _ in range(2):
            response = await client.post("/convert/jobs/job/cancel")
            assert response.status_code == 200
            assert response.json() == {"job_id": "job", "status": expected}
        assert (await client.post("/convert/jobs/missing/cancel")).status_code == 404
        listed = (await client.get("/convert/jobs")).json()
    assert listed[0]["status"] == expected
    if initial == "queued":
        assert store.claim_next_queued() is None


@pytest.mark.parametrize("status", ["running", "cancelling"])
async def test_active_delete_keeps_row_and_source(jobs, status):
    web, store = jobs
    create(store, status=status)
    upload = web.UPLOADS_DIR / "job" / "source.epub"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"source")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=web.app), base_url="http://test",
    ) as client:
        assert (await client.delete("/convert/jobs/job")).status_code == 409
        assert store.get_job("job") is not None
        assert upload.exists()
        store.update_job("job", status="cancelled")
        assert (await client.delete("/convert/jobs/job")).status_code == 200
    assert store.get_job("job") is None
    assert not upload.exists()


def test_cancellation_serializes_with_worker_completion_and_error(jobs):
    _, store = jobs
    for status in ("done", "error"):
        create(store, job_id=status)
        store.request_cancellation(status)
        store.update_job(status, status=status, file="new.mp3", filename="new.mp3",
                         progress={"percent": 100}, error="generic failure")
        job = store.get_job(status)
        assert job["status"] == "cancelled"
        assert job["file"] is None
        assert job["error"] is None
        assert job["progress"]["percent"] == 0


def test_restart_finishes_pending_cancellation_without_requeue(jobs, tmp_path):
    _, store = jobs
    create(store, "pending", "cancelling")
    create(store, "stopped", "cancelled")
    create(store, "interrupted", "running")
    # Reopen the same database, not just the same in-memory objects.
    store.init_db(tmp_path / "jobs.db")
    requeued, _, _ = store.reconcile_on_startup(lambda _: False)
    assert requeued == ["interrupted"]
    assert store.get_job("pending")["status"] == "cancelled"
    assert store.get_job("stopped")["status"] == "cancelled"
    assert store.claim_next_queued()["job_id"] == "interrupted"
    assert store.claim_next_queued() is None


def test_stale_cleanup_does_not_orphan_worker_or_delete_source(jobs):
    web, store = jobs
    create(store)
    upload = web.UPLOADS_DIR / "job" / "source.epub"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"source")
    assert web._delete_expired_running_jobs(-1) == 1
    assert store.get_job("job")["status"] == "cancelling"
    assert upload.exists()


def test_running_request_finishes_cache_then_cancels_and_queue_continues(jobs, tmp_path, monkeypatch):
    from src.core import config
    from src.core.audio import audio
    from src.core.audio.metadata import AudioMetadata

    web, store = jobs
    job = create(store)
    create(store, "next", "queued")
    upload = web.UPLOADS_DIR / "job" / "source.epub"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"source")
    started, release = threading.Event(), threading.Event()
    requests = []

    def synthesize(url, model, text, reference, transcript, options):
        assert "should_cancel" not in options
        requests.append(text)
        started.set()
        assert release.wait(5)
        return np.zeros(32), 24_000

    monkeypatch.setattr(web, "text_factory", lambda _: (
        "body", AudioMetadata(title="Test", artist="Author")))
    monkeypatch.setattr(web, "_resolve_voice_for_text", lambda *_: (None, None))
    monkeypatch.setattr(config, "TTS_API_BASE_URL", "http://omlx.test")
    monkeypatch.setattr(audio.omlx, "synthesize", synthesize)
    monkeypatch.setattr(audio, "chunk_text", lambda *_: iter(["one", "two", "three"]))
    monkeypatch.setattr(audio, "cache_path", lambda _, text, *__: tmp_path / f"{text}.flac")
    mux = MagicMock()
    monkeypatch.setattr(audio, "FFmpeg", mux)
    worker = threading.Thread(target=web._run_job, args=(job,))
    worker.start()
    try:
        assert started.wait(5)
        assert store.request_cancellation("job")["status"] == "cancelling"
        assert worker.is_alive()
        assert upload.exists()
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert store.get_job("job")["status"] == "cancelled"
    assert requests == ["one"]
    assert (tmp_path / "one.flac").exists()
    assert not (tmp_path / "two.flac").exists()
    assert not (tmp_path / "three.flac").exists()
    assert upload.exists()
    mux.assert_not_called()
    monkeypatch.setattr(web, "_generate_article", lambda *_args, **_kwargs: (
        tmp_path / "finished.mp3", "finished.mp3"))
    web._run_job(store.claim_next_queued())
    assert store.get_job("next")["status"] == "done"


def test_book_stops_before_next_chapter_and_retains_completed_files(jobs, tmp_path, monkeypatch):
    from src.core.sources import convert, source

    web, store = jobs
    job = create(store, kind="audiobook")
    chapters = [SimpleNamespace(text="first"), SimpleNamespace(text="second")]
    book = SimpleNamespace(title="Book", author="Author", content_chapters=chapters,
                           extract_cover=lambda _: None)
    monkeypatch.setattr(source, "open_book", lambda _: book)
    monkeypatch.setattr(web, "_resolve_voice_for_text", lambda *_: (None, None))
    seen = []

    def chapter(_book, current, _model, output, _cover, **kwargs):
        seen.append(current)
        (output / "01.mp3").write_bytes(b"finished chapter")
        store.request_cancellation("job")
        assert kwargs["should_cancel"]()

    monkeypatch.setattr(convert, "convert_chapter", chapter)
    web._run_job(job)
    assert seen == chapters[:1]
    assert store.get_job("job")["status"] == "cancelled"
    assert next(web.AUDIOBOOK_OUTPUT_PATH.glob("*/01.mp3")).read_bytes() == b"finished chapter"
    assert not list(web.DOWNLOADS_DIR.glob("*.zip"))


@pytest.mark.parametrize("missing", [None, {}])
def test_missing_fake_job_is_not_a_cancellation(jobs, monkeypatch, missing):
    web, _ = jobs
    monkeypatch.setattr(web, "get_job", lambda _: missing)
    assert not web._job_should_cancel("fake-id")
    web._check_job_cancelled("fake-id")


def test_single_chunk_cancellation_is_explicit_and_keeps_legacy_stream_stop(tmp_path, monkeypatch):
    from src.core.audio import audio

    requested = threading.Event()
    monkeypatch.setattr(audio, "chunk_text", lambda *_, **__: iter(["one", "two"]))
    chunk = tmp_path / "one.flac"

    def generate(*_, **kwargs):
        assert kwargs["should_cancel"] == requested.is_set
        chunk.write_bytes(b"valid chunk")
        requested.set()
        return chunk

    monkeypatch.setattr(audio, "cached_generate", generate)
    with pytest.raises(ConversionCancelled):
        list(audio.generate_audio("text", "fake", should_cancel=requested.is_set))
    assert chunk.exists()
    assert list(audio.generate_audio("text", "fake", stop_event=requested)) == []
    with pytest.raises(ConversionCancelled):
        audio.audiobook("text", "fake", stop_event=requested)


def test_cancel_before_mux_and_during_mux_preserves_existing_chapter(tmp_path, monkeypatch):
    from src.core.audio import audio

    requested = threading.Event()
    output = tmp_path / "chapter.mp3"
    output.write_bytes(b"existing complete chapter")
    monkeypatch.setattr(audio, "chunk_text", lambda *_: iter(["one"]))
    mux = MagicMock()
    mux.option.return_value = mux
    mux.input.return_value = mux
    mux.output.return_value = mux
    monkeypatch.setattr(audio, "FFmpeg", lambda: mux)
    monkeypatch.setattr(audio, "write_id3_tags", lambda *_: None)

    def chunks(**kwargs):
        requested.set()
        return [tmp_path / "one.flac"]

    monkeypatch.setattr(audio, "generate_audio", chunks)
    with pytest.raises(ConversionCancelled):
        audio.audiobook("text", "fake", output_file=output,
                        should_cancel=requested.is_set)
    mux.execute.assert_not_called()
    requested.clear()
    monkeypatch.setattr(audio, "generate_audio", lambda **_: [tmp_path / "one.flac"])

    def execute():
        staging = mux.output.call_args.args[0]
        staging.write_bytes(b"partial export")
        requested.set()

    mux.execute.side_effect = execute
    with pytest.raises(ConversionCancelled):
        audio.audiobook("text", "fake", output_file=output,
                        should_cancel=requested.is_set)
    assert output.read_bytes() == b"existing complete chapter"
    assert list(tmp_path.iterdir()) == [output]


def test_pending_cancellation_skips_synthesis(monkeypatch):
    from src.core.audio import audio

    synthesize = MagicMock()
    monkeypatch.setattr(audio.omlx, "synthesize", synthesize)
    with pytest.raises(ConversionCancelled):
        list(audio.generate_audio("one", "fake", should_cancel=lambda: True))
    synthesize.assert_not_called()


def test_generation_rechecks_cancellation_after_waiting_for_cache_lock(monkeypatch):
    from src.core.audio import audio

    requested, started = threading.Event(), threading.Event()
    lock = threading.RLock()
    monkeypatch.setattr(audio, "_generation_lock", lock)
    synthesize = MagicMock()
    monkeypatch.setattr(audio.omlx, "synthesize", synthesize)
    failures = []

    def run():
        started.set()
        try:
            audio.cached_generate("text", "fake", should_cancel=requested.is_set)
        except ConversionCancelled as exc:
            failures.append(exc)

    with lock:
        worker = threading.Thread(target=run)
        worker.start()
        assert started.wait(5)
        requested.set()
    worker.join(5)
    assert not worker.is_alive()
    assert len(failures) == 1
    synthesize.assert_not_called()


def test_cancelled_intro_stops_after_spoken_title_before_mixing(tmp_path, monkeypatch):
    from src.core.audio import audio

    requested = threading.Event()
    title_chunk = tmp_path / "title.flac"

    def generate(*_, **__):
        title_chunk.write_bytes(b"complete title cache")
        requested.set()
        return title_chunk

    monkeypatch.setattr(audio, "cached_generate", generate)
    mux = MagicMock()
    monkeypatch.setattr(audio, "FFmpeg", mux)
    with pytest.raises(ConversionCancelled):
        audio.build_entradilla("Title", tmp_path / "intro.wav", "fake", 24_000,
                               should_cancel=requested.is_set)
    assert title_chunk.exists()
    mux.assert_not_called()


def test_cancellation_is_not_swallowed_by_intro_or_progress_callback(tmp_path, monkeypatch):
    from src.core.audio import audio

    monkeypatch.setattr(audio, "build_entradilla",
                        MagicMock(side_effect=ConversionCancelled()))
    with pytest.raises(ConversionCancelled):
        audio.audiobook("text", "fake", intro_clip=tmp_path / "intro.wav", intro_title="Title")
    with pytest.raises(ConversionCancelled):
        audio._report_progress(MagicMock(side_effect=ConversionCancelled()), 1, 50, 1)
