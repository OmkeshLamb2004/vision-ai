import json
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np


COLOR_PROBES = [
    ("red", (0, 255), (0, 14), 70, 50),
    ("red", (165, 180), (165, 180), 70, 50),
    ("orange", (14, 24), (14, 24), 80, 60),
    ("yellow", (24, 36), (24, 36), 75, 70),
    ("green", (36, 85), (36, 85), 45, 40),
    ("teal", (80, 102), (80, 102), 45, 40),
    ("blue", (102, 132), (102, 132), 50, 40),
    ("purple", (132, 165), (132, 165), 45, 40),
]


def _classify_colors(hsv: np.ndarray) -> list[str]:
    h = hsv[:, :, 0]
    s = hsv[:, :, 1]
    v = hsv[:, :, 2]
    total = float(h.size) or 1.0
    found: list[tuple[float, str]] = []

    dark_ratio = float(np.mean(v < 58))
    bright_ratio = float(np.mean((v > 205) & (s < 45)))
    if dark_ratio >= 0.35:
        found.append((dark_ratio, "dark"))
    if bright_ratio >= 0.25:
        found.append((bright_ratio, "bright"))

    seen: dict[str, float] = {}
    for name, (lo, hi), _, min_s, min_v in COLOR_PROBES:
        mask = (h >= lo) & (h <= hi) & (s >= min_s) & (v >= min_v)
        ratio = float(np.mean(mask))
        if ratio >= 0.04:
            seen[name] = seen.get(name, 0.0) + ratio
    for name, ratio in seen.items():
        found.append((ratio, name))

    found.sort(key=lambda item: -item[0])
    return [name for _, name in found[:4]] or ["neutral"]


def analyze_frame(image_path: str | Path, ocr_text: str = "") -> dict:
    """Extract deterministic visual descriptors, color tags, layout cues, and feature histogram."""
    img = cv2.imread(str(image_path))
    if img is None:
        return {
            "dominant_colors": [],
            "visual_tags": [],
            "visual_summary": ocr_text.strip(),
            "histogram": np.zeros(64, dtype="<f4"),
        }

    small = cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    colors = _classify_colors(hsv)

    # Compact 64-dim visual descriptor: 32 Hue-Sat bins + 16 Value bins + 16 spatial edge quadrants
    hs_hist = cv2.calcHist([hsv], [0, 1], None, [8, 4], [0, 180, 0, 256]).flatten()
    v_hist = cv2.calcHist([hsv], [2], None, [16], [0, 256]).flatten()
    edges = cv2.Canny(gray, 60, 150)
    grid_edges = []
    gh, gw = edges.shape
    for r in range(4):
        for c in range(4):
            patch = edges[r * gh // 4:(r + 1) * gh // 4, c * gw // 4:(c + 1) * gw // 4]
            grid_edges.append(float(np.mean(patch > 0)))
    descriptor = np.concatenate([
        hs_hist / (np.linalg.norm(hs_hist) + 1e-6),
        v_hist / (np.linalg.norm(v_hist) + 1e-6),
        np.array(grid_edges, dtype=np.float32) / (np.linalg.norm(grid_edges) + 1e-6),
    ]).astype("<f4")
    norm = float(np.linalg.norm(descriptor))
    if norm > 0:
        descriptor = descriptor / norm

    # Structural & layout heuristics
    tags: list[str] = []
    mean_v = float(np.mean(gray))
    edge_density = float(np.mean(edges > 0))
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    tags.append("dark background" if mean_v < 95 else "light background")
    for color in colors:
        if color not in ("dark", "bright", "neutral"):
            tags.append(color)

    if ocr_text.strip():
        tags.append("text on screen")
        if len(ocr_text.splitlines()) >= 2:
            tags.append("presentation slide")
    if 0.04 <= edge_density <= 0.28 and lap_var > 80:
        # Check periodic curves / grid / chart lines
        sobel_x = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
        sobel_y = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
        if float(np.mean(sobel_y > 40)) > 0.06 and float(np.mean(sobel_x > 40)) > 0.05:
            tags.append("chart or waveform")
        elif ocr_text.strip():
            tags.append("diagram or graphic")
    if edge_density < 0.03:
        tags.append("minimal title card")

    # Deduplicate while preserving order
    dedup_tags = list(dict.fromkeys(tags))
    clean_ocr = " ".join(ocr_text.split())
    summary_parts = [
        f"Visual scene with {', '.join(dedup_tags[:5])}",
        f"dominant colors: {', '.join(colors)}",
    ]
    if clean_ocr:
        summary_parts.append(f"on-screen text: {clean_ocr}")

    return {
        "dominant_colors": colors,
        "visual_tags": dedup_tags,
        "visual_summary": "; ".join(summary_parts),
        "histogram": descriptor,
    }


def detect_scenes(
    video_path: str | Path,
    media_options: list[str],
    duration_ms: int,
    sampled_frames: list[tuple[int, np.ndarray]] | None = None,
) -> list[dict]:
    """Detect visual scene boundaries using FFmpeg scene-change filter with histogram fallback."""
    cuts_ms: list[int] = [0]
    cut_scores: dict[int, float] = {0: 1.0}

    try:
        result = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
                *media_options, "-i", str(video_path), "-map", "0:V:0", "-an",
                "-vf", "scale=320:-2,select='gt(scene,0.22)',showinfo",
                "-f", "null", "-",
            ],
            capture_output=True,
            timeout=180,
        )
        matches = re.findall(rb"\bpts_time:\s*([0-9]+(?:\.[0-9]+)?)", result.stderr)
        for raw in matches:
            ms = round(float(raw) * 1000)
            if 500 <= ms <= max(500, duration_ms - 500):
                if not cuts_ms or ms - cuts_ms[-1] >= 1200:
                    cuts_ms.append(ms)
                    cut_scores[ms] = 0.85
    except (subprocess.SubprocessError, OSError):
        pass

    # Fallback / supplement using sampled frame descriptors if FFmpeg found no interior cuts
    if len(cuts_ms) == 1 and sampled_frames and len(sampled_frames) >= 2:
        prev_ms, prev_vec = sampled_frames[0]
        for time_ms, vec in sampled_frames[1:]:
            sim = float(np.dot(prev_vec, vec))
            if sim < 0.88 and time_ms - cuts_ms[-1] >= 1500 and time_ms < duration_ms - 500:
                cuts_ms.append(time_ms)
                cut_scores[time_ms] = round(1.0 - sim, 3)
            prev_ms, prev_vec = time_ms, vec

    cuts_ms.append(max(1, duration_ms))
    scenes = []
    for idx, (start_ms, end_ms) in enumerate(zip(cuts_ms, cuts_ms[1:])):
        if end_ms <= start_ms:
            continue
        keyframe_ms = start_ms + (end_ms - start_ms) // 3
        if sampled_frames:
            in_range = [t for t, _ in sampled_frames if start_ms <= t <= end_ms]
            if in_range:
                keyframe_ms = in_range[0]
        scenes.append({
            "position": idx,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "keyframe_ms": keyframe_ms,
            "shot_score": cut_scores.get(start_ms, 0.5),
            "label": f"Scene {idx + 1}",
        })
    return scenes


def serialize_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)
