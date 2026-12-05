"""Run from vision-ai with python -m tests.check_workflow (requires both models)."""

import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


def wait_for_screen(client, path):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        detail = client.get(path).json()
        if detail["screen_status"] == "ready":
            return detail
        assert "failed" not in (detail["screen_status"], detail["status"]), detail
        time.sleep(0.25)
    raise AssertionError("Screen indexing timed out")


def check():
    with tempfile.TemporaryDirectory(prefix="vision-workflow-") as tmp:
        os.environ["VISION_DATA_DIR"] = tmp
        from backend.main import app
        from backend.store import ROOT

        with TestClient(app, base_url="http://127.0.0.1") as client:
            endpoint = "/api/v1/videos"
            assert client.post(endpoint, params={"name": "fake.mp4"}, content=b"invalid").status_code == 422
            with patch("backend.main.MAX_BYTES", 4):
                assert client.post(endpoint, params={"name": "large.mp4"}, content=b"12345").status_code == 413
            assert client.get(endpoint).json() == []
            assert client.post("/api/v1/example", headers={"Origin": "https://elsewhere.example"}).status_code == 403
            sample = (ROOT / "example" / "the-shape-of-sound.mp4").read_bytes()
            response = client.post(endpoint, params={"name": "Audio lesson.mp4"}, content=sample)
            assert response.status_code == 201, response.text
            path = f"{endpoint}/{response.json()['id']}"
            partial = client.get(f"{path}/media", headers={"Range": "bytes=8-15"})
            assert partial.status_code == 206 and partial.content == sample[8:16]
            deadline = time.monotonic() + 420
            while time.monotonic() < deadline:
                video = client.get(path).json()
                if video["status"] in {"failed", "ready"}:
                    break
                time.sleep(0.5)
            assert video["status"] == "ready", video
            assert all(0 <= s["start_ms"] < s["end_ms"] <= video["duration_ms"] for s in video["segments"])
            print("Transcript:", video["segments"])
            result = client.post(f"{path}/search", json={"query": "What makes a note sound louder?"}).json()
            assert result["matches"] and "louder" in result["answer"].lower(), result
            assert result["matches"][0] in video["segments"]
            assert result["matches"][0]["start_ms"] > 0, result
            unrelated = client.post(f"{path}/search", json={"query": "What is the recipe for mushroom risotto?"}).json()
            assert unrelated == {"answer": None, "matches": []}, unrelated
            video = wait_for_screen(client, path)
            screen_query = {"query": "Harmonics give instruments their voice", "source": "screen"}
            hits = client.post("/api/v1/search", json={**screen_query, "video_id": video["id"]}).json()["matches"]
            assert hits and "harmonics" in hits[0]["text"].lower() and hits[0]["start_ms"] > 15000, hits
            assert client.get(f"{path}/frames/{hits[0]['start_ms']}").content.startswith(b'\xff\xd8')
            print("On-screen match:", hits[0])
            insights = client.get(f"{path}/insights").json()
            assert len(insights["chapters"]) >= 2 and insights["highlights"]
            assert all(c["evidence"] in video["segments"] for c in insights["chapters"])
            assert all(item in video["segments"] for item in insights["overview"])
            assert client.get(f"{path}/exports/json").json()["chapters"] == insights["chapters"]
            assert client.get(f"{path}/exports/vtt").text.startswith("WEBVTT\n\n1\n00:00:00.")
            assert "-->" in client.get(f"{path}/exports/srt").text
            assert client.post(f"{path}/clips", json={"start_ms": 0, "end_ms": video["duration_ms"]+1}).status_code == 422
            clip = {"start_ms": 12160, "end_ms": 17160}
            rendered = client.post(f"{path}/clips", json=clip).json()
            assert client.post(f"{path}/clips", json=clip).json() == rendered
            mp4 = Path(tmp) / "render-check.mp4"
            mp4.write_bytes(client.get(rendered["url"]).content)
            duration = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                                "-of", "csv=p=0", str(mp4)])
            assert abs(float(duration) - 5) < 0.12, duration
            silent = Path(tmp) / "slide.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-ss", "20", "-i", str(ROOT/"example"/"the-shape-of-sound.mp4"),
                            "-t", "2", "-an", "-c:v", "libx264", str(silent)], check=True)
            other = client.post(endpoint, params={"name": silent.name}, content=silent.read_bytes()).json()
            other_detail = wait_for_screen(client, f"{endpoint}/{other['id']}")
            assert other_detail["segments"] == [] and other_detail["frames"]
            global_hits = client.post("/api/v1/search", json=screen_query).json()["matches"]
            assert {hit["video_id"] for hit in global_hits} == {video["id"], other["id"]}
            print("Verified chapter citations, OCR across two recordings, subtitles and clip duration:", float(duration))
        with TestClient(app, base_url="http://127.0.0.1") as restarted:
            assert restarted.get(path).json()["segments"] == video["segments"]
        print("Passed upload, validation, transcription, retrieval, abstention, seek and persistence checks.")


if __name__ == "__main__":
    check()
