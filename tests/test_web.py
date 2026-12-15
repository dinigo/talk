"""Unit tests for web.py FastAPI endpoints.

All audio generation is mocked.
"""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from tests.conftest import ENGLISH

PROJECT_ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def _use_test_voices(voices):
    """Keep the web unit tests independent of the operator's voice catalogue."""


@pytest.fixture
def fake_metadata():
    from src.core.audio.metadata import AudioMetadata
    return AudioMetadata(title="Test", artist="tester", date="2026-01-01")


@pytest.fixture
def async_client():
    """httpx AsyncClient targeting the FastAPI app."""
    from src.web.web import app
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.asyncio
async def test_config_returns_only_dashboard_choices(async_client, monkeypatch, tmp_path):
    from src.web import web

    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "voices:\n"
        "  example: {display: Example, path: voices/example.wav, transcript: Private}\n"
        "clips: {intro: music/intro.mp3}\n"
        "rss: {example: {url: 'https://example.org/feed'}}\n"
    )
    monkeypatch.setattr(web, "_CONFIG_FILE", config_file)

    async with async_client as client:
        response = await client.get("/config")
    assert response.status_code == 200
    assert response.json() == {"voices": {"example": {"display": "Example"}}, "clips": {"intro": None}}


class TestResolveVoice:
    """Unit tests for web voice resolution."""

    def test_named_voice_ignores_target(self, voices):
        from src.web.web import _resolve_voice
        ref_audio, ref_text = _resolve_voice("en_one", "any target")
        assert ref_text == "hello"

    def test_empty_voice_picks_for_the_extracted_text_language(self, voices):
        from src.web.web import _resolve_voice_for_text
        ref_audio, ref_text = _resolve_voice_for_text("", ENGLISH)
        assert ref_audio is not None
        assert ref_audio.name == "en.wav"
        assert ref_text == "hello"

    def test_empty_voice_and_target_returns_none(self, voices):
        from src.web.web import _resolve_voice
        assert _resolve_voice("", "") == (None, None)


class TestLibraryCover:

    @pytest.fixture(autouse=True)
    def _library(self, tmp_path, monkeypatch):
        from src.web import web
        self.root = tmp_path / "audiobooks"
        self.book = self.root / "Book"
        self.book.mkdir(parents=True)
        monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", self.root)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("suffix, mime", [("jpg", "image/jpeg"), ("png", "image/png"),
                                              ("webp", "image/webp")])
    async def test_cover_is_inline_image(self, async_client, suffix, mime):
        (self.book / f"cover.{suffix}").write_bytes(b"image-data")
        async with async_client as client:
            response = await client.get("/library/cover", params={
                "path": f"audiobooks/Book/cover.{suffix}",
            })
        assert response.status_code == 200
        assert response.headers["content-type"] == mime
        assert response.headers["content-disposition"].startswith("inline;")
        assert response.content == b"image-data"

    @pytest.mark.asyncio
    async def test_title_prefixed_cover_is_listed_and_served(self, async_client):
        (self.book / "Book — cover.jpg").write_bytes(b"image-data")
        (self.book / "02.mp3").write_bytes(b"b")
        (self.book / "01.mp3").write_bytes(b"a")
        async with async_client as client:
            library = (await client.get("/library")).json()
            items = library["sections"][1]["groups"][0]["items"]
            assert [i["position"] for i in items] == [1, 2]
            assert items[0]["cover_path"] == "audiobooks/Book/Book — cover.jpg"
            response = await client.get("/library/cover", params={"path": items[0]["cover_path"]})
        assert response.status_code == 200
        assert response.content == b"image-data"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", ["cover.jpg", "chapter.mp3", "cover.mp3", "notes.txt",
                                       "portrait.jpg", "cover.svg", "cover.jpg.txt"])
    async def test_cover_rejects_missing_or_non_cover_files(self, async_client, name):
        if name != "cover.jpg":
            (self.book / name).write_bytes(b"not-a-cover")
        async with async_client as client:
            response = await client.get("/library/cover", params={"path": f"audiobooks/Book/{name}"})
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_cover_refuses_traversal_and_symlink_escape(self, async_client, tmp_path):
        outside = tmp_path / "cover.jpg"
        outside.write_bytes(b"private")
        (self.book / "cover.jpg").symlink_to(outside)
        async with async_client as client:
            for path in ("audiobooks/../cover.jpg", "audiobooks/Book/cover.jpg"):
                response = await client.get("/library/cover", params={"path": path})
                assert response.status_code == 400
                assert response.content != b"private"


# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------

class TestStaticFiles:

    @pytest.mark.asyncio
    async def test_root_returns_200(self, async_client):
        async with async_client as client:
            response = await client.get("/")
        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_root_returns_html(self, async_client):
        async with async_client as client:
            response = await client.get("/")
        assert "text/html" in response.headers["content-type"]

    @pytest.mark.asyncio
    async def test_root_wires_add_content_dialog_with_conversion_form(self, async_client):
        async with async_client as client:
            response = await client.get("/")
            dialog = await client.get("/shell/add-content-dialog.js")
        assert b"<add-content-dialog" in response.content
        assert b'<form id="streamForm"' in dialog.content

    @pytest.mark.asyncio
    async def test_dashboard_assets_are_not_cached(self, async_client):
        async with async_client as client:
            root = await client.get("/")
            script = await client.get("/app.js")
        assert root.headers["cache-control"] == "no-store, no-cache, must-revalidate"
        assert script.headers["cache-control"] == "no-store, no-cache, must-revalidate"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", [
        "api/client.js",
        "shell/components.js",
        "shell/theme.js",
        "shell/navigation.mjs",
        "shell/add-content-dialog.js",
        "shell/conversion-input-utils.mjs",
        "shell/clipboard-input-utils.mjs",
        "player/player.js",
        "player/breadcrumb.js",
        "player/breadcrumb-utils.mjs",
        "player/media-session.mjs",
        "podcasts/discovery.js",
        "podcasts/discovery-utils.mjs",
        "audiobooks/discovery.js",
        "audiobooks/discovery-utils.mjs",
        "audiobooks/card.js",
        "audiobooks/chapters.js",
    ])
    async def test_nested_browser_modules_are_served_as_javascript(self, async_client, path):
        async with async_client as client:
            response = await client.get(f"/{path}")
        assert response.status_code == 200
        assert response.headers["content-type"].split(";", 1)[0] in {
            "text/javascript", "application/javascript",
        }
        assert response.content == (PROJECT_ROOT / "web" / path).read_bytes()
        assert response.headers["cache-control"] == "no-store, no-cache, must-revalidate"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", [
        "api.test.mjs",
        "tab-playback.test.mjs",
        "frontend/unit/api/client.test.mjs",
        "frontend/browser/tab-playback.test.mjs",
        "tests/frontend/unit/api/client.test.mjs",
        "tests/frontend/browser/tab-playback.test.mjs",
    ])
    async def test_frontend_tests_are_not_public_assets(self, async_client, path):
        async with async_client as client:
            response = await client.get(f"/{path}")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# /download
# ---------------------------------------------------------------------------

class TestDownloadEndpoint:

    @pytest.fixture
    def fake_mp3(self, tmp_path) -> Path:
        """A temporary file that pretends to be an MP3."""
        mp3 = tmp_path / "output.mp3"
        mp3.write_bytes(b"ID3fake-mp3-content")
        return mp3

    @pytest.mark.asyncio
    async def test_download_returns_200(self, async_client, fake_metadata, fake_mp3):
        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", return_value=fake_mp3),
        ):
            async with async_client as client:
                response = await client.get(
                    "/download",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_download_returns_audio_mpeg(self, async_client, fake_metadata,
                                               fake_mp3):
        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", return_value=fake_mp3),
        ):
            async with async_client as client:
                response = await client.get(
                    "/download",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
            assert "audio/mpeg" in response.headers["content-type"]

    @pytest.mark.asyncio
    async def test_download_passes_voice_to_audiobook(self, async_client, fake_metadata,
                                                      fake_mp3):
        """A registered voice resolves to ref_audio/ref_text for audiobook."""
        captured = {}

        def _audiobook(**kwargs):
            captured.update(kwargs)
            return fake_mp3

        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", side_effect=_audiobook),
            patch("src.web.web.TTS_MODEL", "configured-model"),
        ):
            async with async_client as client:
                await client.get(
                    "/download",
                    params={"element": "Hello world", "model": "test-model",
                            "voice": "en_one"},
                )
        assert captured.get("ref_audio") is not None
        assert captured.get("ref_text") is not None
        assert captured["model_name"] == "configured-model"

    @pytest.mark.asyncio
    async def test_download_returns_500_on_error(self, async_client, fake_metadata):
        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", side_effect=RuntimeError("ffmpeg failed")),
        ):
            async with async_client as client:
                response = await client.get(
                    "/download",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
            assert response.status_code == 500

    @pytest.mark.asyncio
    async def test_download_saves_to_downloads_dir(self, async_client, fake_metadata,
                                                   fake_mp3):
        captured = {}

        def _audiobook(**kwargs):
            captured.update(kwargs)
            return fake_mp3

        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", side_effect=_audiobook),
        ):
            async with async_client as client:
                await client.get(
                    "/download",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
        assert "downloads" in str(captured.get("output_dir", ""))


# ---------------------------------------------------------------------------
# /convert/* — progress-reporting conversion flow
# ---------------------------------------------------------------------------

class TestConvertFlow:

    @pytest.fixture
    def fake_mp3(self, tmp_path) -> Path:
        mp3 = tmp_path / "output.mp3"
        mp3.write_bytes(b"ID3fake-mp3-content")
        return mp3

    async def _wait_until(self, predicate, timeout: float = 2.0, interval: float = 0.01):
        """Poll `predicate()` until truthy or timeout, yielding control to the event loop."""
        elapsed = 0.0
        while not predicate():
            await asyncio.sleep(interval)
            elapsed += interval
            if elapsed > timeout:
                raise AssertionError("Timed out waiting for condition")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("route,kwargs", [
        ("/convert/start", {"json": {"element": "Some text"}}),
        ("/convert/start", {"params": {"element": "Some text", "model": "ignored"}}),
        ("/convert/upload", {"files": {"file": ("book.md", b"Some text")}}),
        ("/convert/upload", {"files": {"file": ("book.md", b"Some text")}, "data": {"model": "ignored"}}),
    ])
    async def test_conversion_uses_admin_model(self, async_client, tmp_path, route, kwargs):
        with (patch("src.web.web.TTS_MODEL", "configured-model"),
              patch("src.web.web.create_job") as create, patch("src.web.web.update_job"),
              patch("src.web.web._prefetch_job_title"), patch("src.web.web.UPLOADS_DIR", tmp_path)):
            async with async_client as client:
                response = await client.post(route, **kwargs)
        assert (response.status_code, create.call_args.kwargs.get("model") if create.called else None) == (
            200, "configured-model")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("element, enabled", [("book.epub", True), ("article prose", False)])
    async def test_start_book_options_are_persisted_only_for_books(self, async_client, tmp_path, element, enabled):
        if enabled:
            source = tmp_path / element
            source.write_bytes(b"epub")
            element = str(source)
        with patch("src.web.web.create_job") as create, patch("src.web.web._prefetch_job_title"):
            async with async_client as client:
                response = await client.post("/convert/start", params={
                    "element": element, "model": "test-model", "voice": "chosen",
                    "random_voice_per_chapter": "true", "book_intros": "true",
                })
        assert response.status_code == 200
        assert create.call_args.kwargs["random_voice_per_chapter"] is enabled
        assert create.call_args.kwargs["book_intros"] is enabled

    @pytest.mark.asyncio
    async def test_start_accepts_json_body_and_stores_pasted_text_as_markdown_book(self, async_client, tmp_path):
        text = "# Title\n\n" + "word " * 50000
        with patch("src.web.web.create_job") as create, patch("src.web.web._prefetch_job_title"), \
                patch("src.web.web.UPLOADS_DIR", tmp_path):
            async with async_client as client:
                response = await client.post("/convert/start", json={
                    "element": text, "model": "m", "kind": "audiobook", "intros": ["random"]})
        assert response.status_code == 200
        assert response.json()["kind"] == "audiobook"
        element = Path(create.call_args.kwargs["element"])
        assert element.name == "pasted.md" and element.read_text() == text
        assert create.call_args.kwargs["intros"] == ["random"]

    @pytest.mark.asyncio
    async def test_start_persists_voice_selection_order(self, async_client):
        with patch("src.web.web.create_job") as create, patch("src.web.web._prefetch_job_title"):
            async with async_client as client:
                response = await client.post("/convert/start", params=[
                    ("element", "Article"), ("model", "model"),
                    ("voices", "voice-z"), ("voices", "voice-a"),
                ])
        assert response.status_code == 200
        assert create.call_args.kwargs["voices"] == ["voice-z", "voice-a"]
        assert create.call_args.kwargs["voice"] == ""

    @pytest.mark.asyncio
    async def test_start_returns_job_id(self, async_client, fake_metadata, fake_mp3):
        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", return_value=fake_mp3),
        ):
            async with async_client as client:
                response = await client.post(
                    "/convert/start",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
            assert response.status_code == 200
            assert "job_id" in response.json()

    @pytest.mark.asyncio
    async def test_jobs_endpoint_reports_progress_and_completion(
            self, async_client, fake_metadata, fake_mp3):
        """progress_callback updates land in the job the dashboard polls."""

        def _audiobook(**kwargs):
            progress_callback = kwargs["progress_callback"]
            progress_callback({"chunk": 1, "percent": 50.0, "eta_seconds": 1.0, "eta": "00:00:01"})
            progress_callback({"chunk": 2, "percent": 100.0, "eta_seconds": 0.0, "eta": "00:00:00"})
            return fake_mp3

        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", side_effect=_audiobook),
        ):
            from src.web.web import _convert_jobs

            async with async_client as client:
                start_response = await client.post(
                    "/convert/start",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
                job_id = start_response.json()["job_id"]

                await self._wait_until(
                    lambda: _convert_jobs.get(job_id, {}).get("status") == "done")

                jobs = (await client.get("/convert/jobs")).json()

        job = next(j for j in jobs if j["job_id"] == job_id)
        assert job["status"] == "done"
        assert job["progress"]["percent"] == 100

    @pytest.mark.asyncio
    async def test_jobs_endpoint_surfaces_error_from_worker(self, async_client, fake_metadata):
        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", side_effect=RuntimeError("ffmpeg failed")),
        ):
            from src.web.web import _convert_jobs

            async with async_client as client:
                start_response = await client.post(
                    "/convert/start",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
                job_id = start_response.json()["job_id"]

                await self._wait_until(
                    lambda: _convert_jobs.get(job_id, {}).get("status") == "error")

                jobs = (await client.get("/convert/jobs")).json()

        job = next(j for j in jobs if j["job_id"] == job_id)
        assert job["status"] == "error"
        assert "ffmpeg failed" in job["error"]

    @pytest.mark.asyncio
    async def test_download_after_done_returns_file(self, async_client, fake_metadata, fake_mp3):
        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", return_value=fake_mp3),
        ):
            from src.web.web import _convert_jobs

            async with async_client as client:
                start_response = await client.post(
                    "/convert/start",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
                job_id = start_response.json()["job_id"]

                await self._wait_until(lambda: _convert_jobs.get(job_id, {}).get("status") == "done")

                response = await client.get("/convert/download", params={"job_id": job_id})

        assert response.status_code == 200
        assert "audio/mpeg" in response.headers["content-type"]
        assert response.content == b"ID3fake-mp3-content"

    @pytest.mark.asyncio
    async def test_download_before_done_returns_409(self, async_client, fake_metadata):
        """If the job hasn't finished yet, download should not succeed."""
        import threading
        import time as _time

        finish = threading.Event()

        def _audiobook(**kwargs):
            # Block (in the background worker thread) until the test lets us finish.
            deadline = _time.time() + 2.0
            while not finish.is_set() and _time.time() < deadline:
                _time.sleep(0.01)
            return Path(__file__)  # never actually reached in the assertion window

        with (
            patch("src.web.web.text_factory", return_value=("Hello world", fake_metadata)),
            patch("src.web.web.audiobook", side_effect=_audiobook),
        ):
            async with async_client as client:
                start_response = await client.post(
                    "/convert/start",
                    params={"element": "Hello world", "model": "test-model", "voice": "en_one"},
                )
                job_id = start_response.json()["job_id"]

                response = await client.get("/convert/download", params={"job_id": job_id})
                finish.set()

        assert response.status_code == 409

    @pytest.mark.asyncio
    async def test_download_unknown_job_returns_404(self, async_client):
        async with async_client as client:
            response = await client.get("/convert/download", params={"job_id": "does-not-exist"})
        assert response.status_code == 404




# ---------------------------------------------------------------------------
# /convert/upload — EPUB upload from the browser
# ---------------------------------------------------------------------------

class TestConvertUpload:

    @pytest.fixture(autouse=True)
    def _isolate(self, tmp_path, monkeypatch):
        """Store uploads in tmp_path and keep the worker away from real EPUB parsing."""
        from src.web import web
        monkeypatch.setattr(web, "UPLOADS_DIR", tmp_path / "uploads")
        web.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        zip_path = tmp_path / "book.zip"
        zip_path.write_bytes(b"PK\x03\x04fake-zip")
        with patch("src.web.web._generate_audiobook", return_value=(zip_path, zip_path.name)):
            yield

    @pytest.mark.asyncio
    async def test_upload_persists_voice_selection_order(self, async_client):
        with patch("src.web.web.create_job") as create:
            async with async_client as client:
                response = await client.post(
                    "/convert/upload",
                    files={"file": ("book.epub", b"epub", "application/epub+zip")},
                    data={"model": "model", "voices": ["voice-z", "voice-a"]},
                )
        assert response.status_code == 200
        assert create.call_args.kwargs["voices"] == ["voice-z", "voice-a"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("enabled", [False, True])
    async def test_upload_passes_book_options_to_persistent_job(self, async_client, enabled):
        with patch("src.web.web.create_job") as create:
            async with async_client as client:
                response = await client.post(
                    "/convert/upload",
                    files={"file": ("book.epub", b"epub", "application/epub+zip")},
                    data={"model": "test-model", "voice": "chosen", **({
                        "random_voice_per_chapter": "true", "book_intros": "true",
                    } if enabled else {})},
                )
        assert response.status_code == 200
        assert create.call_args.kwargs["random_voice_per_chapter"] is enabled
        assert create.call_args.kwargs["book_intros"] is enabled
        assert create.call_args.kwargs["voice"] == "chosen"

    @pytest.mark.asyncio
    async def test_upload_enqueues_audiobook_job(self, async_client):
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("My Book.epub", b"PK\x03\x04fake-epub", "application/epub+zip")},
                data={"model": "test-model", "voice": "en_one"},
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["kind"] == "audiobook"
            job_id = payload["job_id"]

            jobs = (await client.get("/convert/jobs")).json()

        job = next(j for j in jobs if j["job_id"] == job_id)
        assert job["kind"] == "audiobook"
        assert job["title"] == "My Book"

    @pytest.mark.asyncio
    async def test_upload_stores_file_under_uploads_dir(self, async_client):
        from src.web import web
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("book.epub", b"PK\x03\x04fake-epub", "application/epub+zip")},
                data={"model": "test-model", "voice": "en_one"},
            )
            job_id = response.json()["job_id"]

        stored = web.UPLOADS_DIR / job_id / "book.epub"
        assert stored.is_file()
        assert stored.read_bytes() == b"PK\x03\x04fake-epub"

    @pytest.mark.asyncio
    async def test_upload_strips_path_from_filename(self, async_client):
        from src.web import web
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("../../evil.epub", b"PK\x03\x04fake-epub",
                                "application/epub+zip")},
                data={"model": "test-model", "voice": "en_one"},
            )
            job_id = response.json()["job_id"]

        assert (web.UPLOADS_DIR / job_id / "evil.epub").is_file()

    @pytest.mark.asyncio
    async def test_upload_enqueues_pdf_audiobook_job(self, async_client):
        from src.web import web
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("My Book.pdf", b"%PDF-1.7 fake-pdf", "application/pdf")},
                data={"model": "test-model", "voice": "en_one"},
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["kind"] == "audiobook"
            job_id = payload["job_id"]

        assert (web.UPLOADS_DIR / job_id / "My Book.pdf").is_file()

    @pytest.mark.asyncio
    async def test_upload_rejects_non_epub(self, async_client):
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("notes.txt", b"plain text", "text/plain")},
                data={"model": "test-model", "voice": "en_one"},
            )
        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Only .epub, .pdf and Markdown uploads are supported")

    @pytest.mark.asyncio
    async def test_upload_rejects_empty_file(self, async_client):
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("book.epub", b"", "application/epub+zip")},
                data={"model": "test-model", "voice": "en_one"},
            )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_delete_job_removes_uploaded_file(self, async_client):
        from src.web import web
        async with async_client as client:
            response = await client.post(
                "/convert/upload",
                files={"file": ("book.epub", b"PK\x03\x04fake-epub", "application/epub+zip")},
                data={"model": "test-model", "voice": "en_one"},
            )
            job_id = response.json()["job_id"]
            deleted = await client.delete(f"/convert/jobs/{job_id}")

        assert deleted.status_code == 200
        assert not (web.UPLOADS_DIR / job_id).exists()


# ---------------------------------------------------------------------------
# /library — the generated audio on disk, as the Ready section shows it
# ---------------------------------------------------------------------------

class TestLibrary:

    @pytest.fixture(autouse=True)
    def library(self, tmp_path, monkeypatch):
        """A miniature output/ tree: one show with two episodes, one book."""
        from src.web import web

        podcasts = tmp_path / "podcasts"
        books = tmp_path / "audiobooks"
        show = podcasts / "elDiario.es"
        book = books / "My Book — An Author"
        show.mkdir(parents=True)
        book.mkdir(parents=True)

        (show / "2026-08-10 — Someone — An article.mp3").write_bytes(b"ID3episode-one")
        (show / "2026-08-11 — Someone — Another article.mp3").write_bytes(b"ID3episode-two")
        (show / "metadata.json").write_text("{}")
        (show / "cover.png").write_bytes(b"PNGcover")
        (show / ".DS_Store").write_bytes(b"junk")
        (book / "01 — First.mp3").write_bytes(b"ID3chapter-one")
        (book / "book.epub").write_bytes(b"PK\x03\x04")

        downloads = tmp_path / "downloads"
        downloads.mkdir()

        monkeypatch.setattr(web, "PODCAST_OUTPUT_PATH", podcasts)
        monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", books)
        monkeypatch.setattr(web, "DOWNLOADS_DIR", downloads)
        return {"podcasts": podcasts, "books": books, "show": show, "book": book,
                "downloads": downloads}

    @staticmethod
    def _section(payload, name):
        return next(s for s in payload["sections"] if s["name"] == name)

    @pytest.mark.asyncio
    async def test_library_groups_files_by_folder(self, async_client):
        async with async_client as client:
            payload = (await client.get("/library")).json()

        podcasts = self._section(payload, "podcasts")
        assert [g["name"] for g in podcasts["groups"]] == ["elDiario.es"]
        assert len(podcasts["groups"][0]["items"]) == 2
        books = self._section(payload, "audiobooks")
        assert [g["name"] for g in books["groups"]] == ["My Book — An Author"]
        book_item = books["groups"][0]["items"][0]
        assert book_item["title"] == "01 — First"
        assert book_item["metadata"]["warnings"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("loose", [False, True])
    async def test_audiobook_titles_come_from_filename_ordered_metadata(
            self, async_client, library, monkeypatch, loose):
        from src.core.audio import audio_inspection

        folder = library["books"] if loose else library["book"]
        # Create in reverse order, with conflicting titles and track numbers.
        (folder / "03 — Last.mp3").write_bytes(b"chapter-three")
        (folder / "02 — Middle.mp3").write_bytes(b"chapter-two")
        (folder / "01 — First.mp3").write_bytes(b"chapter-one")

        def read_metadata(path):
            titles = {"01": "Zebra chapter", "02": "Apple chapter", "03": "Middle chapter"}
            prefix = path.name[:2]
            if path.parent != folder:
                return None
            return MagicMock(
                tags={"TIT2": titles[prefix],
                      "TALB": "Metadata book title" if prefix == "01" else "Wrong book title",
                      "TRCK": {"01": "3", "02": "2", "03": "1"}[prefix]},
                info=SimpleNamespace(length=60.0),
            )

        monkeypatch.setattr(audio_inspection, "MutagenFile", read_metadata)
        async with async_client as client:
            payload = (await client.get("/library")).json()

        group = self._section(payload, "audiobooks")["groups"][-1]
        assert group["title"] == "Metadata book title"
        assert group["name"] == ("Audiobooks" if loose else folder.name)
        assert [item["filename"] for item in group["items"]] == [
            "01 — First.mp3", "02 — Middle.mp3", "03 — Last.mp3",
        ]
        assert [item["title"] for item in group["items"]] == [
            "Zebra chapter", "Apple chapter", "Middle chapter",
        ]
        assert [item["name"] for item in group["items"]] == [
            "Zebra chapter", "Apple chapter", "Middle chapter",
        ]
        podcast = self._section(payload, "podcasts")["groups"][0]
        assert podcast["name"] == podcast["title"] == "elDiario.es"

    @pytest.mark.asyncio
    async def test_audiobook_missing_first_album_falls_back_to_folder(
            self, async_client, library, monkeypatch):
        from src.core.audio import audio_inspection

        (library["book"] / "02 — Second.mp3").write_bytes(b"chapter-two")

        def read_metadata(path):
            if path.name.startswith("02"):
                return MagicMock(tags={"TALB": "Later album"}, info=SimpleNamespace(length=60.0))
            return None

        monkeypatch.setattr(audio_inspection, "MutagenFile", read_metadata)
        async with async_client as client:
            payload = (await client.get("/library")).json()

        group = self._section(payload, "audiobooks")["groups"][0]
        assert group["title"] == library["book"].name
        assert [item["title"] for item in group["items"]] == ["01 — First", "02 — Second"]

    @pytest.mark.asyncio
    async def test_library_group_created_at_uses_folder_birthtime(self, async_client, library):
        """A book/show's ``created_at`` reflects the folder itself, not a member file,
        preferring the folder's creation (birth) time when the OS reports one."""
        import os
        from datetime import datetime

        book = library["book"]
        stat = book.stat()
        expected = datetime.fromtimestamp(
            getattr(stat, "st_birthtime", stat.st_mtime),
        ).astimezone().isoformat()

        async with async_client as client:
            payload = (await client.get("/library")).json()

        books = self._section(payload, "audiobooks")
        assert books["groups"][0]["created_at"] == expected

    @pytest.mark.asyncio
    async def test_library_group_created_at_falls_back_to_mtime_without_birthtime(
            self, async_client, library, monkeypatch):
        """When the filesystem/OS doesn't expose a folder birth time (e.g. Linux),
        freshness falls back to the folder's modification time instead of erroring."""
        from datetime import datetime
        import os

        real_stat = os.stat

        class _NoBirthtimeStat:
            """Wraps a real stat_result but hides st_birthtime, like ext4/Linux."""

            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                if name == "st_birthtime":
                    raise AttributeError(name)
                return getattr(self._inner, name)

        def fake_stat(path, *args, **kwargs):
            return _NoBirthtimeStat(real_stat(path, *args, **kwargs))

        book = library["book"]
        expected = datetime.fromtimestamp(real_stat(book).st_mtime).astimezone().isoformat()
        monkeypatch.setattr(os, "stat", fake_stat)

        async with async_client as client:
            payload = (await client.get("/library")).json()

        books = self._section(payload, "audiobooks")
        assert books["groups"][0]["created_at"] == expected

    @pytest.mark.asyncio
    async def test_library_lists_audio_only(self, async_client):
        async with async_client as client:
            payload = (await client.get("/library")).json()

        group = self._section(payload, "podcasts")["groups"][0]
        filenames = [i["filename"] for i in group["items"]]
        assert all(f.endswith(".mp3") for f in filenames)
        assert "metadata.json" not in filenames
        assert ".DS_Store" not in filenames
        assert group["cover"] == "cover.png"

    @pytest.mark.asyncio
    async def test_library_item_paths_are_root_relative(self, async_client):
        async with async_client as client:
            payload = (await client.get("/library")).json()

        group = self._section(payload, "podcasts")["groups"][0]
        assert group["path"] == "podcasts/elDiario.es"
        assert all(i["path"].startswith("podcasts/elDiario.es/") for i in group["items"])

    @pytest.mark.asyncio
    async def test_podcast_items_expose_inspected_audio_metadata(self, async_client, monkeypatch):
        from src.web import web

        inspected = {
            "normalized": {
                "title": "The inspected title",
                "artist": "The host",
                "album": "The inspected show",
                "source": "The inspected show",
                "date": "2026-08-10",
                "genre": "News",
                "track": "3",
            },
            "tags": {"comment": "Episode notes", "url": "https://example.com/episode"},
            "technical": {
                "codec": "MPEG audio",
                "bitrate": 128000,
                "sample_rate": 44100,
                "channels": 2,
            },
            "duration_seconds": 3661.9,
            "fingerprint_sha256": "a" * 64,
            "created_at": "2026-08-10T10:00:00+00:00",
            "artwork": {"present": True, "type": "image/jpeg"},
            "warnings": [],
        }
        monkeypatch.setattr(web, "inspect_audio", lambda path: inspected)

        async with async_client as client:
            payload = (await client.get("/library")).json()

        item = self._section(payload, "podcasts")["groups"][0]["items"][0]
        assert item["name"] == "The inspected title"
        assert item["title"] == "The inspected title"
        assert item["source"] == "The inspected show"
        assert item["duration_seconds"] == 3661.9
        assert item["fingerprint_sha256"] == "a" * 64
        assert item["created_at"] == "2026-08-10T10:00:00+00:00"
        assert item["metadata"] == inspected
        assert item["status"] == "unplayed"

    @pytest.mark.asyncio
    async def test_unreadable_podcast_metadata_falls_back_to_file_and_folder_names(
            self, async_client):
        async with async_client as client:
            payload = (await client.get("/library")).json()

        item = self._section(payload, "podcasts")["groups"][0]["items"][0]
        assert item["title"] == "2026-08-10 — Someone — An article"
        assert item["source"] == "elDiario.es"
        assert item["metadata"]["warnings"]
        assert item["metadata"]["artwork"] == {"present": False, "type": None}

    @pytest.mark.asyncio
    async def test_podcast_metadata_is_reused_until_the_file_changes(
            self, async_client, monkeypatch):
        from src.core.audio import audio_inspection

        loaded_paths = []

        def read_metadata(path):
            loaded_paths.append(path)
            return MagicMock(
                tags={"TIT2": "Cached episode", "TALB": "Cached show"},
                info=SimpleNamespace(length=60.0, bitrate=128000, sample_rate=44100, channels=2),
            )

        monkeypatch.setattr(audio_inspection, "MutagenFile", read_metadata)
        async with async_client as client:
            first = await client.get("/library")
            second = await client.get("/library")

        assert first.json() == second.json()
        assert len(loaded_paths) == 3  # One read for each unique audio file, not each request.

    @pytest.mark.asyncio
    async def test_download_library_file(self, async_client):
        async with async_client as client:
            response = await client.get("/library/download", params={
                "path": "podcasts/elDiario.es/2026-08-10 — Someone — An article.mp3"})

        assert response.status_code == 200
        assert response.content == b"ID3episode-one"

    @pytest.mark.asyncio
    async def test_download_library_folder_returns_zip(self, async_client, library):
        async with async_client as client:
            response = await client.get(
                "/library/download", params={"path": "audiobooks/My Book — An Author"})

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert response.content[:2] == b"PK"
        assert (library["downloads"] / "My Book — An Author.zip").is_file()

    @pytest.mark.asyncio
    async def test_folder_zip_is_reused_when_fresh(self, async_client, library):
        async with async_client as client:
            await client.get("/library/download",
                             params={"path": "audiobooks/My Book — An Author"})
            cached = library["downloads"] / "My Book — An Author.zip"
            first_mtime = cached.stat().st_mtime_ns
            await client.get("/library/download",
                             params={"path": "audiobooks/My Book — An Author"})

        assert cached.stat().st_mtime_ns == first_mtime

    @pytest.mark.asyncio
    async def test_folder_zip_is_rebuilt_when_a_chapter_changes(self, async_client, library):
        import zipfile

        async with async_client as client:
            await client.get("/library/download",
                             params={"path": "audiobooks/My Book — An Author"})
            (library["book"] / "02 — Second.mp3").write_bytes(b"ID3chapter-two")
            response = await client.get(
                "/library/download", params={"path": "audiobooks/My Book — An Author"})

        cached = library["downloads"] / "My Book — An Author.zip"
        assert response.status_code == 200
        with zipfile.ZipFile(cached) as zf:
            assert "02 — Second.mp3" in zf.namelist()

    @pytest.mark.asyncio
    async def test_download_rejects_path_traversal(self, async_client):
        async with async_client as client:
            response = await client.get(
                "/library/download", params={"path": "podcasts/../../etc/passwd"})

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_download_rejects_unknown_root(self, async_client):
        async with async_client as client:
            response = await client.get("/library/download", params={"path": "etc/passwd"})

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_download_missing_file_returns_404(self, async_client):
        async with async_client as client:
            response = await client.get(
                "/library/download", params={"path": "podcasts/elDiario.es/nope.mp3"})

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_library_file(self, async_client, library):
        episode = library["show"] / "2026-08-10 — Someone — An article.mp3"
        async with async_client as client:
            response = await client.delete("/library/item", params={
                "path": "podcasts/elDiario.es/2026-08-10 — Someone — An article.mp3"})

        assert response.status_code == 200
        assert not episode.exists()
        assert (library["show"] / "2026-08-11 — Someone — Another article.mp3").is_file()

    @pytest.mark.asyncio
    async def test_delete_library_folder_removes_folder_and_cached_zip(
            self, async_client, library):
        async with async_client as client:
            await client.get("/library/download",
                             params={"path": "audiobooks/My Book — An Author"})
            response = await client.delete(
                "/library/item", params={"path": "audiobooks/My Book — An Author"})

        assert response.status_code == 200
        assert not library["book"].exists()
        assert not (library["downloads"] / "My Book — An Author.zip").exists()

    @pytest.mark.asyncio
    async def test_delete_rejects_library_root(self, async_client, library):
        async with async_client as client:
            response = await client.delete("/library/item", params={"path": "podcasts"})

        assert response.status_code == 400
        assert library["show"].is_dir()

    @pytest.mark.asyncio
    async def test_delete_rejects_path_traversal(self, async_client, tmp_path):
        outsider = tmp_path / "outsider.mp3"
        outsider.write_bytes(b"ID3keep-me")
        async with async_client as client:
            response = await client.delete(
                "/library/item", params={"path": "podcasts/../outsider.mp3"})

        assert response.status_code == 400
        assert outsider.is_file()


# ---------------------------------------------------------------------------
# Conversion jobs write into the library, exactly like the CLI does
# ---------------------------------------------------------------------------

class TestJobsWriteToLibrary:

    @pytest.fixture(autouse=True)
    def library(self, tmp_path, monkeypatch):
        from src.web import web
        podcasts = tmp_path / "podcasts"
        books = tmp_path / "audiobooks"
        downloads = tmp_path / "downloads"
        podcasts.mkdir()
        books.mkdir()
        downloads.mkdir()
        monkeypatch.setattr(web, "PODCAST_OUTPUT_PATH", podcasts)
        monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", books)
        monkeypatch.setattr(web, "DOWNLOADS_DIR", downloads)
        return {"podcasts": podcasts, "books": books, "downloads": downloads}

    def test_url_article_goes_to_its_show_folder(self, library, fake_metadata):
        from src.web import web
        fake_metadata.url = "https://www.eldiario.es/an-article"
        fake_metadata.album_artist = "elDiario.es"
        mp3 = library["podcasts"] / "elDiario.es" / "episode.mp3"

        with (
            patch("src.web.web.text_factory", return_value=("Hello", fake_metadata)),
            patch("src.web.web.update_job"),
            patch("src.web.web.audiobook", return_value=mp3) as generate,
        ):
            web._generate_article("job-1", "https://www.eldiario.es/an-article",
                                  "test-model", "en_one")

        assert generate.call_args.kwargs["output_dir"] == str(
            library["podcasts"] / "elDiario.es")

    def test_url_article_uses_a_voice_matching_extracted_text(
            self, library, fake_metadata, voices):
        from src.web import web
        fake_metadata.url = "https://example.com/news"
        mp3 = library["podcasts"] / "Podcast" / "episode.mp3"

        with (
            patch("src.web.web.text_factory", return_value=(ENGLISH, fake_metadata)),
            patch("src.web.web.update_job"),
            patch("src.web.web.audiobook", return_value=mp3) as generate,
        ):
            web._generate_article(
                "job-language", "https://example.com/news", "test-model", "")

        assert generate.call_args.kwargs["ref_text"] == "hello"

    def test_plain_text_article_goes_to_the_audiobooks_root(self, library, fake_metadata):
        from src.web import web
        fake_metadata.url = None

        with (
            patch("src.web.web.text_factory", return_value=("Hello", fake_metadata)),
            patch("src.web.web.update_job"),
            patch("src.web.web.audiobook", return_value=library["books"] / "hello.mp3") as generate,
        ):
            web._generate_article("job-2", "Hello", "test-model", "en_one")

        assert generate.call_args.kwargs["output_dir"] == str(library["books"])

    def test_directory_input_is_adopted_into_the_library(self, library, tmp_path):
        from src.web import web
        source = tmp_path / "Loose Book"
        source.mkdir()
        (source / "01 — First.mp3").write_bytes(b"ID3chapter")

        with patch("src.web.web.update_job"):
            folder, name = web._generate_audiobook(
                "job-3", str(source), "test-model", "en_one")

        assert folder == library["books"] / "Loose Book"
        assert name == "Loose Book"
        assert (folder / "01 — First.mp3").is_file()

    def test_directory_input_zips_eagerly_for_instant_download(self, library, tmp_path):
        from src.web import web
        source = tmp_path / "Zipped Book"
        source.mkdir()
        (source / "01 — First.mp3").write_bytes(b"ID3chapter")

        with patch("src.web.web.update_job"):
            web._generate_audiobook("job-4", str(source), "test-model", "en_one")

        assert (library["downloads"] / "Zipped Book.zip").is_file()


# ---------------------------------------------------------------------------
# Chapter progress is wired into the web conversion path
# ---------------------------------------------------------------------------

class TestChapterProgress:

    @pytest.fixture(autouse=True)
    def library(self, tmp_path, monkeypatch):
        from src.web import web
        podcasts = tmp_path / "podcasts"
        books = tmp_path / "audiobooks"
        downloads = tmp_path / "downloads"
        podcasts.mkdir()
        books.mkdir()
        downloads.mkdir()
        monkeypatch.setattr(web, "PODCAST_OUTPUT_PATH", podcasts)
        monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", books)
        monkeypatch.setattr(web, "DOWNLOADS_DIR", downloads)
        return {"podcasts": podcasts, "books": books, "downloads": downloads}

    def _fake_book(self, chapters: int = 2):
        book = MagicMock()
        book.title = "A Book"
        book.author = "An Author"
        book.extract_cover.return_value = None
        book.content_chapters = [SimpleNamespace(
            index=i + 1, title=f"Chapter {i + 1}", text=ENGLISH,
        ) for i in range(chapters)]
        return book

    def test_progress_moves_before_the_first_chapter_finishes(self, library, tmp_path):
        """Regression: chapter-level updates alone left the dashboard stuck at 0%."""
        from src.web import web
        source = tmp_path / "book.epub"
        source.write_bytes(b"epub")
        percents = []

        def _convert(*args, **kwargs):
            kwargs["progress_callback"](
                {"chunk": 1, "percent": 50.0, "eta_seconds": 1.0, "eta": "00:00:01"})
            return tmp_path / "chapter.mp3"

        def _update(job_id, **fields):
            if "progress" in fields:
                percents.append(fields["progress"]["percent"])

        with (
            patch("src.core.sources.source.open_book", return_value=self._fake_book(chapters=2)),
            patch("src.web.web.update_job", side_effect=_update),
            patch("src.core.sources.convert.convert_chapter", side_effect=_convert),
        ):
            web._generate_audiobook("job-batch-3", str(source), "test-model", "en_one")

        assert percents[0] == 25.0, "expected mid-chapter progress before chapter 1 ends"
        assert percents == sorted(percents), "progress must never go backwards"


class TestTitlePrefetch:

    @staticmethod
    def _title(job_id):
        from src.web import web
        return (web.get_job(job_id) or {})["title"]

    def _job(self, status="running", title=None):
        import uuid
        from src.web import web
        job_id = str(uuid.uuid4())
        web.create_job(job_id, element="e", model="m", voice="v", kind="article")
        web.update_job(job_id, status=status, **({"title": title} if title else {}))
        return job_id

    def test_sets_title_while_queued(self):
        from src.web import web
        job_id = self._job()
        web._prefetch_job_title(job_id, "plain words here")
        assert self._title(job_id).startswith("Readify Audio - ")

    def test_does_not_overwrite_existing_title(self):
        from src.web import web
        job_id = self._job(title="Worker title")
        web._prefetch_job_title(job_id, "plain words here")
        assert self._title(job_id) == "Worker title"

    def test_does_not_touch_finished_job(self):
        from src.web import web
        job_id = self._job(status="done")
        web._prefetch_job_title(job_id, "plain words here")
        assert self._title(job_id) is None

    def test_failure_is_swallowed(self):
        from src.web import web
        job_id = self._job()
        with patch("src.web.web.get_resource_metadata", side_effect=RuntimeError("boom")):
            web._prefetch_job_title(job_id, "https://x.y")
        assert self._title(job_id) is None
