"""Synthesize speech through the configured oMLX server."""

import base64
import os
from io import BytesIO
from pathlib import Path

from src.core import config
from src.core.errors import ConfigError, SynthesisError

import httpx
import numpy as np
import soundfile as sf

_MAX_ENCODED_REFERENCE_BYTES = 20 * 1024 * 1024
_MAX_REFERENCE_BYTES = (_MAX_ENCODED_REFERENCE_BYTES // 4) * 3
_WAV_FORMATS = {"WAV", "WAVEX", "RF64"}
_TIMEOUT = httpx.Timeout(300, connect=10)


def speech_url() -> httpx.URL:
    raw = config.TTS_API_BASE_URL.strip()
    if not raw:
        raise ConfigError("Set TTS_API_BASE_URL to the oMLX server URL")
    try:
        base = httpx.URL(raw)
    except httpx.InvalidURL:
        raise ConfigError("TTS_API_BASE_URL must be an HTTP(S) server URL") from None
    if (base.scheme not in {"http", "https"} or not base.host or base.userinfo
            or base.query or base.fragment):
        raise ConfigError("TTS_API_BASE_URL must be an HTTP(S) server URL without credentials, query or fragment")
    path = base.path.rstrip("/")
    if not path.endswith("/v1"):
        path += "/v1"
    return base.copy_with(path=f"{path}/audio/speech")


def _auth_headers() -> dict[str, str]:
    if config.TTS_API_KEY_FILE:
        try:
            key = Path(config.TTS_API_KEY_FILE).expanduser().read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            raise ConfigError("Could not read TTS_API_KEY_FILE") from None
        if not key:
            raise ConfigError("TTS_API_KEY_FILE is empty")
    else:
        key = os.getenv("TTS_API_KEY", "").strip()
    if not key:
        return {}
    if not key.isascii() or not all(33 <= ord(char) <= 126 for char in key):
        raise ConfigError("The oMLX API key must contain visible ASCII characters only")
    return {"Authorization": f"Bearer {key}"}


def read_reference(path: Path | None, transcript: str | None) -> bytes | None:
    if path is None and not transcript:
        return None
    if path is None or not transcript or not transcript.strip():
        raise SynthesisError("Voice cloning requires both a reference WAV and its transcript")
    try:
        with Path(path).expanduser().open("rb") as reference:
            data = reference.read(_MAX_REFERENCE_BYTES + 1)
    except OSError:
        raise SynthesisError("Could not read the reference WAV") from None
    if len(data) > _MAX_REFERENCE_BYTES:
        raise SynthesisError("The base64-encoded reference WAV would exceed the oMLX 20 MiB limit")
    try:
        info = sf.info(BytesIO(data))
    except sf.SoundFileError:
        raise SynthesisError("The reference audio must be a valid WAV file") from None
    if info.format not in _WAV_FORMATS or info.frames <= 0:
        raise SynthesisError("The reference audio must be a non-empty WAV file")
    return data


def synthesize(
        url: httpx.URL,
        model: str,
        text: str,
        reference: bytes | None,
        transcript: str | None,
        options: dict,
) -> tuple[np.ndarray, int]:
    payload = {**options, "model": model, "input": text, "response_format": "wav"}
    if reference is not None:
        payload.update(ref_audio=base64.b64encode(reference).decode("ascii"), ref_text=transcript)
    headers = _auth_headers()
    try:
        with httpx.Client(timeout=_TIMEOUT, follow_redirects=False, trust_env=False) as client:
            response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise SynthesisError(f"oMLX speech request failed (HTTP {exc.response.status_code})") from None
    except httpx.TimeoutException:
        raise SynthesisError("oMLX speech request timed out") from None
    except httpx.RequestError:
        raise SynthesisError("Could not complete the oMLX speech request") from None

    try:
        with sf.SoundFile(BytesIO(response.content)) as wav:
            if wav.format not in _WAV_FORMATS or wav.frames <= 0:
                raise SynthesisError("oMLX returned no usable WAV audio")
            samples = wav.read(dtype="float32", always_2d=True)
            sample_rate = wav.samplerate
    except sf.SoundFileError:
        raise SynthesisError("oMLX returned no usable WAV audio") from None
    if len(samples) == 0 or not np.isfinite(samples).all():
        raise SynthesisError("oMLX returned no usable WAV audio")
    return samples.mean(axis=1), sample_rate
