import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def data_dir() -> Path:
    return Path(os.environ.get("VISION_DATA_DIR", ROOT / ".vision")).resolve()


DATA = data_dir()


@contextmanager
def database():
    db_dir = data_dir()
    db_dir.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_dir / "library.sqlite3", timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _ensure_column(db: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def initialize():
    db_dir = data_dir()
    db_dir.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                mime TEXT NOT NULL,
                duration_ms INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                stage TEXT NOT NULL DEFAULT 'Queued',
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS segments (
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                text TEXT NOT NULL,
                embedding BLOB NOT NULL,
                PRIMARY KEY(video_id, position)
            );
            CREATE TABLE IF NOT EXISTS screen_jobs (
                video_id TEXT PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS screen_frames (
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                time_ms INTEGER NOT NULL,
                text TEXT NOT NULL,
                embedding BLOB,
                PRIMARY KEY(video_id, time_ms)
            );
            CREATE TABLE IF NOT EXISTS scenes (
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                keyframe_ms INTEGER NOT NULL,
                shot_score REAL NOT NULL DEFAULT 0.0,
                label TEXT NOT NULL DEFAULT 'Scene',
                PRIMARY KEY(video_id, position)
            );
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                evidence_start_ms INTEGER NOT NULL,
                evidence_end_ms INTEGER NOT NULL,
                evidence_text TEXT NOT NULL,
                edited INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS intelligence (
                video_id TEXT PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                executive_summary TEXT NOT NULL DEFAULT '',
                detailed_summary TEXT NOT NULL DEFAULT '',
                takeaways_json TEXT NOT NULL DEFAULT '[]',
                entities_json TEXT NOT NULL DEFAULT '[]',
                action_items_json TEXT NOT NULL DEFAULT '[]',
                keywords_json TEXT NOT NULL DEFAULT '[]',
                content_metadata_json TEXT NOT NULL DEFAULT '{}',
                updated_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                job_type TEXT NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                video_id TEXT REFERENCES videos(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                citations_json TEXT NOT NULL DEFAULT '[]',
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_runs (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                video_id TEXT REFERENCES videos(id) ON DELETE CASCADE,
                query TEXT NOT NULL,
                intent TEXT NOT NULL DEFAULT 'qa',
                status TEXT NOT NULL,
                answer TEXT NOT NULL DEFAULT '',
                citations_json TEXT NOT NULL DEFAULT '[]',
                proposed_action_json TEXT,
                verification_json TEXT NOT NULL DEFAULT '{}',
                execution_state_json TEXT NOT NULL DEFAULT '{}',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tool_calls (
                id TEXT PRIMARY KEY,
                agent_run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                tool TEXT NOT NULL,
                arguments_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'ok',
                duration_ms INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS clips (
                id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                title TEXT NOT NULL DEFAULT 'Clip',
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                burn_captions INTEGER NOT NULL DEFAULT 0,
                output_key TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS highlight_reels (
                id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                segments_json TEXT NOT NULL,
                aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                duration_ms INTEGER NOT NULL DEFAULT 0,
                output_key TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workspace_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );
        """)

        # Non-destructive column upgrades for existing local libraries
        _ensure_column(db, "videos", "project", "TEXT NOT NULL DEFAULT 'Default'")
        _ensure_column(db, "videos", "tags_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "videos", "size_bytes", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "videos", "width", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "videos", "height", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "videos", "fps", "REAL NOT NULL DEFAULT 0.0")
        _ensure_column(db, "videos", "video_codec", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "videos", "audio_codec", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "videos", "language", "TEXT NOT NULL DEFAULT 'en'")
        _ensure_column(db, "videos", "progress", "INTEGER NOT NULL DEFAULT 0")

        _ensure_column(db, "segments", "speaker", "TEXT NOT NULL DEFAULT 'Speaker 1'")

        _ensure_column(db, "screen_frames", "visual_tags_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "screen_frames", "visual_summary", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "screen_frames", "dominant_colors_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "screen_frames", "visual_embedding", "BLOB")
        _ensure_column(db, "screen_frames", "histogram", "BLOB")
        _ensure_column(db, "screen_frames", "scene_change", "INTEGER NOT NULL DEFAULT 0")

        # Default workspace preferences
        defaults = {
            "whisper_model": os.environ.get("VISION_WHISPER_MODEL", "small"),
            "frame_interval_sec": 4,
            "max_duration_minutes": 30,
            "llm_provider": os.environ.get("VISION_LLM_PROVIDER", "auto"),
            "llm_model": os.environ.get("VISION_LLM_MODEL", "gpt-4o-mini"),
            "llm_base_url": os.environ.get("VISION_LLM_BASE_URL", ""),
            "auto_generate_intelligence": True,
        }
        for key, val in defaults.items():
            db.execute(
                "INSERT OR IGNORE INTO workspace_settings (key, value_json) VALUES (?, ?)",
                (key, json.dumps(val)),
            )

        # Recover interrupted processing jobs on startup
        db.execute(
            "UPDATE videos SET status='queued', stage='Queued', progress=0 WHERE status='processing'"
        )
        db.execute("DELETE FROM screen_jobs WHERE status='processing'")
        db.execute(
            "UPDATE jobs SET status='queued', stage='Queued', progress=0, updated_at=? WHERE status='processing'",
            (int(time.time()),),
        )


def get_video(video_id):
    with database() as db:
        row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["tags"] = json.loads(item.get("tags_json") or "[]")
    except json.JSONDecodeError:
        item["tags"] = []
    return item


def get_settings() -> dict:
    with database() as db:
        rows = db.execute("SELECT key, value_json FROM workspace_settings").fetchall()
    result = {}
    for row in rows:
        try:
            result[row["key"]] = json.loads(row["value_json"])
        except json.JSONDecodeError:
            result[row["key"]] = row["value_json"]
    return result


def update_settings(updates: dict) -> dict:
    with database() as db:
        for key, val in updates.items():
            db.execute(
                "INSERT INTO workspace_settings (key, value_json) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (key, json.dumps(val)),
            )
    return get_settings()


def upsert_job(job_id: str, video_id: str, job_type: str, status: str, stage: str, progress: int, error: str | None = None, increment_attempt: bool = False) -> None:
    now = int(time.time())
    with database() as db:
        existing = db.execute("SELECT attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
        if existing:
            attempts = existing["attempts"] + (1 if increment_attempt else 0)
            db.execute(
                """UPDATE jobs SET status=?, stage=?, progress=?, attempts=?, error=?, updated_at=?
                   WHERE id=?""",
                (status, stage, max(0, min(100, progress)), attempts, error, now, job_id),
            )
        else:
            db.execute(
                """INSERT INTO jobs (id, video_id, job_type, status, stage, progress, attempts, error, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, video_id, job_type, status, stage, max(0, min(100, progress)), 1 if increment_attempt else 0, error, now, now),
            )
