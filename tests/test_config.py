import pytest

from src.core import config


def test_resolve_intro_disabled_values_return_none():
    assert config.resolve_intro(False) is None
    for spec in ("false", "none", "no", "off", "0", ""):
        assert config.resolve_intro(spec) is None, spec


def test_resolve_intro_random_returns_a_configured_clip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CLIPS", {"intro": tmp_path / "intro.mp3"})
    clip = config.resolve_intro(None)
    assert clip in config.CLIPS.values()
    clip = config.resolve_intro("random")
    assert clip in config.CLIPS.values()


def test_resolve_intro_unknown_clip_raises_keyerror():
    with pytest.raises(KeyError):
        config.resolve_intro("definitely-not-a-configured-clip")


def test_typed_config_is_authoritative():
    # VOICES/CLIPS/RSS are derived from the validated TtsConfig instance.
    assert config.VOICES == config.CONFIG.voices
    assert set(config.RSS_SOURCES) == set(config.CONFIG.rss)
