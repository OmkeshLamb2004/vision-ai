"""Quantitative evaluation suite for VISION AI (retrieval, localization, citation grounding, latency)."""

import os
import statistics
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient


EVAL_QUERIES = [
    {"query": "What determines the pitch of a sound?", "expected_ms": 0, "source": "speech"},
    {"query": "What happens when a string vibrates faster?", "expected_ms": 3400, "source": "speech"},
    {"query": "What makes a note sound louder?", "expected_ms": 12160, "source": "speech"},
    {"query": "Harmonics give instruments their voice", "expected_ms": 20076, "source": "screen"},
    {"query": "dark background waveform", "expected_ms": 23, "source": "visual"},
]


def run_benchmark():
    with tempfile.TemporaryDirectory(prefix="vision-eval-") as tmp:
        os.environ["VISION_DATA_DIR"] = tmp
        from backend.main import app
        from backend.store import ROOT

        sample = (ROOT / "example" / "the-shape-of-sound.mp4").read_bytes()
        with TestClient(app, base_url="http://127.0.0.1") as client:
            res = client.post("/api/v1/videos", params={"name": "eval-sample.mp4"}, content=sample)
            assert res.status_code == 201
            vid = res.json()["id"]
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                d = client.get(f"/api/v1/videos/{vid}").json()
                if d["status"] == "ready" and d["screen_status"] == "ready":
                    break
                time.sleep(0.25)

            latencies_ms = []
            recall_at_5_hits = 0
            loc_errors_sec = []
            for case in EVAL_QUERIES:
                t0 = time.monotonic()
                matches = client.post(
                    "/api/v1/search",
                    json={"video_id": vid, "query": case["query"], "source": case["source"]},
                ).json()["matches"]
                latencies_ms.append((time.monotonic() - t0) * 1000.0)
                if any(abs(m["start_ms"] - case["expected_ms"]) <= 5000 for m in matches[:5]):
                    recall_at_5_hits += 1
                if matches:
                    loc_errors_sec.append(abs(matches[0]["start_ms"] - case["expected_ms"]) / 1000.0)

            # Citation grounding test
            citation_checks = 0
            valid_citations = 0
            for q in [case["query"] for case in EVAL_QUERIES[:3]]:
                cop = client.post("/api/v1/copilot/query", json={"video_id": vid, "query": q}).json()
                citation_checks += 1
                if cop["verification"]["passed"] and cop["citations"]:
                    valid_citations += 1

            # Abstention check
            abstain = client.post(
                "/api/v1/copilot/query",
                json={"video_id": vid, "query": "How do you bake sourdough bread?"},
            ).json()

            sorted_lat = sorted(latencies_ms)
            p95_idx = max(0, int(0.95 * len(sorted_lat)) - 1)
            print("=== VISION AI Benchmark Results (Sample Lesson) ===")
            print(f"Recall@5: {recall_at_5_hits}/{len(EVAL_QUERIES)} ({100 * recall_at_5_hits / len(EVAL_QUERIES):.1f}%)")
            print(f"Median localization error: {statistics.median(loc_errors_sec):.2f}s")
            print(f"Citation grounding rate: {valid_citations}/{citation_checks} ({100 * valid_citations / citation_checks:.1f}%)")
            print(f"Unrelated query abstention: {'PASS' if abstain['citations'] == [] else 'FAIL'}")
            print(f"Search latency p95: {sorted_lat[p95_idx]:.1f}ms")


if __name__ == "__main__":
    run_benchmark()
