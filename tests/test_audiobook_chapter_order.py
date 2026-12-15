import httpx
import pytest


@pytest.mark.parametrize("loose", [False, True])
async def test_library_orders_audiobook_chapters_naturally(tmp_path, monkeypatch, loose):
    from src.web import web

    root = tmp_path / "audiobooks"
    folder = root if loose else root / "Book"
    folder.mkdir(parents=True)
    filenames = [
        "131 - End.mp3", "129 - Before.mp3", "13 - Start.mp3", "130 - Next.mp3",
    ]
    for filename in filenames:
        (folder / filename).write_bytes(b"audio")

    def inspect(path):
        return {
            "normalized": {
                "title": path.stem, "source": None,
                "album": "Alphabetical first" if path.name.startswith("129") else "Other album",
            },
            "duration_seconds": 60, "fingerprint_sha256": path.name, "created_at": None,
        }

    monkeypatch.setattr(web, "inspect_audio", inspect)
    monkeypatch.setattr(web, "AUDIOBOOK_OUTPUT_PATH", root)
    monkeypatch.setattr(web, "PODCAST_OUTPUT_PATH", tmp_path / "podcasts")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=web.app), base_url="http://test",
    ) as client:
        response = await client.get("/library")

    assert response.status_code == 200
    section = next(s for s in response.json()["sections"] if s["name"] == "audiobooks")
    group = section["groups"][0]
    assert [item["filename"] for item in group["items"]] == [
        "13 - Start.mp3", "129 - Before.mp3", "130 - Next.mp3", "131 - End.mp3",
    ]
    assert [item["position"] for item in group["items"]] == [1, 2, 3, 4]
    prefix = "audiobooks" if loose else "audiobooks/Book"
    assert [item["path"] for item in group["items"]] == [
        f"{prefix}/{name}" for name in
        ["13 - Start.mp3", "129 - Before.mp3", "130 - Next.mp3", "131 - End.mp3"]
    ]
    assert group["title"] == "Alphabetical first"
