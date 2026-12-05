"""Bring recordings from the early local workspace into the current catalog."""

import logging
import re
import subprocess
from uuid import uuid4

from .pipeline import InvalidVideo, inspect_video_metadata
from .store import data_dir, database


def recover_recordings():
    with database() as db:
        recordings = db.execute("""
            SELECT v.* FROM videos v WHERE v.status='ready' AND
            (v.width=0 OR NOT EXISTS (
                SELECT 1 FROM jobs j WHERE j.id=v.id || ':transcribe'
            ))
        """).fetchall()

    for video in recordings:
        directory = data_dir() / video["id"]
        try:
            _, _, _, meta = inspect_video_metadata(directory / "source")
            clips = []
            for path in (directory / "clips").glob("*.mp4"):
                match = re.fullmatch(r"(\d{1,8})-(\d{1,8})\.mp4", path.name)
                if match:
                    start, end = map(int, match.groups())
                    stat = path.stat()
                    if 0 <= start < end <= video["duration_ms"] and stat.st_size:
                        clips.append((str(uuid4()), video["id"], start, end, path.name,
                                      int(stat.st_mtime), video["id"], path.name))
        except (OSError, InvalidVideo, subprocess.SubprocessError) as exc:
            logging.warning("Could not read existing recording %s: %s", video["id"], exc)
            continue
        with database() as db:
            db.execute("""UPDATE videos SET size_bytes=:size_bytes, width=:width, height=:height,
                          fps=:fps, video_codec=:video_codec, audio_codec=:audio_codec, progress=100
                          WHERE id=:id""", {**meta, "id": video["id"]})
            db.executemany("""
                INSERT INTO clips (id, video_id, start_ms, end_ms, output_key, created_at)
                SELECT ?, ?, ?, ?, ?, ? WHERE NOT EXISTS
                (SELECT 1 FROM clips WHERE video_id=? AND output_key=?)
            """, clips)
            db.execute("""INSERT OR IGNORE INTO jobs
                          (id, video_id, job_type, status, stage, progress, created_at, updated_at)
                          VALUES (?, ?, 'transcription', 'ready', 'Ready', 100, ?, ?)""",
                       (video["id"] + ":transcribe", video["id"], video["created_at"], video["created_at"]))

    # Removing only the completion marker queues visual analysis. OCR evidence remains
    # readable until the worker commits its replacement frames and scenes together.
    with database() as db:
        db.execute("""DELETE FROM screen_jobs WHERE status='ready' AND EXISTS
                      (SELECT 1 FROM screen_frames f WHERE f.video_id=screen_jobs.video_id
                       AND f.histogram IS NULL)""")
