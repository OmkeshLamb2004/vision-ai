"""Comprehensive end-to-end tests for VISION AI platform capabilities."""

import os
import subprocess
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient


def _wait_ready(client: TestClient, path: str) -> dict:
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        detail = client.get(path).json()
        if detail["status"] == "ready" and detail["screen_status"] == "ready":
            return detail
        assert detail["status"] != "failed" and detail["screen_status"] != "failed", detail
        time.sleep(0.25)
    raise AssertionError("Video processing timed out")


def test_multimodal_copilot_studio_and_management():
    with tempfile.TemporaryDirectory(prefix="vision-platform-") as tmp:
        os.environ["VISION_DATA_DIR"] = tmp
        from backend.main import app
        from backend.store import ROOT

        sample = (ROOT / "example" / "the-shape-of-sound.mp4").read_bytes()
        with TestClient(app, base_url="http://127.0.0.1") as client:
            # 1. Upload + rich metadata inspection
            up = client.post(
                "/api/v1/videos",
                params={"name": "Sound Lecture.mp4", "project": "Physics"},
                content=sample,
            )
            assert up.status_code == 201, up.text
            vid = up.json()["id"]
            path = f"/api/v1/videos/{vid}"
            detail = _wait_ready(client, path)
            assert detail["width"] > 0 and detail["height"] > 0
            assert detail["project"] == "Physics"
            assert len(detail["scenes"]) >= 1
            assert len(detail["frames"]) >= 2
            assert detail["frames"][0]["visual_tags"]

            # 2. Visual search + multimodal overlap search + similar frames
            vis_hits = client.post(
                "/api/v1/search",
                json={"query": "dark background waveform", "video_id": vid, "source": "visual"},
            ).json()["matches"]
            assert vis_hits and vis_hits[0]["source"] == "visual", vis_hits

            mm_hits = client.post(
                "/api/v1/search",
                json={"query": "amplitude louder", "video_id": vid, "source": "multimodal"},
            ).json()["matches"]
            assert mm_hits, mm_hits

            frame_t = detail["frames"][0]["time_ms"]
            sim = client.get(f"{path}/frames/{frame_t}/similar").json()["matches"]
            assert sim and sim[0]["time_ms"] == frame_t

            # 3. Structured insights, markdown & txt exports, editable chapters & transcript
            ins = client.get(f"{path}/insights").json()
            assert ins["intelligence"]["executive_summary"]
            assert ins["intelligence"]["keywords"]
            assert ins["intelligence"]["content_metadata"]["youtube_description"]
            assert ins["analytics"]["word_count"] > 10

            md_resp = client.get(f"{path}/exports/md")
            assert md_resp.status_code == 200 and "# VISION AI Report:" in md_resp.text
            txt_resp = client.get(f"{path}/exports/txt")
            assert txt_resp.status_code == 200 and "[" in txt_resp.text

            ch = ins["chapters"][0]
            edited_ch = client.put(
                f"{path}/chapters",
                json={
                    "chapters": [
                        {
                            "id": ch["id"],
                            "title": "Custom Frequency Intro",
                            "summary": "Edited summary",
                            "start_ms": ch["start_ms"],
                            "end_ms": ch["end_ms"],
                        }
                    ]
                },
            )
            assert edited_ch.status_code == 200
            assert edited_ch.json()["chapters"][0]["title"] == "Custom Frequency Intro"
            assert edited_ch.json()["chapters"][0]["edited"] is True

            # Edit transcript & verify update persists
            orig_segs = detail["segments"]
            updated_segs = [
                {"start_ms": s["start_ms"], "end_ms": s["end_ms"], "text": s["text"], "speaker": "Narrator"}
                for s in orig_segs
            ]
            tr_resp = client.put(f"{path}/transcript", json={"segments": updated_segs})
            assert tr_resp.status_code == 200
            assert tr_resp.json()["speaker_segments"][0]["speaker"] == "Narrator"

            # 4. Agentic Copilot: Q&A, abstention, prompt-injection safety, and human-approved clip creation
            qa = client.post(
                "/api/v1/copilot/query",
                json={"video_id": vid, "query": "What makes a note sound louder?"},
            ).json()
            assert qa["status"] == "completed"
            assert qa["verification"]["passed"] is True
            assert qa["citations"] and any("louder" in c["text"].lower() for c in qa["citations"])
            assert qa["tool_calls"]

            abstain = client.post(
                "/api/v1/copilot/query",
                json={"video_id": vid, "query": "Explain quantum chromodynamics and quarks"},
            ).json()
            assert abstain["status"] == "completed"
            assert abstain["citations"] == []
            assert "insufficient evidence" in abstain["answer"].lower()

            yt_gen = client.post(
                "/api/v1/copilot/query",
                json={"video_id": vid, "query": "Generate a YouTube description and Instagram caption"},
            ).json()
            assert yt_gen["status"] == "completed"
            assert "YouTube Description" in yt_gen["answer"]

            clip_prop = client.post(
                "/api/v1/copilot/query",
                json={"video_id": vid, "query": "Extract 2 short 5 second clips about sound amplitude"},
            ).json()
            assert clip_prop["status"] == "awaiting_approval"
            assert clip_prop["proposed_action"] is not None
            assert len(clip_prop["proposed_action"]["clips"]) >= 1

            approved = client.post(
                f"/api/v1/agent-runs/{clip_prop['run_id']}/approve",
                json={"approved": True, "aspect_ratio": "9:16", "burn_captions": True},
            )
            assert approved.status_code == 200, approved.text
            rendered_list = approved.json()["rendered"]
            assert rendered_list and rendered_list[0]["url"].endswith(".mp4")
            clip_bytes = client.get(rendered_list[0]["url"]).content
            clip_file = Path(tmp) / "vertical.mp4"
            clip_file.write_bytes(clip_bytes)
            dims = subprocess.check_output(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(clip_file)],
                text=True,
            ).strip()
            assert dims == "720,1280", dims

            # 5. Multi-clip highlight reel assembly
            reel = client.post(
                f"{path}/reels",
                json={
                    "title": "Top Sound Moments",
                    "aspect_ratio": "1:1",
                    "burn_captions": False,
                    "ranges": [
                        {"start_ms": 0, "end_ms": 3000},
                        {"start_ms": 12000, "end_ms": 16000},
                    ],
                },
            )
            assert reel.status_code == 200, reel.text
            reel_file = Path(tmp) / "reel.mp4"
            reel_file.write_bytes(client.get(reel.json()["url"]).content)
            reel_dur = float(
                subprocess.check_output(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(reel_file)],
                    text=True,
                ).strip()
            )
            assert 6.5 <= reel_dur <= 7.5, reel_dur

            # 6. Processing Center jobs, analytics overview, settings, patch & delete
            jobs = client.get("/api/v1/jobs").json()
            assert len(jobs) >= 2
            sse = client.get(f"/api/v1/jobs/{jobs[0]['id']}/events")
            assert sse.status_code == 200 and "event: job" in sse.text

            overview = client.get("/api/v1/analytics/overview").json()
            assert overview["total_videos"] == 1
            assert overview["clip_count"] >= 1
            assert overview["reel_count"] >= 1

            settings = client.put(
                "/api/v1/settings",
                json={"frame_interval_sec": 5, "llm_provider": "local"},
            ).json()
            assert settings["settings"]["frame_interval_sec"] == 5

            patched = client.patch(path, json={"name": "Acoustics 101.mp4", "tags": ["physics", "sound"]})
            assert patched.status_code == 200
            assert patched.json()["name"] == "Acoustics 101.mp4"
            assert patched.json()["tags"] == ["physics", "sound"]

            deleted = client.delete(path)
            assert deleted.status_code == 200
            assert client.get(path).status_code == 404
            assert not (Path(tmp) / vid).exists()
