"""Exercise the remote synthesis contract without a server or model weights."""

import base64
import json
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest
import soundfile as sf

from src.core import config
from src.core.audio import audio, cache, omlx
from src.core.audio.metadata import AudioMetadata
from src.core.errors import ConfigError, SynthesisError
from src.core.sources.convert import convert_chapter
from src.core.sources.source import Book, Chapter


def wav_bytes(level=0.25, sample_rate=22_050, channels=1):
    wav = BytesIO()
    sf.write(wav, np.full((120, channels), level), sample_rate, format="WAV")
    return wav.getvalue()


@pytest.fixture
def remote(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "TTS_CACHE_FOLDER", tmp_path)
    monkeypatch.setattr(config, "TTS_API_BASE_URL", "http://omlx.test/v1/")
    monkeypatch.setattr(config, "TTS_API_KEY_FILE", None)
    monkeypatch.delenv("TTS_API_KEY", raising=False)
    http_client = httpx.Client

    def respond(handler):
        def client(**kwargs):
            return http_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(omlx.httpx, "Client", client)

    return respond


@pytest.mark.parametrize("base", ["http://omlx.test", "http://omlx.test/v1/"])
def test_clone_posts_bare_wav_and_uses_response_sample_rate(remote, tmp_path, monkeypatch, base):
    monkeypatch.setattr(config, "TTS_API_BASE_URL", base)
    key_file = tmp_path / "fake-key"
    key_file.write_text("fake-bearer\n")
    monkeypatch.setattr(config, "TTS_API_KEY_FILE", str(key_file))
    monkeypatch.setenv("TTS_API_KEY", "other-fake-key")
    reference = tmp_path / "voice.wav"
    reference.write_bytes(wav_bytes())
    seen = []

    def handle(request):
        assert request.method == "POST"
        assert str(request.url) == "http://omlx.test/v1/audio/speech"
        assert request.headers["authorization"] == "Bearer fake-bearer"
        payload = json.loads(request.content)
        seen.append(payload)
        assert payload["model"] == "Qwen3-TTS"
        assert payload["input"] == "Read this"
        assert payload["response_format"] == "wav"
        assert payload["ref_text"] == "Reference transcript"
        assert base64.b64decode(payload["ref_audio"], validate=True) == reference.read_bytes()
        return httpx.Response(200, content=wav_bytes(sample_rate=32_000, channels=2))

    remote(handle)
    output = audio.cached_generate("Read this", "Qwen3-TTS", reference, "Reference transcript")
    assert sf.info(output).samplerate == 32_000
    assert sf.info(output).channels == 1
    assert sf.info(output).format == "FLAC"
    key_file.unlink()
    assert audio.cached_generate("Read this", "Qwen3-TTS", reference, "Reference transcript") == output
    assert len(seen) == 1


def test_cache_invalidates_for_endpoint_model_reference_or_transcript(remote, tmp_path, monkeypatch):
    remote(lambda _: httpx.Response(200, content=wav_bytes()))
    reference = tmp_path / "voice.wav"
    reference.write_bytes(wav_bytes())
    paths = [audio.cached_generate("Text", "A", reference, "old transcript")]
    paths.append(audio.cached_generate("Text", "A", reference, "new transcript"))
    reference.write_bytes(wav_bytes(level=0.125))
    paths.append(audio.cached_generate("Text", "A", reference, "new transcript"))
    paths.append(audio.cached_generate("Text", "B", reference, "new transcript"))
    monkeypatch.setattr(config, "TTS_API_BASE_URL", "http://second-omlx.test")
    paths.append(audio.cached_generate("Text", "B", reference, "new transcript"))
    assert len(set(paths)) == 5


def test_invalid_clone_stops_before_request(remote, tmp_path, monkeypatch):
    remote(lambda _: pytest.fail("invalid reference must not reach oMLX"))
    reference = tmp_path / "voice.wav"
    reference.write_bytes(b"invalid")
    with pytest.raises(SynthesisError, match="both a reference WAV and its transcript"):
        audio.cached_generate("Text", ref_audio_path=reference, ref_text="  ")
    with pytest.raises(SynthesisError, match="valid WAV"):
        audio.cached_generate("Text", ref_audio_path=reference, ref_text="Transcript")
    monkeypatch.setattr(omlx, "_MAX_REFERENCE_BYTES", 6)
    with pytest.raises(SynthesisError, match="20 MiB limit"):
        audio.cached_generate("Text", ref_audio_path=reference, ref_text="Transcript")


@pytest.mark.parametrize("base", ["", "file:///audio", "https://a:b@omlx.test", "http://omlx.test?key=x"])
def test_config_rejects_missing_or_unsafe_url(remote, monkeypatch, base):
    remote(lambda _: pytest.fail("invalid config must not reach oMLX"))
    monkeypatch.setattr(config, "TTS_API_BASE_URL", base)
    with pytest.raises(ConfigError, match="TTS_API_BASE_URL"):
        audio.cached_generate("Text")


@pytest.mark.parametrize("status", [307, 401, 429, 500])
def test_status_errors_do_not_publish_cache_or_follow_redirects(remote, tmp_path, status, monkeypatch):
    monkeypatch.setenv("TTS_API_KEY", "fake-bearer")
    seen = []

    def handle(request):
        seen.append(request.url.host)
        return httpx.Response(status, headers={"Location": "https://other.test/"}, text="raw response")

    remote(handle)
    with pytest.raises(SynthesisError, match=f"^oMLX speech request failed \\(HTTP {status}\\)$"):
        audio.cached_generate("Text")
    assert seen == ["omlx.test"]
    assert list(tmp_path.iterdir()) == []


def test_timeout_and_malformed_response_do_not_publish_cache(remote, tmp_path):
    def timeout(_):
        raise httpx.ReadTimeout("raw timeout")

    remote(timeout)
    with pytest.raises(SynthesisError, match="timed out"):
        audio.cached_generate("Text")
    remote(lambda _: httpx.Response(200, json={"error": "not WAV"}))
    with pytest.raises(SynthesisError, match="no usable WAV"):
        audio.cached_generate("Text")
    assert list(tmp_path.iterdir()) == []


def test_failed_flac_write_does_not_replace_a_valid_cache_entry(remote, tmp_path, monkeypatch):
    response = wav_bytes()
    remote(lambda _: httpx.Response(200, content=response))
    output = audio.cached_generate("Text")
    original = output.read_bytes()

    def failed_write(path, *args, **kwargs):
        path.write_bytes(b"partial FLAC")
        raise OSError("disk write interrupted")

    monkeypatch.setattr(sf, "write", failed_write)
    with pytest.raises(OSError, match="disk write interrupted"):
        audio.cached_generate("Text", use_cache=False)
    assert output.read_bytes() == original
    assert list(tmp_path.iterdir()) == [output]


def test_retry_reuses_completed_chunks_and_progress_reaches_100(remote, tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "chunk_text", lambda *a, **kw: iter(["one", "two", "three"]))
    reference = tmp_path / "voice.wav"
    reference.write_bytes(wav_bytes())
    calls = []

    def handle(request):
        payload = json.loads(request.content)
        assert payload["ref_text"] == "Transcript"
        assert base64.b64decode(payload["ref_audio"], validate=True) == reference.read_bytes()
        calls.append(payload["input"])
        if calls == ["one", "two"]:
            return httpx.Response(503)
        return httpx.Response(200, content=wav_bytes())

    remote(handle)
    with pytest.raises(SynthesisError, match="503"):
        list(audio.generate_audio("one two three", ref_audio_path=reference, ref_text="Transcript"))
    events = []
    paths = list(audio.generate_audio(
        "one two three", ref_audio_path=reference, ref_text="Transcript", progress_callback=events.append,
    ))
    assert len(paths) == 3
    assert calls == ["one", "two", "two", "three"]
    assert [event["chunk"] for event in events] == [1, 2, 3]
    assert events[-1] == {"chunk": 3, "percent": 100, "eta_seconds": 0, "eta": "00:00:00"}


def test_chapter_preserves_intro_order_clone_and_existing_output(remote, tmp_path, monkeypatch):
    reference = tmp_path / "voice.wav"
    reference.write_bytes(wav_bytes())
    calls = []

    def handle(request):
        payload = json.loads(request.content)
        assert payload["ref_text"] == "Transcript"
        assert base64.b64decode(payload["ref_audio"], validate=True) == reference.read_bytes()
        calls.append(payload["input"])
        return httpx.Response(200, content=wav_bytes())

    remote(handle)
    monkeypatch.setattr(audio, "chunk_text", lambda *a, **kw: iter(["one", "two"]))
    intro = tmp_path / "intro.wav"
    intro.write_bytes(wav_bytes())
    monkeypatch.setattr(config, "CLIPS", {"clip": intro})
    muxes = []

    def ffmpeg():
        mux = MagicMock()
        mux.option.return_value = mux
        mux.input.return_value = mux
        mux.output.return_value = mux
        mux.execute.side_effect = lambda: Path(mux.output.call_args.args[0]).write_bytes(b"rendered")
        muxes.append(mux)
        return mux

    monkeypatch.setattr(audio, "FFmpeg", ffmpeg)
    monkeypatch.setattr(audio, "write_id3_tags", lambda *_: None)
    book = MagicMock(spec=Book)
    book.metadata_for.return_value = AudioMetadata(title="Book")
    chapter = Chapter(index=1, doc_id="chapter", href="chapter.xhtml", title="Chapter", text="one two")
    output = convert_chapter(book, chapter, "Qwen3-TTS", tmp_path, None,
                             ref_audio=reference, ref_text="Transcript", book_intros=True, intro="clip")
    assert calls == ["Chapter", "one", "two"]
    assert "sample_rates=22050" in muxes[0].output.call_args.args[1]["filter_complex"]
    assert Path(muxes[1].input.call_args_list[0].args[0]).name.startswith("entradilla_")
    assert len(muxes[1].input.call_args_list) == 3
    assert output.read_bytes() == b"rendered"
    assert convert_chapter(book, chapter, "Qwen3-TTS", tmp_path, None) == output
    assert calls == ["Chapter", "one", "two"]
