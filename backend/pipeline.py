import gc
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
from functools import lru_cache

import numpy as np

from .screen import index_screen
from .store import data_dir, database, get_settings, upsert_job


class InvalidVideo(ValueError):
    pass


MEDIA_INPUT = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm"]
MAX_SECONDS = 30 * 60


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def inspect_video_metadata(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", *MEDIA_INPUT, "-show_format", "-show_streams",
            "-of", "json", str(path),
        ],
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        raise InvalidVideo("Choose a valid MP4 or WebM recording.")
    metadata = json.loads(result.stdout)
    streams = metadata["streams"]
    video = next(
        (s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")),
        None,
    )
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not video:
        raise InvalidVideo("The recording needs a video track.")
    webm = "webm" in metadata["format"]["format_name"].split(",")
    video_codecs = ("vp8", "vp9", "av1") if webm else ("h264",)
    audio_codecs = ("opus", "vorbis") if webm else ("aac", "mp3")
    if video["codec_name"] not in video_codecs or (audio and audio["codec_name"] not in audio_codecs):
        raise InvalidVideo("Use H.264 MP4 with AAC/MP3 audio, or WebM with Opus/Vorbis audio.")
    try:
        seconds = float(metadata["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        raise InvalidVideo("The video duration could not be read.") from None
    if not math.isfinite(seconds) or not 0.001 <= seconds <= MAX_SECONDS:
        raise InvalidVideo("Choose a recording up to 30 minutes long.")
    size_bytes = 0
    try:
        size_bytes = int(metadata["format"].get("size") or os.path.getsize(path))
    except (OSError, ValueError, TypeError):
        pass
    meta = {
        "size_bytes": size_bytes,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": _parse_fps(video.get("avg_frame_rate") or video.get("r_frame_rate")),
        "video_codec": str(video.get("codec_name") or ""),
        "audio_codec": str(audio.get("codec_name") or "") if audio else "",
    }
    return round(seconds * 1000), "video/webm" if webm else "video/mp4", bool(audio), meta


def inspect_video(path):
    duration_ms, mime, has_audio, _ = inspect_video_metadata(path)
    return duration_ms, mime, has_audio


@lru_cache(maxsize=1)
def _load_transcriber(name: str):
    from faster_whisper import WhisperModel

    options = dict(device="cpu", compute_type="int8", cpu_threads=2)
    try:
        return WhisperModel(name, local_files_only=True, **options)
    except (OSError, ValueError):
        return WhisperModel(name, **options)


def transcriber():
    settings = get_settings()
    name = os.environ.get("VISION_WHISPER_MODEL") or settings.get("whisper_model") or "small"
    return _load_transcriber(str(name))


@lru_cache(maxsize=1)
def encoder():
    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(1)
    name = "sentence-transformers/all-MiniLM-L6-v2"
    try:
        return SentenceTransformer(name, device="cpu", local_files_only=True)
    except OSError:
        return SentenceTransformer(name, device="cpu")


def embed(texts):
    if not texts:
        return np.empty((0, 384), dtype=np.float32)
    return encoder().encode(texts, normalize_embeddings=True, show_progress_bar=False)


def set_stage(video_id, label, progress=None):
    with database() as db:
        if progress is None:
            db.execute("UPDATE videos SET stage=? WHERE id=?", (label, video_id))
        else:
            db.execute("UPDATE videos SET stage=?, progress=? WHERE id=?", (label, max(0, min(100, progress)), video_id))


def process(video):
    video_id = video["id"]
    directory = data_dir() / video_id
    audio = directory / "audio.wav"
    job_id = f"{video_id}:transcribe"
    upsert_job(job_id, video_id, "transcription", "processing", "Extracting audio", 10, increment_attempt=True)
    try:
        _, _, has_audio, meta = inspect_video_metadata(directory / "source")
        with database() as db:
            db.execute(
                """UPDATE videos SET size_bytes=?, width=?, height=?, fps=?, video_codec=?, audio_codec=?
                   WHERE id=?""",
                (
                    meta["size_bytes"],
                    meta["width"],
                    meta["height"],
                    meta["fps"],
                    meta["video_codec"],
                    meta["audio_codec"],
                    video_id,
                ),
            )
        if not has_audio:
            with database() as db:
                db.execute(
                    "UPDATE videos SET status='ready', stage='Ready', progress=100, error=NULL WHERE id=?",
                    (video_id,),
                )
            upsert_job(job_id, video_id, "transcription", "ready", "Ready (no audio track)", 100)
            return

        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y", *MEDIA_INPUT,
                "-i", str(directory / "source"), "-map", "0:a:0", "-vn",
                "-t", str(MAX_SECONDS), "-ac", "1", "-ar", "16000", str(audio),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
        set_stage(video_id, "Transcribing speech", 35)
        upsert_job(job_id, video_id, "transcription", "processing", "Transcribing speech", 35)
        settings = get_settings()
        model_name = os.environ.get("VISION_WHISPER_MODEL") or settings.get("whisper_model") or "small"
        transcript_json = directory / "transcript.json"
        try:
            subprocess.run(
                [
                    sys.executable, "-m", "backend.worker_exec", "transcribe",
                    str(audio), str(model_name), str(video["duration_ms"]), str(transcript_json),
                ],
                check=True,
                capture_output=True,
                timeout=600,
            )
            tr_data = json.loads(transcript_json.read_text(encoding="utf-8"))
        finally:
            transcript_json.unlink(missing_ok=True)
        detected_lang = tr_data.get("language") or "en"
        segments = [
            (s["start_ms"], s["end_ms"], s["text"], s.get("speaker", "Speaker 1"))
            for s in tr_data.get("segments", [])
        ]

        set_stage(video_id, "Indexing transcript", 70)
        upsert_job(job_id, video_id, "transcription", "processing", "Indexing transcript", 70)
        vectors = embed([s[2] for s in segments]) if segments else []
        with database() as db:
            db.execute("DELETE FROM segments WHERE video_id=?", (video_id,))
            db.executemany(
                "INSERT INTO segments (video_id, position, start_ms, end_ms, text, embedding, speaker) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (video_id, i, start, end, text, vector.astype("<f4").tobytes(), speaker)
                    for i, ((start, end, text, speaker), vector) in enumerate(zip(segments, vectors, strict=True))
                ],
            )
            db.execute("UPDATE videos SET language=? WHERE id=?", (detected_lang, video_id))

        set_stage(video_id, "Generating intelligence", 88)
        upsert_job(job_id, video_id, "transcription", "processing", "Generating intelligence", 88)
        if get_settings().get("auto_generate_intelligence", True):
            from .intelligence import build_video_intelligence

            build_video_intelligence(video_id, force=True)

        with database() as db:
            db.execute(
                "UPDATE videos SET status='ready', stage='Ready', progress=100, error=NULL WHERE id=?",
                (video_id,),
            )
        upsert_job(job_id, video_id, "transcription", "ready", "Ready", 100)
    finally:
        audio.unlink(missing_ok=True)
        gc.collect()


class Worker:
    def __init__(self):
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, name="vision-worker", daemon=True)

    def stop(self):
        self.stopping.set()
        self.wake.set()
        self.thread.join()

    def run(self):
        while not self.stopping.is_set():
            self.wake.clear()
            with database() as db:
                video = db.execute(
                    """UPDATE videos SET status='processing', stage='Extracting audio', progress=10
                       WHERE id=(SELECT id FROM videos WHERE status='queued'
                                 ORDER BY created_at, rowid LIMIT 1)
                       RETURNING *"""
                ).fetchone()
            if video is None:
                with database() as db:
                    visual = db.execute(
                        """SELECT v.* FROM videos v LEFT JOIN screen_jobs j ON j.video_id=v.id
                           WHERE v.status='ready' AND j.video_id IS NULL
                           ORDER BY v.created_at LIMIT 1"""
                    ).fetchone()
                    if visual:
                        db.execute("INSERT INTO screen_jobs VALUES (?, 'processing')", (visual["id"],))
                if visual:
                    try:
                        index_screen(visual, MEDIA_INPUT, embed)
                    except Exception as exc:
                        logging.exception("Screen indexing failed for %s", visual["id"])
                        with database() as db:
                            db.execute("UPDATE screen_jobs SET status='failed' WHERE video_id=?", (visual["id"],))
                        upsert_job(
                            f"{visual['id']}:screen",
                            visual["id"],
                            "screen_vision",
                            "failed",
                            "Screen indexing failed",
                            0,
                            error=str(exc),
                        )
                else:
                    self.wake.wait(5)
                continue
            try:
                process(video)
            except Exception as exc:
                logging.exception("Video processing failed for %s", video["id"])
                err_msg = "Check FFmpeg and local model availability, then retry."
                with database() as db:
                    db.execute(
                        "UPDATE videos SET status='failed', stage='Failed', error=? WHERE id=?",
                        (err_msg, video["id"]),
                    )
                upsert_job(
                    f"{video['id']}:transcribe",
                    video["id"],
                    "transcription",
                    "failed",
                    "Processing failed",
                    0,
                    error=str(exc) or err_msg,
                )


STOP_WORDS = set(
    "a an the and or in of on for it to is be are was were do does did this that what which how where when me show find explain video slide screen speaker about with while".split()
)


def _search_single_source(query: str, video_id: str | None, branch: str, limit: int = 8) -> list[tuple[float, dict]]:
    if branch == "speech":
        sql = """SELECT s.video_id, s.start_ms, s.end_ms, s.text, s.embedding, 'speech' AS source,
                        v.name, '' AS extra_terms
                 FROM segments s JOIN videos v ON v.id=s.video_id WHERE v.status='ready'"""
    elif branch == "screen":
        sql = """SELECT f.video_id, f.time_ms AS start_ms, f.time_ms AS end_ms, f.text, f.embedding,
                        'screen' AS source, v.name, '' AS extra_terms
                 FROM screen_frames f JOIN videos v ON v.id=f.video_id
                 WHERE v.status='ready' AND f.embedding IS NOT NULL"""
    elif branch == "visual":
        sql = """SELECT f.video_id, f.time_ms AS start_ms, f.time_ms AS end_ms,
                        COALESCE(NULLIF(f.visual_summary, ''), f.text) AS text,
                        f.visual_embedding AS embedding, 'visual' AS source, v.name,
                        (f.visual_tags_json || ' ' || f.dominant_colors_json || ' ' || f.text) AS extra_terms
                 FROM screen_frames f JOIN videos v ON v.id=f.video_id
                 WHERE v.status='ready' AND f.visual_embedding IS NOT NULL"""
    else:
        return []

    params: tuple = ()
    if video_id is not None:
        sql += " AND v.id=?"
        params = (video_id,)

    terms = set(re.findall(r"\w+", query.casefold())) - STOP_WORDS
    best: list[tuple[float, dict]] = []
    vector = None
    with database() as db:
        cursor = db.execute(sql, params)
        while batch := cursor.fetchmany(128):
            if vector is None:
                vector = embed([query])[0]
            matrix = np.stack([np.frombuffer(row["embedding"], dtype="<f4") for row in batch])
            for row, cosine in zip(batch, matrix @ vector):
                haystack = f"{row['text']} {row['extra_terms']}".casefold()
                words = set(re.findall(r"\w+", haystack))
                coverage = len(terms & words) / len(terms) if terms else 0.0
                if cosine >= 0.34 or coverage == 1.0:
                    score = float(cosine) + 0.22 * coverage
                    item = {
                        "video_id": row["video_id"],
                        "name": row["name"],
                        "source": row["source"],
                        "start_ms": row["start_ms"],
                        "end_ms": row["end_ms"],
                        "text": row["text"],
                        "score": round(score, 4),
                    }
                    best.append((score, item))
            best.sort(key=lambda entry: (-entry[0], entry[1]["video_id"], entry[1]["start_ms"]))
            del best[limit:]
    return best


def _search_multimodal(query: str, video_id: str | None, limit: int = 8) -> list[dict]:
    """Temporal data fusion across speech segments and nearby visual/OCR frames."""
    speech_hits = _search_single_source(query, video_id, "speech", limit=16)
    screen_hits = _search_single_source(query, video_id, "screen", limit=16)
    visual_hits = _search_single_source(query, video_id, "visual", limit=16)

    frames_by_video: dict[str, list[tuple[float, dict]]] = {}
    for score, item in screen_hits + visual_hits:
        frames_by_video.setdefault(item["video_id"], []).append((score, item))

    # Also query all indexed frames within ±4000 ms of high-scoring speech segments for cross-modal context
    fused: list[tuple[float, dict]] = []
    for s_score, seg in speech_hits:
        seg_mid = (seg["start_ms"] + seg["end_ms"]) / 2.0
        matched_frames = [
            (f_score, f_item)
            for f_score, f_item in frames_by_video.get(seg["video_id"], [])
            if abs(f_item["start_ms"] - seg_mid) <= 4500
        ]
        if matched_frames:
            best_f_score, best_frame = max(matched_frames, key=lambda pair: pair[0])
            combined_score = round(0.6 * s_score + 0.4 * best_f_score + 0.15, 4)
            fused.append((
                combined_score,
                {
                    "video_id": seg["video_id"],
                    "name": seg["name"],
                    "source": "multimodal",
                    "start_ms": seg["start_ms"],
                    "end_ms": seg["end_ms"],
                    "text": f"{seg['text']} [Screen: {best_frame['text']}]",
                    "score": combined_score,
                    "frame_time_ms": best_frame["start_ms"],
                },
            ))
        else:
            fused.append((s_score, {**seg, "source": "speech"}))

    # Include pure visual/screen hits that didn't align with a matching speech hit
    seen_times = {(item["video_id"], item.get("frame_time_ms", item["start_ms"])) for _, item in fused}
    for f_score, f_item in screen_hits + visual_hits:
        key = (f_item["video_id"], f_item["start_ms"])
        if key not in seen_times:
            seen_times.add(key)
            fused.append((f_score, f_item))

    fused.sort(key=lambda entry: (-entry[0], entry[1]["video_id"], entry[1]["start_ms"]))
    return [item for _, item in fused[:limit]]


def search_moments(query, video_id=None, source="all"):
    if source == "multimodal":
        return _search_multimodal(query, video_id, limit=8)
    if source in ("speech", "screen", "visual"):
        return [item for _, item in _search_single_source(query, video_id, source, limit=8)]

    # "all": combine speech, screen OCR, and visual frame descriptions cleanly
    combined: list[tuple[float, dict]] = []
    combined.extend(_search_single_source(query, video_id, "speech", limit=8))
    combined.extend(_search_single_source(query, video_id, "screen", limit=8))
    combined.extend(_search_single_source(query, video_id, "visual", limit=8))
    combined.sort(key=lambda entry: (-entry[0], entry[1]["video_id"], entry[1]["start_ms"]))

    deduped: list[dict] = []
    seen = set()
    for _, item in combined:
        key = (item["video_id"], item["source"], item["start_ms"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= 8:
            break
    return deduped


def search(video_id, query):
    return [
        {k: item[k] for k in ("start_ms", "end_ms", "text")}
        for item in search_moments(query, video_id, "speech")[:5]
    ]


def search_similar_frames(video_id: str, time_ms: int, limit: int = 6) -> list[dict]:
    with database() as db:
        rows = db.execute(
            """SELECT time_ms, text, visual_summary, histogram FROM screen_frames
               WHERE video_id=? AND histogram IS NOT NULL ORDER BY time_ms""",
            (video_id,),
        ).fetchall()
    target = next((r for r in rows if r["time_ms"] == time_ms), None)
    if target is None:
        return []
    target_vec = np.frombuffer(target["histogram"], dtype="<f4")
    matches = []
    for row in rows:
        vec = np.frombuffer(row["histogram"], dtype="<f4")
        sim = float(np.dot(target_vec, vec))
        matches.append({
            "time_ms": row["time_ms"],
            "text": row["text"],
            "visual_summary": row["visual_summary"],
            "similarity": round(sim, 4),
        })
    matches.sort(key=lambda item: -item["similarity"])
    return matches[:limit]
