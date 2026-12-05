import json
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

from .intelligence import get_insights_payload
from .pipeline import MEDIA_INPUT
from .store import data_dir, database, get_video


def outline(video_id):
    return get_insights_payload(video_id)


def subtitle_time(ms, separator):
    seconds, fraction = divmod(max(0, ms), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{fraction:03}"


def subtitles(segments, fmt):
    from html import escape

    separator = "." if fmt == "vtt" else ","
    blocks = ["WEBVTT\n"] if fmt == "vtt" else []
    for number, segment in enumerate(segments, 1):
        times = " --> ".join(subtitle_time(segment[key], separator) for key in ("start_ms", "end_ms"))
        text = escape(" ".join(segment["text"].split()), quote=False)
        blocks.append(f"{number}\n{times}\n{text}\n")
    return "\n".join(blocks)


def text_transcript(segments) -> str:
    lines = []
    for seg in segments:
        ts = subtitle_time(seg["start_ms"], ".")[:8]
        lines.append(f"[{ts}] {seg['text']}")
    return "\n".join(lines)


def markdown_report(video_id: str) -> str:
    video = get_video(video_id)
    if not video:
        return ""
    payload = get_insights_payload(video_id)
    intel = payload["intelligence"]
    chapters = payload["chapters"]
    analytics = payload["analytics"]

    with database() as db:
        segments = db.execute(
            "SELECT start_ms, end_ms, text FROM segments WHERE video_id=? ORDER BY position",
            (video_id,),
        ).fetchall()
        frames = db.execute(
            "SELECT time_ms, text, visual_summary FROM screen_frames WHERE video_id=? ORDER BY time_ms",
            (video_id,),
        ).fetchall()

    lines = [
        f"# VISION AI Report: {video['name']}",
        "",
        f"- **Duration**: {subtitle_time(video['duration_ms'], '.')[:8]}",
        f"- **Resolution**: {video.get('width', 0)}x{video.get('height', 0)}",
        f"- **Speech Segments**: {analytics.get('segment_count', 0)} ({analytics.get('word_count', 0)} words)",
        f"- **Indexed Frames**: {analytics.get('frame_count', 0)} | **Scenes**: {analytics.get('scene_count', 0)}",
        "",
        "## Executive Summary",
        intel.get("executive_summary") or "No summary generated.",
        "",
        "## Key Takeaways",
    ]
    for item in intel.get("takeaways", []):
        lines.append(f"- **[{subtitle_time(item['start_ms'], '.')[:8]}]** {item['text']}")

    if intel.get("action_items"):
        lines.extend(["", "## Decisions & Action Items"])
        for act in intel["action_items"]:
            lines.append(f"- **[{subtitle_time(act['start_ms'], '.')[:8]}]** {act['text']}")

    if chapters:
        lines.extend(["", "## Chapters"])
        for ch in chapters:
            lines.append(
                f"### [{subtitle_time(ch['start_ms'], '.')[:8]} - {subtitle_time(ch['end_ms'], '.')[:8]}] {ch['title']}"
            )
            if ch.get("summary"):
                lines.append(ch["summary"])
            lines.append("")

    if frames:
        lines.extend(["", "## Screen & Visual Evidence"])
        for fr in frames[:30]:
            desc = fr["text"] or fr["visual_summary"]
            lines.append(f"- **[{subtitle_time(fr['time_ms'], '.')[:8]}]** {desc}")

    if segments:
        lines.extend(["", "## Full Timestamped Transcript"])
        for seg in segments:
            lines.append(f"- **[{subtitle_time(seg['start_ms'], '.')[:8]}]** {seg['text']}")

    return "\n".join(lines).strip() + "\n"


render_slot = threading.BoundedSemaphore(1)


def _aspect_filter(aspect_ratio: str) -> str:
    if aspect_ratio == "9:16":
        return "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280"
    if aspect_ratio == "1:1":
        return "scale=720:720:force_original_aspect_ratio=increase,crop=720:720"
    return "pad=ceil(iw/2)*2:ceil(ih/2)*2"


def _write_shifted_srt(video_id: str, start_ms: int, end_ms: int, srt_path: Path) -> bool:
    with database() as db:
        rows = db.execute(
            """SELECT start_ms, end_ms, text FROM segments
               WHERE video_id=? AND end_ms > ? AND start_ms < ? ORDER BY position""",
            (video_id, start_ms, end_ms),
        ).fetchall()
    if not rows:
        return False
    shifted = []
    for r in rows:
        s = max(0, r["start_ms"] - start_ms)
        e = min(end_ms - start_ms, r["end_ms"] - start_ms)
        if e > s:
            shifted.append({"start_ms": s, "end_ms": e, "text": r["text"]})
    if not shifted:
        return False
    srt_path.write_text(subtitles(shifted, "srt"), encoding="utf-8")
    return True


def clip_filename(start: int, end: int, aspect_ratio: str = "16:9", burn_captions: bool = False) -> str:
    if aspect_ratio == "16:9" and not burn_captions:
        return f"{start}-{end}.mp4"
    ratio_tag = aspect_ratio.replace(":", "x")
    cap_tag = "-cap" if burn_captions else ""
    return f"{start}-{end}-{ratio_tag}{cap_tag}.mp4"


def render_clip(
    video_id: str,
    start: int,
    end: int,
    aspect_ratio: str = "16:9",
    burn_captions: bool = False,
    title: str = "Clip",
) -> Path:
    directory = data_dir() / video_id / "clips"
    directory.mkdir(parents=True, exist_ok=True)
    fname = clip_filename(start, end, aspect_ratio, burn_captions)
    target = directory / fname
    if target.is_file():
        return target
    if not render_slot.acquire(blocking=False):
        raise BlockingIOError("Another clip is rendering. Try again shortly.")
    uid = str(uuid4())
    temporary = directory / f"{uid}.mp4"
    srt_file = directory / f"{uid}.srt"
    try:
        vf = _aspect_filter(aspect_ratio)
        if burn_captions and _write_shifted_srt(video_id, start, end, srt_file):
            vf = f"{vf},subtitles={srt_file.name}"
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", *MEDIA_INPUT,
                "-ss", f"{start / 1000:.3f}",
                "-i", str(directory.parent / "source"),
                "-t", f"{(end - start) / 1000:.3f}",
                "-map", "0:V:0", "-map", "0:a:0?",
                "-vf", vf,
                "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-movflags", "+faststart",
                temporary.name,
            ],
            cwd=str(directory),
            capture_output=True,
            check=True,
            timeout=420,
        )
        temporary.replace(target)
        with database() as db:
            db.execute(
                """INSERT INTO clips (id, video_id, title, start_ms, end_ms, aspect_ratio, burn_captions, output_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (uid, video_id, title, start, end, aspect_ratio, int(burn_captions), fname, int(time.time())),
            )
        return target
    finally:
        temporary.unlink(missing_ok=True)
        srt_file.unlink(missing_ok=True)
        render_slot.release()


def render_reel(
    video_id: str,
    ranges: list[dict],
    title: str = "Highlight reel",
    aspect_ratio: str = "16:9",
    burn_captions: bool = False,
) -> dict:
    video = get_video(video_id)
    if not video:
        raise ValueError("Recording not found.")
    directory = data_dir() / video_id / "clips"
    directory.mkdir(parents=True, exist_ok=True)
    if not render_slot.acquire(blocking=False):
        raise BlockingIOError("Another clip or reel is rendering. Try again shortly.")

    reel_id = str(uuid4())
    fname = f"reel-{reel_id[:8]}.mp4"
    target = directory / fname
    temp_files: list[Path] = []
    concat_file = directory / f"concat-{reel_id}.txt"
    temporary = directory / f"tmp-{reel_id}.mp4"
    has_audio = bool(video.get("audio_codec"))

    try:
        vf_base = _aspect_filter(aspect_ratio)
        total_ms = 0
        for idx, item in enumerate(ranges):
            start = int(item["start_ms"])
            end = int(item["end_ms"])
            total_ms += end - start
            part = directory / f"part-{reel_id}-{idx}.mp4"
            srt_part = directory / f"part-{reel_id}-{idx}.srt"
            temp_files.extend([part, srt_part])
            vf = vf_base
            if burn_captions and _write_shifted_srt(video_id, start, end, srt_part):
                vf = f"{vf},subtitles={srt_part.name}"

            if has_audio:
                cmd = [
                    "ffmpeg", "-nostdin", "-v", "error", *MEDIA_INPUT,
                    "-ss", f"{start / 1000:.3f}",
                    "-i", str(directory.parent / "source"),
                    "-t", f"{(end - start) / 1000:.3f}",
                    "-map", "0:V:0", "-map", "0:a:0",
                    "-vf", vf,
                    "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2",
                    part.name,
                ]
            else:
                cmd = [
                    "ffmpeg", "-nostdin", "-v", "error", *MEDIA_INPUT,
                    "-ss", f"{start / 1000:.3f}",
                    "-i", str(directory.parent / "source"),
                    "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-t", f"{(end - start) / 1000:.3f}",
                    "-map", "0:V:0", "-map", "1:a:0",
                    "-vf", vf, "-shortest",
                    "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac",
                    part.name,
                ]
            subprocess.run(cmd, cwd=str(directory), capture_output=True, check=True, timeout=420)

        concat_file.write_text(
            "\n".join(f"file 'part-{reel_id}-{idx}.mp4'" for idx in range(len(ranges))),
            encoding="utf-8",
        )
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-f", "concat", "-safe", "0",
                "-i", concat_file.name, "-c", "copy", "-movflags", "+faststart", temporary.name,
            ],
            cwd=str(directory),
            capture_output=True,
            check=True,
            timeout=420,
        )
        temporary.replace(target)
        now = int(time.time())
        with database() as db:
            db.execute(
                """INSERT INTO highlight_reels (id, video_id, title, segments_json, aspect_ratio, duration_ms, output_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (reel_id, video_id, title, json.dumps(ranges), aspect_ratio, total_ms, fname, now),
            )
        return {
            "id": reel_id,
            "video_id": video_id,
            "title": title,
            "aspect_ratio": aspect_ratio,
            "duration_ms": total_ms,
            "segments": ranges,
            "url": f"/api/v1/videos/{video_id}/clips/{fname}",
        }
    finally:
        for p in temp_files:
            p.unlink(missing_ok=True)
        concat_file.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
        render_slot.release()
