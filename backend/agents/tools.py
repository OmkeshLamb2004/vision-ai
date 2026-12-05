import json
import time
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from ..intelligence import get_insights_payload, translate_segments
from ..pipeline import search_moments
from ..store import database, get_video
from ..studio import markdown_report, render_clip, render_reel, subtitles


class SearchArgs(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    video_id: str | None = None
    limit: int = Field(default=6, ge=1, le=20)


class VideoArgs(BaseModel):
    video_id: str


class SegmentRangeArgs(BaseModel):
    video_id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class SummaryArgs(BaseModel):
    video_id: str
    style: str = "executive"


class HighlightArgs(BaseModel):
    video_id: str
    topic: str | None = None
    count: int = Field(default=3, ge=1, le=5)
    target_duration_ms: int = Field(default=15_000, ge=1000, le=120_000)


class SubtitleArgs(BaseModel):
    video_id: str
    fmt: str = "srt"
    target_language: str | None = None


class CreateClipArgs(BaseModel):
    video_id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    aspect_ratio: str = "16:9"
    burn_captions: bool = False
    title: str = "Copilot clip"


class ContentArgs(BaseModel):
    video_id: str
    platform: str = "all"


class ExportArgs(BaseModel):
    video_id: str
    fmt: str = "md"


def _require_valid_video(video_id: str | None) -> dict | None:
    if not video_id:
        return None
    UUID(video_id)
    video = get_video(video_id)
    if not video:
        raise ValueError("Video not found.")
    return video


def _record_tool_call(run_id: str, tool: str, arguments: dict, result: Any, status: str, duration_ms: int) -> dict:
    call_id = str(uuid4())
    now = int(time.time())
    with database() as db:
        db.execute(
            """INSERT INTO tool_calls (id, agent_run_id, tool, arguments_json, result_json, status, duration_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                call_id,
                run_id,
                tool,
                json.dumps(arguments, ensure_ascii=False),
                json.dumps(result, ensure_ascii=False),
                status,
                duration_ms,
                now,
            ),
        )
    return {
        "id": call_id,
        "tool": tool,
        "arguments": arguments,
        "status": status,
        "duration_ms": duration_ms,
        "result_count": len(result) if isinstance(result, list) else (1 if result else 0),
    }


def invoke_tool(run_id: str, name: str, raw_args: dict[str, Any]) -> tuple[Any, dict]:
    started = time.monotonic()
    try:
        if name == "search_transcript":
            args = SearchArgs(**raw_args)
            _require_valid_video(args.video_id)
            res = search_moments(args.query, args.video_id, "speech")[:args.limit]
        elif name == "search_screen_text":
            args = SearchArgs(**raw_args)
            _require_valid_video(args.video_id)
            res = search_moments(args.query, args.video_id, "screen")[:args.limit]
        elif name == "search_visuals":
            args = SearchArgs(**raw_args)
            _require_valid_video(args.video_id)
            res = search_moments(args.query, args.video_id, "visual")[:args.limit]
        elif name == "search_multimodal":
            args = SearchArgs(**raw_args)
            _require_valid_video(args.video_id)
            res = search_moments(args.query, args.video_id, "multimodal")[:args.limit]
        elif name == "get_video_metadata":
            args = VideoArgs(**raw_args)
            video = _require_valid_video(args.video_id)
            res = {
                "id": video["id"],
                "name": video["name"],
                "duration_ms": video["duration_ms"],
                "width": video.get("width", 0),
                "height": video.get("height", 0),
                "fps": video.get("fps", 0),
                "language": video.get("language", "en"),
                "status": video["status"],
            }
        elif name == "get_video_segment":
            args = SegmentRangeArgs(**raw_args)
            video = _require_valid_video(args.video_id)
            if args.end_ms <= args.start_ms or args.end_ms > video["duration_ms"]:
                raise ValueError("Requested segment is outside video bounds.")
            with database() as db:
                segs = [
                    dict(r)
                    for r in db.execute(
                        """SELECT start_ms, end_ms, text FROM segments
                           WHERE video_id=? AND end_ms >= ? AND start_ms <= ? ORDER BY position""",
                        (args.video_id, args.start_ms, args.end_ms),
                    ).fetchall()
                ]
                frames = [
                    dict(r)
                    for r in db.execute(
                        """SELECT time_ms, text, visual_summary FROM screen_frames
                           WHERE video_id=? AND time_ms BETWEEN ? AND ? ORDER BY time_ms""",
                        (args.video_id, args.start_ms, args.end_ms),
                    ).fetchall()
                ]
            res = {"segments": segs, "frames": frames}
        elif name == "generate_summary":
            args = SummaryArgs(**raw_args)
            _require_valid_video(args.video_id)
            payload = get_insights_payload(args.video_id)
            res = {
                "executive_summary": payload["intelligence"]["executive_summary"],
                "detailed_summary": payload["intelligence"]["detailed_summary"],
                "chapters": payload["chapters"],
                "takeaways": payload["intelligence"]["takeaways"],
                "action_items": payload["intelligence"]["action_items"],
            }
        elif name == "find_highlights":
            args = HighlightArgs(**raw_args)
            video = _require_valid_video(args.video_id)
            if args.topic:
                matches = search_moments(args.topic, args.video_id, "multimodal")
                candidates = []
                seen = set()
                for m in matches:
                    s = max(0, m["start_ms"] - 2000)
                    e = min(video["duration_ms"], max(s + args.target_duration_ms, m["end_ms"] + 2000))
                    e = min(video["duration_ms"], s + min(args.target_duration_ms, 120_000))
                    if e - s < 1000:
                        e = min(video["duration_ms"], s + min(video["duration_ms"] - s, 5000))
                    bucket = s // 3000
                    if e > s and bucket not in seen:
                        seen.add(bucket)
                        candidates.append({
                            "start_ms": s,
                            "end_ms": e,
                            "score": m.get("score", 0.5),
                            "reason": "Editorial relevance match for requested topic",
                            "evidence": {
                                "start_ms": m["start_ms"],
                                "end_ms": m["end_ms"],
                                "text": m["text"],
                            },
                        })
                    if len(candidates) >= args.count:
                        break
                res = candidates
            else:
                res = get_insights_payload(args.video_id)["highlights"][:args.count]
        elif name == "generate_subtitles":
            args = SubtitleArgs(**raw_args)
            _require_valid_video(args.video_id)
            if args.target_language and args.target_language.lower() not in ("en", "english"):
                tr = translate_segments(args.video_id, args.target_language)
                res = {
                    "language": tr["language"],
                    "provider_required": tr["provider_required"],
                    "message": tr.get("message", ""),
                    "subtitle_text": subtitles(tr["segments"], "vtt" if args.fmt == "vtt" else "srt"),
                }
            else:
                with database() as db:
                    segs = [
                        dict(r)
                        for r in db.execute(
                            "SELECT start_ms, end_ms, text FROM segments WHERE video_id=? ORDER BY position",
                            (args.video_id,),
                        ).fetchall()
                    ]
                res = {
                    "language": "en",
                    "provider_required": False,
                    "subtitle_text": subtitles(segs, "vtt" if args.fmt == "vtt" else "srt"),
                }
        elif name == "create_clip":
            args = CreateClipArgs(**raw_args)
            video = _require_valid_video(args.video_id)
            if not (0 <= args.start_ms < args.end_ms <= video["duration_ms"] and 100 <= args.end_ms - args.start_ms <= 120_000):
                raise ValueError("Clip must span 0.1 to 120 seconds within recording bounds.")
            path = render_clip(
                args.video_id,
                args.start_ms,
                args.end_ms,
                aspect_ratio=args.aspect_ratio,
                burn_captions=args.burn_captions,
                title=args.title,
            )
            res = {
                "start_ms": args.start_ms,
                "end_ms": args.end_ms,
                "aspect_ratio": args.aspect_ratio,
                "url": f"/api/v1/videos/{args.video_id}/clips/{path.name}",
            }
        elif name == "generate_content":
            args = ContentArgs(**raw_args)
            _require_valid_video(args.video_id)
            payload = get_insights_payload(args.video_id)
            res = payload["intelligence"]["content_metadata"]
        elif name == "export_report":
            args = ExportArgs(**raw_args)
            _require_valid_video(args.video_id)
            res = {
                "format": "md",
                "url": f"/api/v1/videos/{args.video_id}/exports/md",
                "preview": markdown_report(args.video_id)[:1200],
            }
        else:
            raise ValueError(f"Unknown tool: {name}")

        elapsed = int((time.monotonic() - started) * 1000)
        log = _record_tool_call(run_id, name, raw_args, res, "ok", elapsed)
        return res, log
    except Exception as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        log = _record_tool_call(run_id, name, raw_args, {"error": str(exc)}, "error", elapsed)
        raise


def execute_approved_clips(run_id: str, video_id: str, clips: list[dict], aspect_ratio: str = "16:9", burn_captions: bool = False) -> list[dict]:
    rendered = []
    for idx, clip in enumerate(clips):
        res, _ = invoke_tool(
            run_id,
            "create_clip",
            {
                "video_id": video_id,
                "start_ms": int(clip["start_ms"]),
                "end_ms": int(clip["end_ms"]),
                "aspect_ratio": aspect_ratio,
                "burn_captions": burn_captions,
                "title": clip.get("caption") or f"Copilot clip {idx + 1}",
            },
        )
        rendered.append(res)
    return rendered


def execute_approved_reel(run_id: str, video_id: str, clips: list[dict], aspect_ratio: str = "16:9", burn_captions: bool = False) -> dict:
    started = time.monotonic()
    ranges = [{"start_ms": int(c["start_ms"]), "end_ms": int(c["end_ms"])} for c in clips]
    res = render_reel(video_id, ranges, title="Copilot highlight reel", aspect_ratio=aspect_ratio, burn_captions=burn_captions)
    elapsed = int((time.monotonic() - started) * 1000)
    _record_tool_call(run_id, "create_highlight_reel", {"video_id": video_id, "ranges": ranges}, res, "ok", elapsed)
    return res
