"""Embedded chapter metadata exposed through cached audio inspection."""

from types import SimpleNamespace

from mutagen.id3 import CHAP, ID3, TIT2

from src.core.audio import audio_inspection


def inspect_fixture(tmp_path, monkeypatch, *, tags=None, chapters=None, length=120):
    path = tmp_path / "book.m4b"
    path.write_bytes(b"audio fixture")
    audio = SimpleNamespace(tags=tags, chapters=chapters, info=SimpleNamespace(length=length))
    monkeypatch.setattr(audio_inspection, "MutagenFile", lambda _: audio)
    return path, audio_inspection.inspect_audio(path)


def test_mp4_chapters_are_sorted_json_safe_and_cached_independently(tmp_path, monkeypatch):
    path, metadata = inspect_fixture(tmp_path, monkeypatch, chapters=[
        SimpleNamespace(start=60.5, title="Second"),
        SimpleNamespace(start=0, title="First"),
    ])
    expected = [{"title": "First", "startTime": 0}, {"title": "Second", "startTime": 60.5}]
    assert metadata["chapters"] == expected
    assert not metadata["warnings"]
    metadata["chapters"].clear()
    assert audio_inspection.inspect_audio(path)["chapters"] == expected


def test_id3_chap_frames_convert_milliseconds_without_dumping_frames_as_text_tags(tmp_path, monkeypatch):
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Whole book"]))
    for identifier, start, title in [("two", 30500, "Second"), ("one", 0, "First")]:
        tags.add(CHAP(element_id=identifier, start_time=start, end_time=60000,
                      start_offset=0xFFFFFFFF, end_offset=0xFFFFFFFF,
                      sub_frames=[TIT2(encoding=3, text=[title])]))
    _, metadata = inspect_fixture(tmp_path, monkeypatch, tags=tags)
    assert metadata["chapters"] == [
        {"title": "First", "startTime": 0}, {"title": "Second", "startTime": 30.5},
    ]
    assert metadata["tags"] == {"TIT2": "Whole book"}
    assert not metadata["warnings"]


def test_invalid_and_duplicate_timestamps_report_warnings_without_losing_other_metadata(tmp_path, monkeypatch):
    _, metadata = inspect_fixture(tmp_path, monkeypatch, chapters=[
        SimpleNamespace(start=start, title="Chapter") for start in [0, 0, -1, float("nan"), 120, "30"]
    ])
    assert metadata["chapters"] == [{"title": "Chapter", "startTime": 0}]
    assert len(metadata["warnings"]) == 5
    assert metadata["duration_seconds"] == 120


def test_audio_without_embedded_chapters_has_no_fabricated_chapters(tmp_path, monkeypatch):
    _, metadata = inspect_fixture(tmp_path, monkeypatch)
    assert metadata["chapters"] == []
    assert not metadata["warnings"]
