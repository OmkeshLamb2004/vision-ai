# VISION AI Database Design (`.vision/library.sqlite3`)

SQLite WAL schema with foreign-key cascading (`backend/store.py`):

- `videos`: Asset metadata, codecs, resolution, FPS, duration (`duration_ms`), project, tags, processing `status`, `stage`, `progress`.
- `segments`: Timestamped speech chunks (`start_ms`, `end_ms`, `speaker`, `text`, float32 `embedding`).
- `screen_jobs` & `screen_frames`: Sampled frame timestamps (`time_ms`), OCR `text`, OCR `embedding`, `visual_tags_json`, `visual_summary`, `dominant_colors_json`, `visual_embedding`, OpenCV 64-dim `histogram`, `scene_change`.
- `scenes`: Detected shot boundaries (`start_ms`, `end_ms`, `keyframe_ms`, `shot_score`, `label`).
- `chapters`: Persisted chapters with evidence timestamps and `edited` flag.
- `intelligence`: Executive/detailed summaries, takeaways, entities, action items, keywords, and social metadata.
- `jobs`: Processing Center job tracking (`transcription`, `screen_vision`, `progress`, `attempts`, `error`).
- `conversations`, `messages`, `agent_runs`, `tool_calls`: Full Copilot audit trail, citations, proposed actions, and verification state.
- `clips` & `highlight_reels`: Rendered MP4 clips and assembled multi-clip highlight reels.
- `workspace_settings`: Local preferences for Whisper model, frame cadence, and LLM provider.
