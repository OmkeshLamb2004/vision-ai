import asyncio
import json
import re
import shutil
import subprocess
import threading
import time
from collections import Counter
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agents import approve_agent_run, run_copilot
from .intelligence import build_video_intelligence, translate_segments
from .llm import llm_status
from .upgrade import recover_recordings
from .pipeline import (
    InvalidVideo,
    Worker,
    embed,
    inspect_video_metadata,
    search,
    search_moments,
    search_similar_frames,
)
from .store import (
    ROOT,
    data_dir,
    database,
    get_settings,
    get_video,
    initialize,
    update_settings,
    upsert_job,
)
from .studio import (
    markdown_report,
    outline,
    render_clip,
    render_reel,
    subtitles,
    text_transcript,
)


MAX_BYTES = 1_000_000_000
EXAMPLE_ID = "05fd989f-f113-46c2-b0e4-88f40b8e3479"
example_lock = threading.Lock()
CLIP_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+\.mp4$")


@asynccontextmanager
async def lifespan(app):
    initialize()
    await run_in_threadpool(recover_recordings)
    worker = Worker()
    app.state.worker = worker
    worker.thread.start()
    try:
        yield
    finally:
        await run_in_threadpool(worker.stop)


app = FastAPI(title="Vision AI", version="0.2.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def local_requests(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "Open the local workspace to perform this action."}, status_code=403)
    return await call_next(request)


def require_video(video_id):
    video = get_video(str(video_id))
    if video is None:
        raise HTTPException(404, "Recording not found.")
    return video


def register(video_id, name, project="Default"):
    source = data_dir() / video_id / "source"
    try:
        duration, mime, _, meta = inspect_video_metadata(source)
    except InvalidVideo as exc:
        raise HTTPException(422, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(503, "Install FFmpeg and put ffprobe on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(422, "Reading this recording took too long.") from exc

    now = int(time.time())
    with database() as db:
        db.execute(
            """INSERT INTO videos (
                   id, name, mime, duration_ms, created_at,
                   project, size_bytes, width, height, fps, video_codec, audio_codec, progress
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
            (
                video_id,
                name,
                mime,
                duration,
                now,
                project,
                meta["size_bytes"],
                meta["width"],
                meta["height"],
                meta["fps"],
                meta["video_codec"],
                meta["audio_codec"],
            ),
        )
    upsert_job(f"{video_id}:transcribe", video_id, "transcription", "queued", "Queued", 0)
    app.state.worker.wake.set()
    return require_video(video_id)


@app.get("/api/v1/videos")
def library():
    with database() as db:
        rows = db.execute("""SELECT v.*, (SELECT MIN(time_ms) FROM screen_frames WHERE video_id=v.id)
                             AS preview_ms FROM videos v ORDER BY v.created_at DESC, v.rowid DESC""").fetchall()
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["tags"] = json.loads(item.get("tags_json") or "[]")
        except json.JSONDecodeError:
            item["tags"] = []
        items.append(item)
    return items


@app.post("/api/v1/videos", status_code=201)
async def upload(
    request: Request,
    name: str = Query(min_length=1, max_length=250),
    project: str = Query(default="Default", max_length=80),
):
    video_id = str(uuid4())
    directory = data_dir() / video_id
    directory.mkdir(parents=True, exist_ok=True)
    try:
        size = 0
        with (directory / "source").open("wb") as target:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise HTTPException(413, "Choose a recording smaller than 1 GB.")
                target.write(chunk)
        return await run_in_threadpool(
            register,
            video_id,
            name.strip() or "Untitled recording",
            project.strip() or "Default",
        )
    finally:
        if get_video(video_id) is None:
            shutil.rmtree(directory, ignore_errors=True)


@app.get("/api/v1/example/cover")
def cover():
    return FileResponse(ROOT / "example" / "cover.webp", media_type="image/webp")


@app.post("/api/v1/example")
def open_example():
    with example_lock:
        existing = get_video(EXAMPLE_ID)
        if existing:
            return existing
        directory = data_dir() / EXAMPLE_ID
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "example" / "the-shape-of-sound.mp4", directory / "source")
        return register(EXAMPLE_ID, "The shape of sound.mp4", project="Demo")


class VideoPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=250)
    project: str | None = Field(default=None, min_length=1, max_length=80)
    tags: list[str] | None = Field(default=None, max_length=20)


@app.patch("/api/v1/videos/{video_id}")
def update_video_meta(video_id: UUID, body: VideoPatch):
    name = body.name.strip() if body.name is not None else None
    project = body.project.strip() if body.project is not None else None
    if name == "" or project == "":
        raise HTTPException(422, "Enter a recording name and a project name.")
    tags = None
    if body.tags is not None:
        tags = json.dumps(list(dict.fromkeys(t.strip() for t in body.tags if t.strip())), ensure_ascii=False)
    with database() as db:
        db.execute(
            """UPDATE videos SET name=COALESCE(?,name), project=COALESCE(?,project),
               tags_json=COALESCE(?,tags_json) WHERE id=?""",
            (name, project, tags, str(video_id)),
        )
    return require_video(video_id)


@app.delete("/api/v1/videos/{video_id}")
def delete_video(video_id: UUID):
    require_video(video_id)
    vid = str(video_id)
    with database() as db:
        # Early versions created these foreign keys without ON DELETE CASCADE.
        db.execute("DELETE FROM screen_frames WHERE video_id=?", (vid,))
        db.execute("DELETE FROM screen_jobs WHERE video_id=?", (vid,))
        db.execute("DELETE FROM segments WHERE video_id=?", (vid,))
        db.execute("DELETE FROM videos WHERE id=?", (vid,))
    shutil.rmtree(data_dir() / vid, ignore_errors=True)
    return {"deleted": True, "id": vid}


@app.get("/api/v1/videos/{video_id}")
def detail(video_id: UUID):
    video = require_video(video_id)
    vid = str(video_id)
    with database() as db:
        raw_segments = db.execute(
            """SELECT start_ms, end_ms, text, speaker FROM segments
               WHERE video_id=? ORDER BY position""",
            (vid,),
        ).fetchall()
        screen_job = db.execute("SELECT status FROM screen_jobs WHERE video_id=?", (vid,)).fetchone()
        raw_frames = db.execute(
            """SELECT time_ms, text, visual_tags_json, visual_summary, dominant_colors_json, scene_change
               FROM screen_frames WHERE video_id=? ORDER BY time_ms""",
            (vid,),
        ).fetchall()
        scenes = db.execute(
            """SELECT position, start_ms, end_ms, keyframe_ms, shot_score, label
               FROM scenes WHERE video_id=? ORDER BY position""",
            (vid,),
        ).fetchall()
        clips = db.execute(
            """SELECT id, title, start_ms, end_ms, aspect_ratio, burn_captions, output_key, created_at
               FROM clips WHERE video_id=? ORDER BY created_at DESC""",
            (vid,),
        ).fetchall()
        reels = db.execute(
            """SELECT id, title, segments_json, aspect_ratio, duration_ms, output_key, created_at
               FROM highlight_reels WHERE video_id=? ORDER BY created_at DESC""",
            (vid,),
        ).fetchall()

    segments = [{"start_ms": s["start_ms"], "end_ms": s["end_ms"], "text": s["text"]} for s in raw_segments]
    speaker_segments = [dict(s) for s in raw_segments]
    frames = []
    for f in raw_frames:
        frames.append({
            "time_ms": f["time_ms"],
            "text": f["text"],
            "visual_summary": f["visual_summary"],
            "visual_tags": json.loads(f["visual_tags_json"] or "[]"),
            "dominant_colors": json.loads(f["dominant_colors_json"] or "[]"),
            "scene_change": bool(f["scene_change"]),
        })

    return {
        **video,
        "segments": segments,
        "speaker_segments": speaker_segments,
        "screen_status": screen_job["status"] if screen_job else "queued",
        "frames": frames,
        "scenes": [dict(s) for s in scenes],
        "clips": [
            {**dict(c), "url": f"/api/v1/videos/{vid}/clips/{c['output_key']}"}
            for c in clips
        ],
        "reels": [
            {
                **dict(r),
                "segments": json.loads(r["segments_json"] or "[]"),
                "url": f"/api/v1/videos/{vid}/clips/{r['output_key']}",
            }
            for r in reels
        ],
    }


@app.get("/api/v1/videos/{video_id}/frames/{time_ms}")
def frame(video_id: UUID, time_ms: int):
    require_video(video_id)
    with database() as db:
        row = db.execute(
            "SELECT 1 FROM screen_frames WHERE video_id=? AND time_ms=?",
            (str(video_id), time_ms),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Frame not found.")
    return FileResponse(data_dir() / str(video_id) / "frames" / f"{time_ms}.jpg", media_type="image/jpeg")


@app.get("/api/v1/videos/{video_id}/frames/{time_ms}/similar")
def similar_frames(video_id: UUID, time_ms: int):
    require_video(video_id)
    return {"matches": search_similar_frames(str(video_id), time_ms)}


@app.post("/api/v1/videos/{video_id}/screen/retry")
def retry_screen(video_id: UUID):
    require_video(video_id)
    vid = str(video_id)
    with database() as db:
        count = db.execute(
            "DELETE FROM screen_jobs WHERE video_id=? AND status='failed'",
            (vid,),
        ).rowcount
    if not count:
        raise HTTPException(409, "Only failed screen indexes can be retried.")
    upsert_job(f"{vid}:screen", vid, "screen_vision", "queued", "Queued", 0)
    app.state.worker.wake.set()
    return {"status": "queued"}


@app.get("/api/v1/videos/{video_id}/media")
def media(video_id: UUID):
    video = require_video(video_id)
    return FileResponse(data_dir() / str(video_id) / "source", media_type=video["mime"])


@app.post("/api/v1/videos/{video_id}/retry")
def retry(video_id: UUID):
    require_video(video_id)
    vid = str(video_id)
    with database() as db:
        count = db.execute(
            """UPDATE videos SET status='queued', stage='Queued', progress=0, error=NULL
               WHERE id=? AND status='failed'""",
            (vid,),
        ).rowcount
    if not count:
        raise HTTPException(409, "Only failed recordings can be retried.")
    upsert_job(f"{vid}:transcribe", vid, "transcription", "queued", "Queued", 0)
    app.state.worker.wake.set()
    return require_video(video_id)


class Question(BaseModel):
    query: str = Field(min_length=1, max_length=500)


class MomentQuery(Question):
    video_id: UUID | None = None
    source: Literal["all", "speech", "screen", "visual", "multimodal"] = "all"


@app.post("/api/v1/search")
def find_moments(body: MomentQuery):
    query = body.query.strip()
    if not query:
        raise HTTPException(422, "Enter a phrase to search for.")
    if body.video_id:
        require_video(body.video_id)
    return {"matches": search_moments(query, str(body.video_id) if body.video_id else None, body.source)}


@app.post("/api/v1/videos/{video_id}/search")
def ask(video_id: UUID, question: Question):
    video = require_video(video_id)
    if video["status"] != "ready":
        raise HTTPException(409, "The transcript is still being prepared.")
    query = question.query.strip()
    if not query:
        raise HTTPException(422, "Enter a question or phrase.")
    matches = search(str(video_id), query)
    return {"answer": matches[0]["text"] if matches else None, "matches": matches}


@app.get("/api/v1/videos/{video_id}/insights")
def insights(video_id: UUID):
    if require_video(video_id)["status"] != "ready":
        raise HTTPException(409, "The transcript is still being prepared.")
    return outline(str(video_id))


@app.post("/api/v1/videos/{video_id}/intelligence/refresh")
def refresh_intelligence(video_id: UUID):
    if require_video(video_id)["status"] != "ready":
        raise HTTPException(409, "The transcript is still being prepared.")
    build_video_intelligence(str(video_id), force=True)
    return outline(str(video_id))


class ChapterItem(BaseModel):
    id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=2000)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class ChaptersUpdate(BaseModel):
    chapters: list[ChapterItem] = Field(min_length=1, max_length=50)


@app.put("/api/v1/videos/{video_id}/chapters")
def update_chapters(video_id: UUID, body: ChaptersUpdate):
    video = require_video(video_id)
    vid = str(video_id)
    dur = video["duration_ms"]
    with database() as db:
        segs = db.execute(
            "SELECT start_ms, end_ms, text FROM segments WHERE video_id=? ORDER BY position",
            (vid,),
        ).fetchall()
        db.execute("DELETE FROM chapters WHERE video_id=?", (vid,))
        for idx, ch in enumerate(body.chapters):
            if ch.start_ms >= ch.end_ms or ch.end_ms > dur:
                raise HTTPException(422, "Chapter range must lie within the video duration.")
            ev = next(
                (s for s in segs if s["end_ms"] >= ch.start_ms and s["start_ms"] <= ch.end_ms),
                segs[0] if segs else {"start_ms": ch.start_ms, "end_ms": ch.end_ms, "text": ch.title},
            )
            db.execute(
                """INSERT INTO chapters (
                       id, video_id, position, start_ms, end_ms, title, summary,
                       evidence_start_ms, evidence_end_ms, evidence_text, edited
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                (
                    ch.id or str(uuid4()),
                    vid,
                    idx,
                    ch.start_ms,
                    ch.end_ms,
                    ch.title.strip(),
                    ch.summary.strip(),
                    ev["start_ms"],
                    ev["end_ms"],
                    ev["text"],
                ),
            )
    return outline(vid)


class TranscriptSegmentEdit(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)
    speaker: str = Field(default="Speaker 1", max_length=60)


class TranscriptUpdate(BaseModel):
    segments: list[TranscriptSegmentEdit] = Field(min_length=1, max_length=5000)


@app.put("/api/v1/videos/{video_id}/transcript")
def update_transcript(video_id: UUID, body: TranscriptUpdate):
    video = require_video(video_id)
    vid = str(video_id)
    dur = video["duration_ms"]
    for s in body.segments:
        if s.start_ms >= s.end_ms or s.end_ms > dur:
            raise HTTPException(422, "Transcript timestamps must lie within video bounds.")
    vectors = embed([s.text.strip() for s in body.segments])
    with database() as db:
        db.execute("DELETE FROM segments WHERE video_id=?", (vid,))
        db.executemany(
            "INSERT INTO segments (video_id, position, start_ms, end_ms, text, embedding, speaker) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (vid, idx, s.start_ms, s.end_ms, s.text.strip(), vec.astype("<f4").tobytes(), s.speaker.strip() or "Speaker 1")
                for idx, (s, vec) in enumerate(zip(body.segments, vectors, strict=True))
            ],
        )
    return detail(video_id)


class TranslateRequest(BaseModel):
    language: str = Field(min_length=2, max_length=60, pattern=r"\S")


@app.post("/api/v1/videos/{video_id}/translate")
def translate_video(video_id: UUID, body: TranslateRequest):
    if require_video(video_id)["status"] != "ready":
        raise HTTPException(409, "The transcript is still being prepared.")
    result = translate_segments(str(video_id), body.language.strip())
    files = {}
    if result["segments"] and not result["provider_required"]:
        files = {fmt: subtitles(result["segments"], fmt) for fmt in ("srt", "vtt")}
    return {**result, "subtitle_files": files}


@app.get("/api/v1/videos/{video_id}/exports/{fmt}")
def export(video_id: UUID, fmt: Literal["vtt", "srt", "json", "txt", "md"]):
    video = detail(video_id)
    if video["status"] != "ready":
        raise HTTPException(409, "The transcript is still being prepared.")
    headers = {"Content-Disposition": f'attachment; filename="vision-{video_id}.{fmt}"'}
    if fmt == "json":
        return JSONResponse({**video, **outline(str(video_id))}, headers=headers)
    if fmt == "txt":
        return Response(text_transcript(video["segments"]), headers=headers, media_type="text/plain; charset=utf-8")
    if fmt == "md":
        return Response(markdown_report(str(video_id)), headers=headers, media_type="text/markdown; charset=utf-8")
    return Response(
        subtitles(video["segments"], fmt),
        headers=headers,
        media_type="text/vtt" if fmt == "vtt" else "application/x-subrip",
    )


class ClipRange(BaseModel):
    start_ms: int = Field(ge=0, strict=True)
    end_ms: int = Field(gt=0, strict=True)
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    burn_captions: bool = False
    title: str = Field(default="Clip", max_length=120)


@app.post("/api/v1/videos/{video_id}/clips")
def create_clip(video_id: UUID, selection: ClipRange):
    video = require_video(video_id)
    start, end = selection.start_ms, selection.end_ms
    if not (start < end <= video["duration_ms"] and 100 <= end - start <= 120_000):
        raise HTTPException(422, "Select 0.1 to 120 seconds within the recording.")
    try:
        path = render_clip(
            str(video_id),
            start,
            end,
            aspect_ratio=selection.aspect_ratio,
            burn_captions=selection.burn_captions,
            title=selection.title,
        )
    except BlockingIOError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, "FFmpeg could not render the selection.") from exc
    return {
        "start_ms": start,
        "end_ms": end,
        "aspect_ratio": selection.aspect_ratio,
        "burn_captions": selection.burn_captions,
        "url": f"/api/v1/videos/{video_id}/clips/{path.name}",
    }


class ReelRange(BaseModel):
    start_ms: int = Field(ge=0, strict=True)
    end_ms: int = Field(gt=0, strict=True)


class ReelRequest(BaseModel):
    title: str = Field(default="Highlight reel", min_length=1, max_length=120)
    ranges: list[ReelRange] = Field(min_length=1, max_length=10)
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    burn_captions: bool = False


@app.post("/api/v1/videos/{video_id}/reels")
def create_reel(video_id: UUID, body: ReelRequest):
    video = require_video(video_id)
    total = 0
    clean_ranges = []
    for r in body.ranges:
        if not (r.start_ms < r.end_ms <= video["duration_ms"] and 100 <= r.end_ms - r.start_ms <= 120_000):
            raise HTTPException(422, "Each reel segment must span 0.1 to 120 seconds within the recording.")
        total += r.end_ms - r.start_ms
        clean_ranges.append({"start_ms": r.start_ms, "end_ms": r.end_ms})
    if total > 300_000:
        raise HTTPException(422, "Total highlight reel duration cannot exceed 5 minutes.")
    try:
        return render_reel(
            str(video_id),
            clean_ranges,
            title=body.title.strip(),
            aspect_ratio=body.aspect_ratio,
            burn_captions=body.burn_captions,
        )
    except BlockingIOError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, "FFmpeg could not render the highlight reel.") from exc


@app.get("/api/v1/videos/{video_id}/clips/{filename}")
def download_clip(video_id: UUID, filename: str):
    require_video(video_id)
    if not CLIP_NAME_RE.match(filename):
        raise HTTPException(404, "Clip not found.")
    path = (data_dir() / str(video_id) / "clips" / filename).resolve()
    clips_root = (data_dir() / str(video_id) / "clips").resolve()
    if clips_root not in path.parents or not path.is_file():
        raise HTTPException(404, "Clip not found.")
    return FileResponse(path, filename=path.name, media_type="video/mp4")


# ---------------- Processing Center & SSE ----------------

@app.get("/api/v1/jobs")
def list_jobs():
    with database() as db:
        rows = db.execute(
            """SELECT j.*, v.name AS video_name FROM jobs j
               JOIN videos v ON v.id=j.video_id
               ORDER BY j.updated_at DESC, j.created_at DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/v1/jobs/{job_id}")
def get_job(job_id: str):
    with database() as db:
        row = db.execute(
            """SELECT j.*, v.name AS video_name FROM jobs j
               JOIN videos v ON v.id=j.video_id WHERE j.id=?""",
            (job_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Job not found.")
    return dict(row)


@app.get("/api/v1/jobs/{job_id}/events")
async def stream_job_events(job_id: str):
    async def event_stream():
        last_payload = None
        for _ in range(120):
            with database() as db:
                row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                yield f"event: error\ndata: {json.dumps({'detail': 'Job not found.'})}\n\n"
                return
            payload = dict(row)
            encoded = json.dumps(payload)
            if encoded != last_payload:
                yield f"event: job\ndata: {encoded}\n\n"
                last_payload = encoded
            if payload["status"] in ("ready", "failed", "cancelled"):
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/v1/jobs/{job_id}/retry")
def retry_job(job_id: str):
    with database() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found.")
    if row["status"] not in ("failed", "cancelled"):
        raise HTTPException(409, "Only failed or cancelled jobs can be retried.")
    vid = row["video_id"]
    if row["job_type"] == "transcription":
        with database() as db:
            db.execute(
                "UPDATE videos SET status='queued', stage='Queued', progress=0, error=NULL WHERE id=?",
                (vid,),
            )
    else:
        with database() as db:
            db.execute("DELETE FROM screen_jobs WHERE video_id=?", (vid,))
    upsert_job(job_id, vid, row["job_type"], "queued", "Queued", 0)
    app.state.worker.wake.set()
    return get_job(job_id)


@app.post("/api/v1/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    with database() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found.")
        if row["status"] != "queued":
            raise HTTPException(409, "Only queued jobs can be cancelled.")
        now = int(time.time())
        db.execute(
            "UPDATE jobs SET status='cancelled', stage='Cancelled', updated_at=? WHERE id=?",
            (now, job_id),
        )
        if row["job_type"] == "transcription":
            db.execute(
                "UPDATE videos SET status='failed', stage='Cancelled', error='Cancelled by user.' WHERE id=?",
                (row["video_id"],),
            )
    return get_job(job_id)


# ---------------- Agentic AI Copilot ----------------

class CopilotQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    video_id: UUID | None = None
    conversation_id: UUID | None = None


@app.post("/api/v1/copilot/query")
def copilot_query(body: CopilotQueryRequest):
    query = body.query.strip()
    if not query:
        raise HTTPException(422, "Enter a question or instruction for the AI Copilot.")
    if body.video_id:
        video = require_video(body.video_id)
        if video["status"] != "ready":
            raise HTTPException(409, "Wait until the recording finishes indexing before running Copilot.")
    return run_copilot(
        query=query,
        video_id=str(body.video_id) if body.video_id else None,
        conversation_id=str(body.conversation_id) if body.conversation_id else None,
    )


@app.get("/api/v1/copilot/conversations")
def list_conversations(video_id: UUID | None = None):
    with database() as db:
        if video_id:
            rows = db.execute(
                "SELECT * FROM conversations WHERE video_id=? ORDER BY updated_at DESC",
                (str(video_id),),
            ).fetchall()
        else:
            rows = db.execute("SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 30").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/v1/copilot/conversations/{conversation_id}")
def get_conversation(conversation_id: UUID):
    cid = str(conversation_id)
    with database() as db:
        conv = db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        if not conv:
            raise HTTPException(404, "Conversation not found.")
        msgs = db.execute(
            "SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at, rowid",
            (cid,),
        ).fetchall()
        runs = db.execute(
            "SELECT * FROM agent_runs WHERE conversation_id=? ORDER BY created_at, rowid",
            (cid,),
        ).fetchall()
        calls = db.execute(
            """SELECT tc.* FROM tool_calls tc
               JOIN agent_runs ar ON ar.id=tc.agent_run_id
               WHERE ar.conversation_id=? ORDER BY tc.created_at, tc.rowid""",
            (cid,),
        ).fetchall()
    return {
        **dict(conv),
        "messages": [
            {**dict(m), "citations": json.loads(m["citations_json"] or "[]")}
            for m in msgs
        ],
        "runs": [
            {
                **dict(r),
                "citations": json.loads(r["citations_json"] or "[]"),
                "proposed_action": json.loads(r["proposed_action_json"]) if r["proposed_action_json"] else None,
                "verification": json.loads(r["verification_json"] or "{}"),
            }
            for r in runs
        ],
        "tool_calls": [dict(c) for c in calls],
    }


class ApprovalRequest(BaseModel):
    approved: bool = True
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    burn_captions: bool = False


@app.post("/api/v1/agent-runs/{run_id}/approve")
def approve_run(run_id: UUID, body: ApprovalRequest):
    try:
        return approve_agent_run(
            str(run_id),
            approved=body.approved,
            aspect_ratio=body.aspect_ratio,
            burn_captions=body.burn_captions,
        )
    except ValueError as exc:
        raise HTTPException(404 if "not found" in str(exc).lower() else 409, str(exc)) from exc
    except BlockingIOError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, "FFmpeg could not render the approved clip.") from exc


# ---------------- Analytics & Workspace Settings ----------------

@app.get("/api/v1/analytics/overview")
def analytics_overview():
    with database() as db:
        videos = [dict(r) for r in db.execute("SELECT * FROM videos ORDER BY created_at DESC").fetchall()]
        seg_count = db.execute("SELECT count(*) FROM segments").fetchone()[0]
        frame_count = db.execute("SELECT count(*) FROM screen_frames").fetchone()[0]
        scene_count = db.execute("SELECT count(*) FROM scenes").fetchone()[0]
        clip_count = db.execute("SELECT count(*) FROM clips").fetchone()[0]
        reel_count = db.execute("SELECT count(*) FROM highlight_reels").fetchone()[0]
        kw_rows = db.execute("SELECT keywords_json FROM intelligence").fetchall()
        recent_jobs = [
            dict(r)
            for r in db.execute(
                """SELECT j.*, v.name AS video_name FROM jobs j
                   JOIN videos v ON v.id=j.video_id ORDER BY j.updated_at DESC LIMIT 8"""
            ).fetchall()
        ]

    total_storage_bytes = 0
    root_data = data_dir()
    for v in videos:
        vdir = root_data / v["id"]
        if vdir.is_dir():
            for file_path in vdir.rglob("*"):
                if file_path.is_file():
                    try:
                        total_storage_bytes += file_path.stat().st_size
                    except OSError:
                        pass

    kw_counter: Counter[str] = Counter()
    for r in kw_rows:
        try:
            for kw in json.loads(r["keywords_json"] or "[]"):
                kw_counter[kw] += 1
        except json.JSONDecodeError:
            pass

    status_counts = Counter(v["status"] for v in videos)
    return {
        "total_videos": len(videos),
        "ready_videos": status_counts.get("ready", 0),
        "processing_videos": status_counts.get("processing", 0) + status_counts.get("queued", 0),
        "failed_videos": status_counts.get("failed", 0),
        "total_duration_ms": sum(v["duration_ms"] for v in videos),
        "total_storage_bytes": total_storage_bytes,
        "segment_count": seg_count,
        "frame_count": frame_count,
        "scene_count": scene_count,
        "clip_count": clip_count,
        "reel_count": reel_count,
        "top_keywords": [{"keyword": k, "count": c} for k, c in kw_counter.most_common(12)],
        "recent_jobs": recent_jobs,
    }


@app.get("/api/v1/settings")
def read_settings():
    return {
        "settings": get_settings(),
        "llm": llm_status(),
    }


class SettingsUpdate(BaseModel):
    whisper_model: Literal["tiny", "base", "small", "medium", "large-v3-turbo"] | None = None
    frame_interval_sec: int | None = Field(default=None, ge=2, le=30)
    llm_provider: Literal["auto", "openai", "ollama", "local"] | None = None
    llm_model: str | None = Field(default=None, min_length=1, max_length=120)
    llm_base_url: str | None = Field(default=None, max_length=250)
    auto_generate_intelligence: bool | None = None


@app.put("/api/v1/settings")
def write_settings(body: SettingsUpdate):
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    saved = update_settings(updates)
    return {
        "settings": saved,
        "llm": llm_status(),
    }


dist = ROOT / "frontend" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True), name="workspace")
