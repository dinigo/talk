from pathlib import Path

import pytest

from src.core import config
from src.core.audio import voice as voice_module
from tests.conftest import ENGLISH, SPANISH


def test_resolve_voice_known_returns_path_and_transcript(voices):
    path, transcript = voice_module.resolve_voice("en_one")
    assert isinstance(path, Path)
    assert path.is_absolute()
    assert isinstance(transcript, str) and transcript


def test_resolve_voice_unknown_raises_keyerror():
    with pytest.raises(KeyError):
        voice_module.resolve_voice("no-such-voice")


def test_voices_for_language_matches_only_that_language(voices):
    assert set(voice_module.voices_for_language("en")) == {"en_one"}
    assert set(voice_module.voices_for_language("es")) == {"es_one"}


def test_voices_for_language_ignores_explicit_only_and_unknown_langs(voices):
    assert voice_module.voices_for_language("de") == {}
    assert voice_module.voices_for_language(None) == {}
    assert "no_lang" not in voice_module.voices_for_language("en")


def test_random_voice_picks_within_the_language(voices):
    assert voice_module.random_voice("es") == "es_one"
    assert voice_module.random_voice("de") is None


def test_random_voice_accepts_an_explicit_pool(voices):
    pool = {"en_one": voices["en_one"]}
    assert voice_module.random_voice("en", pool) == "en_one"
    assert voice_module.random_voice("es", pool) is None


def test_explicit_voice_wins_over_detection(voices):
    assert voice_module.select_voice(explicit="es_one", text=ENGLISH) == "es_one"


def test_explicit_voice_wins_over_fallback(voices):
    assert voice_module.select_voice(explicit="en_one", text=None,
                                     fallback="es_one") == "en_one"


def test_english_text_picks_english_voice_over_configured_fallback(voices):
    # Regression: TTS_VOICE was the argparse default for --voice, so a Spanish
    # configured default read English texts with a Spanish voice.
    assert voice_module.select_voice(text=ENGLISH, fallback="es_one") == "en_one"


def test_spanish_text_picks_spanish_voice_over_configured_fallback(voices):
    assert voice_module.select_voice(text=SPANISH, fallback="en_one") == "es_one"


def test_unmatched_language_falls_back_to_configured_voice(voices, monkeypatch):
    monkeypatch.setattr(voice_module, "detect_language", lambda text: "de")
    assert voice_module.select_voice(text="irrelevant", fallback="es_one") == "es_one"


def test_detection_failure_falls_back_to_configured_voice(voices, monkeypatch):
    def boom(text):
        raise RuntimeError("Sample size is too small")

    monkeypatch.setattr(voice_module, "detect_language", boom)
    assert voice_module.select_voice(text="hi", fallback="en_one") == "en_one"


def test_no_text_uses_fallback(voices):
    assert voice_module.select_voice(text=None, fallback="es_one") == "es_one"


def test_no_match_and_no_fallback_returns_none(voices, monkeypatch):
    monkeypatch.setattr(voice_module, "detect_language", lambda text: "de")
    assert voice_module.select_voice(text="irrelevant", fallback=None) is None


def test_explicit_only_voices_are_never_auto_picked(voices, monkeypatch):
    monkeypatch.setattr(config, "VOICES", {"no_lang": voices["no_lang"]})
    assert voice_module.select_voice(text=ENGLISH, fallback=None) is None


def test_voice_gen_args_returns_ref_audio_and_text_for_detected_language(voices):
    args = voice_module.voice_gen_args(text=ENGLISH, fallback="es_one")
    assert set(args) == {"ref_audio", "ref_text"}
    assert args["ref_text"] == voices["en_one"].transcript
    assert args["ref_audio"].name == "en.wav"


def test_voice_gen_args_honours_explicit_voice(voices):
    args = voice_module.voice_gen_args(explicit="es_one", text=ENGLISH)
    assert args["ref_text"] == voices["es_one"].transcript


def test_voice_gen_args_empty_when_no_voice_applies(voices, monkeypatch):
    monkeypatch.setattr(voice_module, "detect_language", lambda text: "de")
    assert voice_module.voice_gen_args(text="irrelevant", fallback=None) == {}


def test_voice_gen_args_unknown_voice_raises_keyerror(voices):
    with pytest.raises(KeyError):
        voice_module.voice_gen_args(explicit="no-such-voice", text=ENGLISH)


def test_deterministic_voice_is_stable_for_the_same_target(voices):
    picked = voice_module.deterministic_voice("https://example.com/a")
    assert picked in voices
    assert voice_module.deterministic_voice("https://example.com/a") == picked


def test_deterministic_voice_can_differ_across_targets(voices):
    picks = {voice_module.deterministic_voice(f"target-{i}") for i in range(20)}
    assert picks <= set(voices)
    assert len(picks) > 1


def test_deterministic_voice_empty_target_or_pool_returns_none(voices):
    assert voice_module.deterministic_voice("") is None
    assert voice_module.deterministic_voice("x", {}) is None
