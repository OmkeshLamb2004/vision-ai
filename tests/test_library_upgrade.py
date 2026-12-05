import shutil
import sqlite3
from uuid import UUID

from backend.main import delete_video, detail, library
from backend.store import ROOT, database, initialize
from backend.upgrade import recover_recordings


def test_upgrade_preserves_existing_transcript_and_clip(tmp_path, monkeypatch):
    monkeypatch.setenv("VISION_DATA_DIR", str(tmp_path))
    vid = "05fd989f-f113-46c2-b0e4-88f40b8e3479"
    folder = tmp_path / vid
    clips = folder / "clips"
    clips.mkdir(parents=True)
    source = folder / "source"
    shutil.copyfile(ROOT / "example" / "the-shape-of-sound.mp4", source)
    old_clip = clips / "0-26993.mp4"
    shutil.copyfile(source, old_clip)

    # These are the four tables used by the earlier single-user workspace.
    conn = sqlite3.connect(tmp_path / "library.sqlite3")
    with conn:
        conn.executescript("""
            CREATE TABLE videos (id TEXT PRIMARY KEY, name TEXT, mime TEXT, duration_ms INTEGER,
                created_at INTEGER, status TEXT, stage TEXT, error TEXT);
            CREATE TABLE segments (video_id TEXT REFERENCES videos(id), position INTEGER,
                start_ms INTEGER, end_ms INTEGER, text TEXT, embedding BLOB, PRIMARY KEY(video_id, position));
            CREATE TABLE screen_jobs (video_id TEXT PRIMARY KEY REFERENCES videos(id), status TEXT);
            CREATE TABLE screen_frames (video_id TEXT REFERENCES videos(id), time_ms INTEGER, text TEXT,
                embedding BLOB, PRIMARY KEY(video_id, time_ms));
        """)
        conn.execute("INSERT INTO videos VALUES (?, 'Lesson', 'video/mp4', 26993, 1, 'ready', 'Ready', NULL)", (vid,))
        conn.execute("INSERT INTO segments VALUES (?, 0, 0, 3000, 'Manually corrected passage', X'01')", (vid,))
        conn.execute("INSERT INTO screen_jobs VALUES (?, 'ready')", (vid,))
        conn.execute("INSERT INTO screen_frames VALUES (?, 0, 'Existing slide text', NULL)", (vid,))
    conn.close()

    initialize()
    recover_recordings()
    first = detail(UUID(vid))
    assert first["width"] == 960 and first["height"] == 540
    assert first["progress"] == 100 and first["size_bytes"] == source.stat().st_size
    assert first["audio_codec"] == "aac"
    assert first["segments"][0]["text"] == "Manually corrected passage"
    assert first["screen_status"] == "queued" and first["frames"][0]["text"] == "Existing slide text"
    assert library()[0]["preview_ms"] == 0
    assert [c["output_key"] for c in first["clips"]] == [old_clip.name]

    initialize()
    recover_recordings()
    assert detail(UUID(vid))["clips"] == first["clips"]
    assert old_clip.read_bytes() == source.read_bytes()
    with database() as db:
        assert db.execute("SELECT status,attempts FROM jobs").fetchall()[0][:] == ("ready", 0)
    assert delete_video(UUID(vid))["deleted"]
    assert library() == [] and not folder.exists()
