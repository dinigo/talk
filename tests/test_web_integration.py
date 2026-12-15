"""Integration tests for web.py — use real models and real audio.

Run with: uv run pytest tests/test_web_integration.py -m integration -v

These tests require:
- The TTS model to be available locally (TRANSFORMERS_OFFLINE=1 compatible)
- The TTS_REF_AUDIO to exist (set in .env)
- ffmpeg installed
"""
import os
from pathlib import Path

import pytest
import httpx

from src.core import config

PROJECT_ROOT = Path(__file__).parent.parent
DOWNLOADS_DIR = PROJECT_ROOT / "downloads"

# Model used in .env (small enough for integration tests)
INTEGRATION_MODEL = os.getenv("TTS_MODEL", "bosonai/higgs-audio-v3-tts-4b")
INTEGRATION_VOICE = config.TTS_VOICE or next(iter(config.VOICES), "")
SHORT_TEXT = "Hola mundo."


@pytest.fixture
def async_client():
    from src.web.web import app
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test", timeout=300.0)


# ---------------------------------------------------------------------------
# /download — real model
# ---------------------------------------------------------------------------

@pytest.mark.integration
class TestDownloadIntegration:

    @pytest.mark.asyncio
    async def test_download_returns_mp3(self, async_client):
        """Short text produces a downloadable MP3 file."""
        async with async_client as client:
            response = await client.get(
                "/download",
                params={"element": SHORT_TEXT, "model": INTEGRATION_MODEL, "voice": INTEGRATION_VOICE},
            )

        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        assert "audio/mpeg" in response.headers.get("content-type", "")
        assert len(response.content) > 0, "MP3 response body is empty"

    @pytest.mark.asyncio
    async def test_download_content_is_valid_mp3(self, async_client):
        """The downloaded file starts with valid ID3/MPEG magic bytes."""
        async with async_client as client:
            response = await client.get(
                "/download",
                params={"element": SHORT_TEXT, "model": INTEGRATION_MODEL, "voice": INTEGRATION_VOICE},
            )

        assert response.status_code == 200
        # ID3 header or MPEG sync word
        assert response.content[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"), (
            f"File does not look like MP3, starts with: {response.content[:4].hex()}"
        )

    @pytest.mark.asyncio
    async def test_download_saves_file_to_downloads_dir(self, async_client):
        """The generated MP3 is persisted in the downloads/ directory."""
        async with async_client as client:
            response = await client.get(
                "/download",
                params={"element": SHORT_TEXT, "model": INTEGRATION_MODEL, "voice": INTEGRATION_VOICE},
            )

        assert response.status_code == 200
        # The downloads/ directory must exist and contain at least one MP3
        assert DOWNLOADS_DIR.exists(), "downloads/ directory was not created"
        mp3_files = list(DOWNLOADS_DIR.glob("*.mp3"))
        assert len(mp3_files) >= 1, "No MP3 files found in downloads/ after successful download"

    @pytest.mark.asyncio
    async def test_download_content_disposition_header(self, async_client):
        """The response includes a Content-Disposition header for browser download."""
        async with async_client as client:
            response = await client.get(
                "/download",
                params={"element": SHORT_TEXT, "model": INTEGRATION_MODEL, "voice": INTEGRATION_VOICE},
            )

        assert response.status_code == 200
        cd = response.headers.get("content-disposition", "")
        assert "attachment" in cd, f"Expected Content-Disposition: attachment, got: {cd}"
