from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend import intelligence
from backend.main import app
from backend.store import database, initialize


@pytest.fixture
def recording(tmp_path, monkeypatch):
    monkeypatch.setenv("VISION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(intelligence, "llm_status", lambda: {"configured": True})
    initialize()
    video_id = str(uuid4())
    with database() as db:
        db.execute(
            "INSERT INTO videos (id, name, mime, duration_ms, created_at, status) VALUES (?, ?, ?, ?, ?, ?)",
            (video_id, "Lesson", "video/mp4", 120_000, 0, "ready"),
        )
        db.execute("INSERT INTO screen_jobs VALUES (?, 'ready')", (video_id,))
    with TestClient(app, base_url="http://localhost") as client:
        yield video_id, client


def add_cues(video_id, count):
    with database() as db:
        db.executemany(
            "INSERT INTO segments (video_id, position, start_ms, end_ms, text, embedding) VALUES (?, ?, ?, ?, ?, ?)",
            [(video_id, i, i * 1000 + 123, i * 1000 + 987, f"Source {i}", b"") for i in range(count)],
        )


def test_downloads_preserve_all_cue_times_and_use_translated_text(recording, monkeypatch):
    video_id, client = recording
    add_cues(video_id, 100)

    def translate(untrusted_evidence, **kwargs):
        return {"segments": [{"id": cue["id"], "text": f"अनुवाद {cue['id']}"} for cue in reversed(untrusted_evidence)]}

    monkeypatch.setattr(intelligence, "complete_json_or_text", translate)
    response = client.post(f"/api/v1/videos/{video_id}/translate", json={"language": "Hindi"})
    assert response.status_code == 200
    data = response.json()
    assert not data["provider_required"]
    assert len(data["segments"]) == 100
    assert data["segments"][0] == {"start_ms": 123, "end_ms": 987, "text": "अनुवाद 0"}
    assert data["subtitle_files"]["srt"].endswith("100\n00:01:39,123 --> 00:01:39,987\nअनुवाद 99\n")
    assert data["subtitle_files"]["vtt"].startswith("WEBVTT\n\n1\n00:00:00.123 --> 00:00:00.987\nअनुवाद 0\n")


@pytest.mark.parametrize("items", [
    [{"id": 0, "text": "Uno"}],
    [{"id": 0, "text": "Uno"}, {"id": 0, "text": "Dos"}],
    [{"id": 0, "text": "Uno"}, {"id": 1, "text": "  "}],
    [{"id": 0, "text": "Uno"}, {"id": True, "text": "Dos"}],
    [{"id": 0, "text": "Uno"}, None],
])
def test_incomplete_translation_returns_source_without_downloads(recording, monkeypatch, items):
    video_id, client = recording
    add_cues(video_id, 2)
    monkeypatch.setattr(intelligence, "complete_json_or_text", Mock(return_value={"segments": items}))
    result = client.post(f"/api/v1/videos/{video_id}/translate", json={"language": "Spanish"}).json()
    assert result["provider_required"]
    assert "incomplete" in result["message"]
    assert result["subtitle_files"] == {}
    assert [s["text"] for s in result["segments"]] == ["Source 0", "Source 1"]


@pytest.mark.parametrize(("count", "configured"), [(0, True), (2, False), (101, True)])
def test_unavailable_translations_skip_provider(recording, monkeypatch, count, configured):
    video_id, client = recording
    add_cues(video_id, count)
    provider = Mock()
    monkeypatch.setattr(intelligence, "complete_json_or_text", provider)
    monkeypatch.setattr(intelligence, "llm_status", lambda: {"configured": configured})
    result = client.post(f"/api/v1/videos/{video_id}/translate", json={"language": "Hindi"}).json()
    assert result["subtitle_files"] == {}
    assert len(result["segments"]) == count
    if count == 101:
        assert "100" in result["message"]
    provider.assert_not_called()
