"""Shared fixtures for the voice-selection tests."""
import os
import tempfile
from pathlib import Path

import pytest

from src.core import config
from src.core.config import TtsVoice

# Keep the persistent conversion-job DB out of the real downloads/ directory so
# test runs never leave rows behind in the app's job history.
_TEST_JOBS_DB = Path(tempfile.gettempdir()) / "talk-test-jobs.db"
_TEST_JOBS_DB.unlink(missing_ok=True)
os.environ["TALK_JOBS_DB"] = str(_TEST_JOBS_DB)

# Sample bodies long enough for langdetect to be reliable.
ENGLISH = (
    "The committee published its annual report on Monday, describing a steady "
    "increase in the number of households connected to the new network."
)
SPANISH = (
    "El comité publicó su informe anual el lunes, describiendo un aumento "
    "constante en el número de hogares conectados a la nueva red."
)


@pytest.fixture
def voices(monkeypatch):
    """A tiny voice catalogue: one Spanish, one English, one explicit-only."""
    catalogue = {
        "es_one": TtsVoice(lang=["es"], path="voices/es.wav",
                           display="ES", transcript="hola"),
        "en_one": TtsVoice(lang=["en"], path="voices/en.wav",
                           display="EN", transcript="hello"),
        "no_lang": TtsVoice(lang=[], path="voices/x.wav",
                            display="X", transcript="x"),
    }
    monkeypatch.setattr(config, "VOICES", catalogue)
    return catalogue
