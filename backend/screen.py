import base64
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .store import data_dir, database, get_settings, upsert_job
from .vision import detect_scenes, serialize_json


def index_screen(video, media_options, embed):
    video_id = video["id"]
    directory = data_dir() / video_id
    job_id = f"{video_id}:screen"
    upsert_job(job_id, video_id, "screen_vision", "processing", "Sampling video frames", 10, increment_attempt=True)

    settings = get_settings()
    base_interval = int(settings.get("frame_interval_sec") or 4)
    interval = max(max(2, base_interval), math.ceil(video["duration_ms"] / 120_000))
    # showinfo records actual presentation timestamps, including variable frame rates.
    filters = (
        f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{interval})',"
        "scale='min(960,iw)':-2,showinfo"
    )
    with TemporaryDirectory(dir=directory) as tmp:
        tmp_path = Path(tmp)
        result = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
                *media_options, "-i", str(directory / "source"), "-map", "0:V:0", "-an",
                "-vf", filters, "-fps_mode", "vfr", "-frames:v", "120", "-q:v", "3",
                str(tmp_path / "%04d.jpg"),
            ],
            capture_output=True,
            check=True,
            timeout=420,
        )
        upsert_job(job_id, video_id, "screen_vision", "processing", "Running OCR and visual analysis", 45)
        timestamps = re.findall(rb"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*([^\s]+)", result.stderr)
        manifest = []
        for path, ts in zip(sorted(tmp_path.glob("*.jpg")), timestamps, strict=True):
            time_ms = round(float(ts) * 1000)
            if 0 <= time_ms < video["duration_ms"]:
                manifest.append({"time_ms": time_ms, "path": str(path)})

        manifest_file = tmp_path / "manifest.json"
        output_file = tmp_path / "ocr_output.json"
        manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
        subprocess.run(
            [sys.executable, "-m", "backend.worker_exec", "ocr", str(manifest_file), str(output_file)],
            check=True,
            capture_output=True,
            timeout=420,
        )
        ocr_results = json.loads(output_file.read_text(encoding="utf-8"))

        sampled_descriptors: list[tuple[int, np.ndarray]] = []
        frames = []
        for item in ocr_results:
            time_ms = int(item["time_ms"])
            hist = np.frombuffer(base64.b64decode(item["histogram_b64"]), dtype="<f4")
            sampled_descriptors.append((time_ms, hist))
            if item["keep"]:
                frames.append((time_ms, item["text"], Path(item["path"]), item, hist))

        upsert_job(job_id, video_id, "screen_vision", "processing", "Detecting scene boundaries", 75)
        scenes = detect_scenes(directory / "source", media_options, video["duration_ms"], sampled_descriptors)

        nonempty_ocr = [text for _, text, _, _, _ in frames if text]
        ocr_vectors = iter(embed(nonempty_ocr)) if nonempty_ocr else iter(())
        visual_texts = [vis["visual_summary"] for _, _, _, vis, _ in frames]
        vis_vectors = iter(embed(visual_texts)) if visual_texts else iter(())

        frame_dir = directory / "frames"
        frame_dir.mkdir(exist_ok=True)
        rows = []
        for time_ms, text, path, vis, hist in frames:
            path.replace(frame_dir / f"{time_ms}.jpg")
            ocr_vec = next(ocr_vectors).astype("<f4").tobytes() if text else None
            vis_vec = next(vis_vectors).astype("<f4").tobytes()
            hist_bytes = hist.astype("<f4").tobytes()
            rows.append((
                video_id,
                time_ms,
                text,
                ocr_vec,
                serialize_json(vis["visual_tags"]),
                vis["visual_summary"],
                serialize_json(vis["dominant_colors"]),
                vis_vec,
                hist_bytes,
                int(vis["scene_change"]),
            ))

        with database() as db:
            db.execute("DELETE FROM screen_frames WHERE video_id=?", (video_id,))
            db.executemany(
                """INSERT INTO screen_frames (
                       video_id, time_ms, text, embedding,
                       visual_tags_json, visual_summary, dominant_colors_json,
                       visual_embedding, histogram, scene_change
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
            db.execute("DELETE FROM scenes WHERE video_id=?", (video_id,))
            db.executemany(
                """INSERT INTO scenes (video_id, position, start_ms, end_ms, keyframe_ms, shot_score, label)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [
                    (video_id, s["position"], s["start_ms"], s["end_ms"], s["keyframe_ms"], s["shot_score"], s["label"])
                    for s in scenes
                ],
            )
            db.execute(
                "INSERT INTO screen_jobs (video_id, status) VALUES (?, 'ready') "
                "ON CONFLICT(video_id) DO UPDATE SET status='ready'",
                (video_id,),
            )
    upsert_job(job_id, video_id, "screen_vision", "ready", "Visual & OCR indexed", 100)
