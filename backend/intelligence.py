import json
import math
import re
import time
from collections import Counter
from uuid import uuid4

import numpy as np

from .llm import complete_json_or_text, llm_status
from .store import database, get_video


KEYWORD_STOP = set(
    "the a an and or but if then else when where what which who whom whose why how "
    "is are was were be been being have has had do does did will would could should may might must "
    "this that these those it its they them their we our you your i me my he she his her "
    "in on at to for of from by with as into about like through after over between out against "
    "during without before under around among can make makes same note usually still help helps "
    "there here very also just more most some such than so too".split()
)

ACTION_PATTERNS = re.compile(
    r"\b(decide[ds]?|decision|agreed?|will|need to|must|should|action item|next step|plan to|follow up|assign|deliver|launch|ship|review)\b",
    re.IGNORECASE,
)


def _fmt_ts(ms: int) -> str:
    sec = max(0, ms // 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def _extract_keywords(texts: list[str], limit: int = 8) -> list[str]:
    counts: Counter[str] = Counter()
    for text in texts:
        for token in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", text):
            low = token.lower()
            if low not in KEYWORD_STOP:
                counts[low] += 1
    return [word for word, _ in counts.most_common(limit)]


def _extract_entities(texts: list[str], ocr_texts: list[str], limit: int = 10) -> list[str]:
    counts: Counter[str] = Counter()
    for text in texts + ocr_texts:
        # Multi-word capitalized phrases and distinct mid-sentence proper/concept terms
        for match in re.findall(r"\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)*)\b", text):
            cleaned = match.strip()
            if len(cleaned) >= 3 and cleaned.lower() not in KEYWORD_STOP:
                counts[cleaned] += 1
    if not counts:
        return [kw.title() for kw in _extract_keywords(texts + ocr_texts, limit=6)]
    return [ent for ent, _ in counts.most_common(limit)]


def compute_chapters_and_highlights(video_id: str) -> dict:
    with database() as db:
        rows = db.execute(
            """SELECT start_ms, end_ms, text, embedding, speaker FROM segments
               WHERE video_id=? ORDER BY position""",
            (video_id,),
        ).fetchall()
    if not rows:
        return {"chapters": [], "overview": [], "highlights": []}

    vectors = np.stack([np.frombuffer(row["embedding"], dtype="<f4") for row in rows])
    count = len(rows)
    groups = min(12, (count + 1) // 2, math.ceil(math.sqrt(count)))
    if groups < 1:
        groups = 1

    # Prefer changes in topic near each nominal boundary to keep chapters in sequence.
    cuts = [0]
    width = count / groups
    for i in range(1, groups):
        lo = max(cuts[-1] + 1, math.ceil((i - 0.35) * width))
        hi = min(count - 1, math.floor((i + 0.35) * width))
        if lo <= hi:
            cuts.append(min(range(lo, hi + 1), key=lambda j: float(vectors[j - 1] @ vectors[j])))
    cuts.append(count)

    chapters = []
    ranked = []
    for pos, (start, end) in enumerate(zip(cuts, cuts[1:])):
        local = vectors[start:end]
        scores = local @ local.mean(axis=0)
        index = start + int(np.argmax(scores))
        evidence = {key: rows[index][key] for key in ("start_ms", "end_ms", "text")}
        first, last = rows[start], rows[end - 1]
        words = first["text"].split()
        chapter_texts = [rows[k]["text"] for k in range(start, end)]
        chapter_summary = " ".join(chapter_texts[:2])
        chapters.append({
            "position": pos,
            "title": " ".join(words[:10]) + ("…" if len(words) > 10 else ""),
            "summary": chapter_summary,
            "start_ms": first["start_ms"],
            "end_ms": last["end_ms"],
            "evidence": evidence,
        })
        clip_start = max(first["start_ms"], evidence["start_ms"] - 2500)
        clip_end = min(last["end_ms"], clip_start + 45_000, evidence["end_ms"] + 2500)
        if clip_end <= clip_start:
            clip_end = evidence["end_ms"]
        ranked.append((
            float(scores.max()),
            {
                "start_ms": clip_start,
                "end_ms": clip_end,
                "score": round(float(scores.max()), 3),
                "reason": "High topical centrality within chapter",
                "evidence": evidence,
            },
        ))

    ranked.sort(key=lambda pair: -pair[0])
    highlights = [item for _, item in ranked[:3]]
    overview = sorted((item["evidence"] for item in highlights), key=lambda e: e["start_ms"])
    return {"chapters": chapters, "overview": overview, "highlights": highlights}


def _sync_chapters(video_id: str, generated_chapters: list[dict], force: bool = False) -> list[dict]:
    with database() as db:
        existing_rows = db.execute(
            "SELECT * FROM chapters WHERE video_id=? ORDER BY position",
            (video_id,),
        ).fetchall()
        has_edited = any(bool(r["edited"]) for r in existing_rows)
        if existing_rows and (not force or has_edited):
            return [
                {
                    "id": r["id"],
                    "position": r["position"],
                    "title": r["title"],
                    "summary": r["summary"],
                    "start_ms": r["start_ms"],
                    "end_ms": r["end_ms"],
                    "edited": bool(r["edited"]),
                    "evidence": {
                        "start_ms": r["evidence_start_ms"],
                        "end_ms": r["evidence_end_ms"],
                        "text": r["evidence_text"],
                    },
                }
                for r in existing_rows
            ]

        db.execute("DELETE FROM chapters WHERE video_id=?", (video_id,))
        stored = []
        for idx, ch in enumerate(generated_chapters):
            cid = str(uuid4())
            ev = ch["evidence"]
            db.execute(
                """INSERT INTO chapters (
                       id, video_id, position, start_ms, end_ms, title, summary,
                       evidence_start_ms, evidence_end_ms, evidence_text, edited
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
                (
                    cid,
                    video_id,
                    idx,
                    ch["start_ms"],
                    ch["end_ms"],
                    ch["title"],
                    ch.get("summary", ""),
                    ev["start_ms"],
                    ev["end_ms"],
                    ev["text"],
                ),
            )
            stored.append({
                "id": cid,
                "position": idx,
                "title": ch["title"],
                "summary": ch.get("summary", ""),
                "start_ms": ch["start_ms"],
                "end_ms": ch["end_ms"],
                "edited": False,
                "evidence": ev,
            })
        return stored


def build_video_intelligence(video_id: str, force: bool = False) -> dict:
    video = get_video(video_id)
    if not video:
        return {}

    with database() as db:
        existing = db.execute("SELECT * FROM intelligence WHERE video_id=?", (video_id,)).fetchone()
        segments = [
            dict(r)
            for r in db.execute(
                "SELECT position, start_ms, end_ms, text, speaker FROM segments WHERE video_id=? ORDER BY position",
                (video_id,),
            ).fetchall()
        ]
        frames = [
            dict(r)
            for r in db.execute(
                "SELECT time_ms, text, visual_summary FROM screen_frames WHERE video_id=? ORDER BY time_ms",
                (video_id,),
            ).fetchall()
        ]

    base = compute_chapters_and_highlights(video_id)
    chapters = _sync_chapters(video_id, base["chapters"], force=force)

    if existing and not force:
        return {
            "executive_summary": existing["executive_summary"],
            "detailed_summary": existing["detailed_summary"],
            "takeaways": json.loads(existing["takeaways_json"]),
            "entities": json.loads(existing["entities_json"]),
            "action_items": json.loads(existing["action_items_json"]),
            "keywords": json.loads(existing["keywords_json"]),
            "content_metadata": json.loads(existing["content_metadata_json"]),
            "chapters": chapters,
            "overview": base["overview"],
            "highlights": base["highlights"],
        }

    texts = [s["text"] for s in segments]
    ocr_texts = [f["text"] for f in frames if f["text"]]
    keywords = _extract_keywords(texts + ocr_texts, limit=8)
    entities = _extract_entities(texts, ocr_texts, limit=10)
    takeaways = list(base["overview"])
    action_items = [
        {"start_ms": s["start_ms"], "end_ms": s["end_ms"], "text": s["text"], "kind": "action"}
        for s in segments
        if ACTION_PATTERNS.search(s["text"])
    ][:6]

    clean_name = re.sub(r"\.(mp4|webm)$", "", video["name"], flags=re.IGNORECASE)
    if segments:
        exec_summary = " ".join(item["text"] for item in takeaways[:3])
        detailed_parts = [
            f"[{_fmt_ts(ch['start_ms'])}–{_fmt_ts(ch['end_ms'])}] {ch['title']}: {ch['summary']}"
            for ch in chapters
        ]
        detailed_summary = "\n".join(detailed_parts) if detailed_parts else " ".join(texts)
    elif frames:
        exec_summary = "Visual-only recording indexed via sampled frames and on-screen OCR."
        detailed_summary = "\n".join(
            f"[{_fmt_ts(f['time_ms'])}] {f['text'] or f['visual_summary']}" for f in frames[:12]
        )
    else:
        exec_summary = "Recording is ready; no spoken dialogue or on-screen text was detected."
        detailed_summary = exec_summary

    chapter_lines = "\n".join(f"{_fmt_ts(ch['start_ms'])} {ch['title']}" for ch in chapters)
    yt_description = (
        f"{exec_summary}\n\n"
        + (f"Chapters:\n{chapter_lines}\n\n" if chapter_lines else "")
        + (f"Topics: {', '.join('#' + re.sub(r'[^a-zA-Z0-9]', '', k) for k in keywords[:6])}" if keywords else "")
    ).strip()

    content_metadata = {
        "title": f"{clean_name} — Key Insights & Breakdown",
        "youtube_description": yt_description,
        "tags": keywords[:8],
        "instagram_caption": (
            f"{takeaways[0]['text']} Watch the full breakdown ({_fmt_ts(video['duration_ms'])}). "
            + " ".join("#" + re.sub(r"[^a-zA-Z0-9]", "", k) for k in keywords[:5])
        ).strip() if takeaways else clean_name,
        "linkedin_post": (
            f"Key takeaways from {clean_name}:\n"
            + "\n".join(f"• {t['text']} ({_fmt_ts(t['start_ms'])})" for t in takeaways[:3])
        ).strip() if takeaways else clean_name,
    }

    # Optional LLM enrichment when provider is configured
    if segments and llm_status()["configured"]:
        llm_out = complete_json_or_text(
            system_prompt=(
                "You generate structured video intelligence strictly grounded in the provided segments. "
                "Return JSON with keys: executive_summary (string), detailed_summary (string), "
                "keywords (list of strings), entities (list of strings), "
                "youtube_title (string), youtube_description (string), instagram_caption (string)."
            ),
            user_prompt=f"Generate grounded video intelligence for '{clean_name}' (duration {_fmt_ts(video['duration_ms'])}).",
            untrusted_evidence=[{"start_ms": s["start_ms"], "end_ms": s["end_ms"], "text": s["text"]} for s in segments[:80]],
            expect_json=True,
        )
        if isinstance(llm_out, dict):
            if isinstance(llm_out.get("executive_summary"), str) and llm_out["executive_summary"].strip():
                exec_summary = llm_out["executive_summary"].strip()
            if isinstance(llm_out.get("detailed_summary"), str) and llm_out["detailed_summary"].strip():
                detailed_summary = llm_out["detailed_summary"].strip()
            if isinstance(llm_out.get("keywords"), list) and llm_out["keywords"]:
                keywords = [str(k) for k in llm_out["keywords"][:10]]
            if isinstance(llm_out.get("entities"), list) and llm_out["entities"]:
                entities = [str(e) for e in llm_out["entities"][:10]]
            if isinstance(llm_out.get("youtube_title"), str) and llm_out["youtube_title"].strip():
                content_metadata["title"] = llm_out["youtube_title"].strip()
            if isinstance(llm_out.get("youtube_description"), str) and llm_out["youtube_description"].strip():
                content_metadata["youtube_description"] = llm_out["youtube_description"].strip()
            if isinstance(llm_out.get("instagram_caption"), str) and llm_out["instagram_caption"].strip():
                content_metadata["instagram_caption"] = llm_out["instagram_caption"].strip()

    now = int(time.time())
    with database() as db:
        db.execute(
            """INSERT INTO intelligence (
                   video_id, executive_summary, detailed_summary, takeaways_json,
                   entities_json, action_items_json, keywords_json, content_metadata_json, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(video_id) DO UPDATE SET
                   executive_summary=excluded.executive_summary,
                   detailed_summary=excluded.detailed_summary,
                   takeaways_json=excluded.takeaways_json,
                   entities_json=excluded.entities_json,
                   action_items_json=excluded.action_items_json,
                   keywords_json=excluded.keywords_json,
                   content_metadata_json=excluded.content_metadata_json,
                   updated_at=excluded.updated_at""",
            (
                video_id,
                exec_summary,
                detailed_summary,
                json.dumps(takeaways, ensure_ascii=False),
                json.dumps(entities, ensure_ascii=False),
                json.dumps(action_items, ensure_ascii=False),
                json.dumps(keywords, ensure_ascii=False),
                json.dumps(content_metadata, ensure_ascii=False),
                now,
            ),
        )

    return {
        "executive_summary": exec_summary,
        "detailed_summary": detailed_summary,
        "takeaways": takeaways,
        "entities": entities,
        "action_items": action_items,
        "keywords": keywords,
        "content_metadata": content_metadata,
        "chapters": chapters,
        "overview": base["overview"],
        "highlights": base["highlights"],
    }


def analytics_summary(video_id: str) -> dict:
    video = get_video(video_id)
    if not video:
        return {}
    with database() as db:
        segments = db.execute(
            "SELECT start_ms, end_ms, text, speaker FROM segments WHERE video_id=? ORDER BY position",
            (video_id,),
        ).fetchall()
        frame_count = db.execute(
            "SELECT count(*) FROM screen_frames WHERE video_id=?",
            (video_id,),
        ).fetchone()[0]
        scenes = db.execute(
            "SELECT * FROM scenes WHERE video_id=? ORDER BY position",
            (video_id,),
        ).fetchall()
        chapters = db.execute(
            "SELECT title, start_ms, end_ms FROM chapters WHERE video_id=? ORDER BY position",
            (video_id,),
        ).fetchall()

    total_speech_ms = sum(max(0, r["end_ms"] - r["start_ms"]) for r in segments)
    word_count = sum(len(r["text"].split()) for r in segments)
    duration_ms = max(1, video["duration_ms"])
    wpm = round(word_count / (total_speech_ms / 60_000), 1) if total_speech_ms >= 1000 else 0.0

    speaker_ms: Counter[str] = Counter()
    for r in segments:
        speaker_ms[r["speaker"] or "Speaker 1"] += max(0, r["end_ms"] - r["start_ms"])
    speaker_dist = [
        {
            "speaker": spk,
            "duration_ms": ms,
            "share_pct": round(100.0 * ms / max(1, total_speech_ms), 1),
        }
        for spk, ms in speaker_ms.most_common()
    ]

    topic_dist = [
        {
            "title": ch["title"],
            "start_ms": ch["start_ms"],
            "end_ms": ch["end_ms"],
            "duration_ms": max(0, ch["end_ms"] - ch["start_ms"]),
            "share_pct": round(100.0 * max(0, ch["end_ms"] - ch["start_ms"]) / duration_ms, 1),
        }
        for ch in chapters
    ]

    return {
        "segment_count": len(segments),
        "frame_count": frame_count,
        "scene_count": len(scenes),
        "word_count": word_count,
        "estimated_wpm": wpm,
        "speech_coverage_pct": round(100.0 * min(duration_ms, total_speech_ms) / duration_ms, 1),
        "speaker_distribution": speaker_dist,
        "topic_distribution": topic_dist,
    }


def get_insights_payload(video_id: str) -> dict:
    intel = build_video_intelligence(video_id, force=False)
    with database() as db:
        scenes = [
            dict(r)
            for r in db.execute(
                "SELECT position, start_ms, end_ms, keyframe_ms, shot_score, label FROM scenes WHERE video_id=? ORDER BY position",
                (video_id,),
            ).fetchall()
        ]
    return {
        "chapters": intel.get("chapters", []),
        "overview": intel.get("overview", []),
        "highlights": intel.get("highlights", []),
        "intelligence": {
            "executive_summary": intel.get("executive_summary", ""),
            "detailed_summary": intel.get("detailed_summary", ""),
            "takeaways": intel.get("takeaways", []),
            "entities": intel.get("entities", []),
            "action_items": intel.get("action_items", []),
            "keywords": intel.get("keywords", []),
            "content_metadata": intel.get("content_metadata", {}),
        },
        "scenes": scenes,
        "analytics": analytics_summary(video_id),
    }


TRANSLATION_CUE_LIMIT = 100


def translate_segments(video_id: str, target_language: str) -> dict:
    with database() as db:
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT start_ms, end_ms, text FROM segments WHERE video_id=? ORDER BY position",
                (video_id,),
            ).fetchall()
        ]
    if not rows:
        return {"language": target_language, "provider_required": False, "segments": []}

    if len(rows) > TRANSLATION_CUE_LIMIT:
        return {
            "language": target_language,
            "provider_required": True,
            "message": f"Translation supports up to {TRANSLATION_CUE_LIMIT} cues. This transcript has {len(rows)}.",
            "segments": rows,
        }

    status = llm_status()
    if not status["configured"]:
        return {
            "language": target_language,
            "provider_required": True,
            "message": "Configure an LLM provider key (OPENAI_API_KEY, GEMINI_API_KEY, or Ollama) in Workspace Settings to translate subtitles.",
            "segments": rows,
        }

    llm_out = complete_json_or_text(
        system_prompt=(
            "Translate each subtitle cue into the requested language. Return JSON with "
            "a segments array. Include each integer id exactly once and put its translation in text."
        ),
        user_prompt=f"Translate {len(rows)} segments to {target_language}.",
        untrusted_evidence=[{"id": i, "text": row["text"]} for i, row in enumerate(rows)],
        expect_json=True,
    )
    items = llm_out.get("segments") if isinstance(llm_out, dict) else None
    if isinstance(items, list) and len(items) == len(rows):
        by_id = {
            item["id"]: item["text"].strip()
            for item in items
            if isinstance(item, dict) and type(item.get("id")) is int
            and isinstance(item.get("text"), str) and item["text"].strip()
        }
        if by_id.keys() == set(range(len(rows))):
            translated = [{**row, "text": by_id[i]} for i, row in enumerate(rows)]
            return {"language": target_language, "provider_required": False, "segments": translated}

    return {
        "language": target_language,
        "provider_required": True,
        "message": "Translation was incomplete. Retry to translate the full transcript.",
        "segments": rows,
    }
