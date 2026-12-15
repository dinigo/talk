import sys

import pytest

from src.cli import cli
from src.core.audio import voice as voice_module
from tests.conftest import ENGLISH, SPANISH


@pytest.fixture
def detected(monkeypatch):
    """Record every text handed to language detection."""
    seen = []
    real = voice_module.detect_language

    def spy(text, *args, **kwargs):
        seen.append(text)
        return real(text, *args, **kwargs)

    monkeypatch.setattr(voice_module, "detect_language", spy)
    return seen


@pytest.fixture
def audiobook_calls(monkeypatch):
    """Stub out synthesis; record the kwargs the CLI would generate with."""
    calls = []
    monkeypatch.setattr(cli, "audiobook", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(cli, "speech", lambda **kwargs: calls.append(kwargs))
    return calls


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["talk", *argv])
    cli._main()


def test_file_target_detects_language_of_the_file_contents(
        tmp_path, monkeypatch, voices, detected, audiobook_calls):
    # The target is a *path*: detection must see the extracted body, not the
    # path string (which would look like neither English nor Spanish).
    article = tmp_path / "article.txt"
    article.write_text(ENGLISH)

    run_cli(monkeypatch, str(article), "--folder", str(tmp_path))

    assert detected and ENGLISH.startswith(detected[0][:50])
    assert str(article) not in detected
    assert audiobook_calls[0]["ref_text"] == voices["en_one"].transcript


def test_url_target_detects_language_of_the_extracted_article(
        tmp_path, monkeypatch, voices, detected, audiobook_calls):
    from src.core.audio.metadata import AudioMetadata

    monkeypatch.setattr(
        cli, "text_factory",
        lambda txt: (SPANISH, AudioMetadata(title="T", url=txt)),
        raising=False)

    run_cli(monkeypatch, "https://example.com/es/noticia", "--folder", str(tmp_path))

    assert detected
    assert "example.com" not in detected[0]
    assert audiobook_calls[0]["ref_text"] == voices["es_one"].transcript


def test_explicit_voice_skips_detection(
        tmp_path, monkeypatch, voices, detected, audiobook_calls):
    article = tmp_path / "article.txt"
    article.write_text(ENGLISH)

    run_cli(monkeypatch, str(article), "--voice", "es_one", "--folder", str(tmp_path))

    assert detected == []
    assert audiobook_calls[0]["ref_text"] == voices["es_one"].transcript


def test_unknown_explicit_voice_exits(tmp_path, monkeypatch, voices, audiobook_calls):
    article = tmp_path / "article.txt"
    article.write_text(ENGLISH)

    with pytest.raises(SystemExit):
        run_cli(monkeypatch, str(article), "--voice", "nope", "--folder", str(tmp_path))
    assert audiobook_calls == []
