import json
import re
import time
from uuid import uuid4

from ..llm import complete_json_or_text, llm_status
from ..store import database, get_video
from .state import AgentState
from .tools import execute_approved_clips, execute_approved_reel, invoke_tool


def _fmt_ts(ms: int) -> str:
    sec = max(0, ms // 1000)
    m, s = divmod(sec, 60)
    return f"{m:02}:{s:02}"


def _classify_intent(query: str) -> tuple[str, dict]:
    low = query.lower()
    count_match = re.search(r"\b(\d+)\b", low)
    count = min(5, max(1, int(count_match.group(1)))) if count_match else 3

    dur_match = re.search(r"(\d+)\s*(?:s|sec|secs|second|seconds)\b", low)
    duration_ms = min(120_000, max(2000, int(dur_match.group(1)) * 1000)) if dur_match else 15_000

    if any(k in low for k in ("highlight reel", "assemble reel", "combine clips")):
        return "create_reel", {"count": count, "duration_ms": duration_ms}
    if any(k in low for k in ("create clip", "create clips", "make a clip", "make clips", "extract", "cut clip", "45-second", "short clip")):
        return "create_clip", {"count": count, "duration_ms": duration_ms}
    if any(k in low for k in ("highlight", "interesting moment", "best moment")):
        return "find_highlights", {"count": count, "duration_ms": duration_ms}
    if any(k in low for k in ("youtube", "description", "instagram", "caption", "linkedin", "hashtag", "social", "tags")):
        return "content_generation", {}
    if any(k in low for k in ("decision", "action item", "task", "next step")):
        return "decisions_actions", {}
    if any(k in low for k in ("translate", "hindi", "spanish", "french", "marathi", "subtitle")):
        lang_match = re.search(r"\b(?:into|to)\s+([a-zA-Z]+)\b", query)
        lang = lang_match.group(1) if lang_match else "Hindi"
        return "translate", {"language": lang}
    if any(k in low for k in ("export", "report", "downloadable")):
        return "export_report", {}
    if any(k in low for k in ("summarize", "summary", "overview", "chapters", "key takeaway", "takeaways")):
        return "summarize", {}
    if any(k in low for k in ("slide", "screen", "ocr", "equation", "chart", "graph", "color", "visual", "appears", "shown")):
        return "multimodal_qa", {}
    return "qa", {}


def _orchestrator_node(state: AgentState) -> tuple[AgentState, dict]:
    intent, params = _classify_intent(state.query)
    state.intent = intent
    state.plan = ["orchestrator", "retrieval", "analysis_content", "verification"]
    return state, params


def _retrieval_node(state: AgentState, params: dict) -> AgentState:
    if not state.video_id:
        res, log = invoke_tool(state.run_id, "search_multimodal", {"query": state.query, "limit": 6})
        state.tool_calls.append(log)
        state.evidence.extend(res)
        return state

    meta, log_meta = invoke_tool(state.run_id, "get_video_metadata", {"video_id": state.video_id})
    state.tool_calls.append(log_meta)

    if state.intent in ("summarize", "decisions_actions", "content_generation"):
        summary_data, log = invoke_tool(state.run_id, "generate_summary", {"video_id": state.video_id})
        state.tool_calls.append(log)
        state.evidence.append({"kind": "summary", "data": summary_data, "meta": meta})
    elif state.intent in ("find_highlights", "create_clip", "create_reel"):
        topic = re.sub(
            r"\b(find|the|most|interesting|moments|create|make|extract|clip|clips|highlight|reel|about|for|and|generate|instagram|captions|second|seconds|\d+)\b",
            " ",
            state.query,
            flags=re.IGNORECASE,
        )
        topic = " ".join(topic.split()).strip()
        highlights, log = invoke_tool(
            state.run_id,
            "find_highlights",
            {
                "video_id": state.video_id,
                "topic": topic if len(topic) >= 3 else None,
                "count": params.get("count", 3),
                "target_duration_ms": params.get("duration_ms", 15_000),
            },
        )
        state.tool_calls.append(log)
        state.evidence.extend(highlights)
    elif state.intent == "translate":
        sub_res, log = invoke_tool(
            state.run_id,
            "generate_subtitles",
            {"video_id": state.video_id, "fmt": "srt", "target_language": params.get("language", "Hindi")},
        )
        state.tool_calls.append(log)
        state.evidence.append({"kind": "subtitles", "data": sub_res})
    elif state.intent == "export_report":
        rep_res, log = invoke_tool(state.run_id, "export_report", {"video_id": state.video_id, "fmt": "md"})
        state.tool_calls.append(log)
        state.evidence.append({"kind": "report", "data": rep_res})
    else:
        tool_name = "search_multimodal" if state.intent == "multimodal_qa" else "search_transcript"
        res, log = invoke_tool(state.run_id, tool_name, {"query": state.query, "video_id": state.video_id, "limit": 6})
        state.tool_calls.append(log)
        if not res and tool_name == "search_transcript":
            res, log2 = invoke_tool(state.run_id, "search_multimodal", {"query": state.query, "video_id": state.video_id, "limit": 6})
            state.tool_calls.append(log2)
        state.evidence.extend(res)
    return state


def _synthesis_node(state: AgentState, params: dict) -> AgentState:
    if state.intent in ("qa", "multimodal_qa"):
        if not state.evidence:
            state.answer = "Insufficient evidence: I could not find matching spoken or on-screen moments for that question in the indexed video."
            state.citations = []
            state.status = "completed"
            return state

        citations = [
            {
                "video_id": item.get("video_id") or state.video_id,
                "name": item.get("name", ""),
                "source": item.get("source", "speech"),
                "start_ms": item["start_ms"],
                "end_ms": item["end_ms"],
                "text": item["text"],
            }
            for item in state.evidence[:5]
        ]
        state.citations = citations

        if llm_status()["configured"]:
            llm_ans = complete_json_or_text(
                system_prompt=(
                    "Answer the user's question concisely using ONLY the retrieved video evidence. "
                    "Cite timestamps as [MM:SS]. If evidence is insufficient, say so explicitly."
                ),
                user_prompt=state.query,
                untrusted_evidence=citations,
                expect_json=False,
            )
            if isinstance(llm_ans, str) and llm_ans:
                state.answer = llm_ans
                state.status = "completed"
                return state

        lead = citations[0]
        bullets = "\n".join(
            f"- [{_fmt_ts(c['start_ms'])}] ({c['source']}): {c['text']}"
            for c in citations[:3]
        )
        state.answer = f"Based on the indexed recording at [{_fmt_ts(lead['start_ms'])}]: {lead['text']}\n\nSupporting evidence:\n{bullets}"
        state.status = "completed"
        return state

    if state.intent == "summarize":
        data = state.evidence[0]["data"]
        chapters = data.get("chapters", [])
        takeaways = data.get("takeaways", [])
        state.citations = [
            {
                "video_id": state.video_id,
                "source": "speech",
                "start_ms": t["start_ms"],
                "end_ms": t["end_ms"],
                "text": t["text"],
            }
            for t in takeaways
        ]
        chapter_text = "\n".join(
            f"- [{_fmt_ts(ch['start_ms'])}–{_fmt_ts(ch['end_ms'])}] **{ch['title']}**"
            for ch in chapters
        )
        state.answer = (
            f"**Executive Summary**\n{data.get('executive_summary', '')}\n\n"
            + (f"**Chapters**\n{chapter_text}" if chapter_text else "")
        ).strip()
        state.status = "completed"
        return state

    if state.intent == "decisions_actions":
        data = state.evidence[0]["data"]
        actions = data.get("action_items", [])
        if not actions:
            state.answer = "No explicit decisions or action items were detected in the transcript."
            state.citations = []
        else:
            state.citations = [
                {
                    "video_id": state.video_id,
                    "source": "speech",
                    "start_ms": a["start_ms"],
                    "end_ms": a["end_ms"],
                    "text": a["text"],
                }
                for a in actions
            ]
            state.answer = "Detected decisions and action items:\n" + "\n".join(
                f"- [{_fmt_ts(a['start_ms'])}] {a['text']}" for a in actions
            )
        state.status = "completed"
        return state

    if state.intent == "content_generation":
        content, log = invoke_tool(state.run_id, "generate_content", {"video_id": state.video_id, "platform": "all"})
        state.tool_calls.append(log)
        data = state.evidence[0]["data"]
        state.citations = [
            {
                "video_id": state.video_id,
                "source": "speech",
                "start_ms": t["start_ms"],
                "end_ms": t["end_ms"],
                "text": t["text"],
            }
            for t in data.get("takeaways", [])[:3]
        ]
        state.answer = (
            f"**Suggested Title:** {content.get('title', '')}\n\n"
            f"**YouTube Description:**\n{content.get('youtube_description', '')}\n\n"
            f"**Instagram Caption:**\n{content.get('instagram_caption', '')}"
        )
        state.status = "completed"
        return state

    if state.intent in ("find_highlights", "create_clip", "create_reel"):
        if not state.evidence:
            state.answer = "No matching highlight segments were found within the recording."
            state.citations = []
            state.status = "completed"
            return state

        video = get_video(state.video_id)
        dur = video["duration_ms"] if video else 0
        proposed_clips = []
        citations = []
        for idx, h in enumerate(state.evidence):
            s = max(0, int(h["start_ms"]))
            e = min(dur, int(h["end_ms"]))
            if e - s < 100 and dur >= 100:
                e = min(dur, s + min(5000, dur - s))
            ev = h["evidence"]
            proposed_clips.append({
                "index": idx + 1,
                "start_ms": s,
                "end_ms": e,
                "score": h.get("score", 0.5),
                "caption": f"{ev['text']} ({_fmt_ts(s)}–{_fmt_ts(e)})",
            })
            citations.append({
                "video_id": state.video_id,
                "source": "speech",
                "start_ms": ev["start_ms"],
                "end_ms": ev["end_ms"],
                "text": ev["text"],
            })
        state.citations = citations
        lines = "\n".join(
            f"- Clip {c['index']}: [{_fmt_ts(c['start_ms'])}–{_fmt_ts(c['end_ms'])}] (editorial score {c['score']}) — {c['caption']}"
            for c in proposed_clips
        )
        note = "Note: Editorial scores reflect semantic centrality and topic relevance, not audience engagement guarantees."
        if state.intent in ("create_clip", "create_reel"):
            state.proposed_action = {
                "type": "render_reel" if state.intent == "create_reel" else "render_clips",
                "video_id": state.video_id,
                "aspect_ratio": "16:9",
                "burn_captions": False,
                "clips": proposed_clips,
            }
            state.answer = f"Prepared {len(proposed_clips)} candidate clip(s) for review. Approve below to render with FFmpeg:\n{lines}\n\n_{note}_"
            state.status = "awaiting_approval"
        else:
            state.answer = f"Recommended editorial highlights:\n{lines}\n\n_{note}_"
            state.status = "completed"
        return state

    if state.intent == "translate":
        sub = state.evidence[0]["data"]
        if sub.get("provider_required"):
            state.answer = f"{sub.get('message', '')}\n\nSource SRT preview:\n```\n{sub['subtitle_text'][:500]}\n```"
        else:
            state.answer = f"Translated subtitles ({sub['language']}):\n```\n{sub['subtitle_text'][:1000]}\n```"
        state.status = "completed"
        return state

    if state.intent == "export_report":
        rep = state.evidence[0]["data"]
        state.answer = f"Report ready for download at `{rep['url']}`.\n\nPreview:\n{rep['preview']}"
        state.status = "completed"
        return state

    state.status = "completed"
    return state


def _verification_node(state: AgentState) -> AgentState:
    notes = []
    valid_citations = []
    for c in state.citations:
        vid = c.get("video_id") or state.video_id
        video = get_video(vid) if vid else None
        dur = video["duration_ms"] if video else None
        if dur is not None and not (0 <= c["start_ms"] <= c["end_ms"] <= dur):
            notes.append(f"Dropped out-of-bounds citation {c['start_ms']}-{c['end_ms']}.")
            continue
        valid_citations.append(c)

    if len(valid_citations) != len(state.citations):
        state.retries += 1
        state.citations = valid_citations

    if state.proposed_action and state.video_id:
        video = get_video(state.video_id)
        dur = video["duration_ms"] if video else 0
        valid_clips = []
        for clip in state.proposed_action.get("clips", []):
            s = max(0, int(clip["start_ms"]))
            e = min(dur, int(clip["end_ms"]))
            if e - s > 120_000:
                e = s + 120_000
            if 100 <= e - s <= 120_000 and e <= dur:
                clip["start_ms"] = s
                clip["end_ms"] = e
                valid_clips.append(clip)
            else:
                notes.append(f"Clip {s}-{e} did not fit duration bounds.")
        state.proposed_action["clips"] = valid_clips
        if not valid_clips:
            state.proposed_action = None
            state.status = "failed"
            state.answer = "Could not verify a valid clip interval within this recording's bounds."

    state.verification = {
        "passed": state.status != "failed",
        "checked_citations": len(state.citations),
        "retries": state.retries,
        "notes": notes,
    }
    return state


def run_copilot(query: str, video_id: str | None = None, conversation_id: str | None = None) -> dict:
    now = int(time.time())
    conv_id = conversation_id or str(uuid4())
    run_id = str(uuid4())
    title = query[:80]

    with database() as db:
        existing_conv = db.execute("SELECT id FROM conversations WHERE id=?", (conv_id,)).fetchone()
        if not existing_conv:
            db.execute(
                "INSERT INTO conversations (id, video_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (conv_id, video_id, title, now, now),
            )
        else:
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
        db.execute(
            """INSERT INTO messages (id, conversation_id, role, content, citations_json, created_at)
               VALUES (?, ?, 'user', ?, '[]', ?)""",
            (str(uuid4()), conv_id, query, now),
        )
        db.execute(
            """INSERT INTO agent_runs (
                   id, conversation_id, video_id, query, intent, status,
                   answer, citations_json, proposed_action_json, verification_json,
                   execution_state_json, created_at, updated_at
               ) VALUES (?, ?, ?, ?, 'qa', 'running', '', '[]', NULL, '{}', '{}', ?, ?)""",
            (run_id, conv_id, video_id, query, now, now),
        )

    state = AgentState(run_id=run_id, conversation_id=conv_id, query=query, video_id=video_id)
    state, params = _orchestrator_node(state)
    state = _retrieval_node(state, params)
    state = _synthesis_node(state, params)
    state = _verification_node(state)

    done_at = int(time.time())
    msg_id = str(uuid4())
    with database() as db:
        db.execute(
            """UPDATE agent_runs SET
                   intent=?, status=?, answer=?, citations_json=?,
                   proposed_action_json=?, verification_json=?, execution_state_json=?, updated_at=?
               WHERE id=?""",
            (
                state.intent,
                state.status,
                state.answer,
                json.dumps(state.citations, ensure_ascii=False),
                json.dumps(state.proposed_action, ensure_ascii=False) if state.proposed_action else None,
                json.dumps(state.verification, ensure_ascii=False),
                json.dumps({"plan": state.plan, "tool_calls": state.tool_calls}, ensure_ascii=False),
                done_at,
                run_id,
            ),
        )
        db.execute(
            """INSERT INTO messages (id, conversation_id, role, content, citations_json, created_at)
               VALUES (?, ?, 'assistant', ?, ?, ?)""",
            (msg_id, conv_id, state.answer, json.dumps(state.citations, ensure_ascii=False), done_at),
        )

    return {
        "run_id": run_id,
        "conversation_id": conv_id,
        "intent": state.intent,
        "status": state.status,
        "answer": state.answer,
        "citations": state.citations,
        "proposed_action": state.proposed_action,
        "verification": state.verification,
        "tool_calls": state.tool_calls,
    }


def approve_agent_run(
    run_id: str,
    approved: bool = True,
    aspect_ratio: str = "16:9",
    burn_captions: bool = False,
) -> dict:
    with database() as db:
        row = db.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise ValueError("Agent run not found.")
    if row["status"] != "awaiting_approval":
        raise ValueError("Agent run is not awaiting approval.")

    now = int(time.time())
    if not approved:
        with database() as db:
            db.execute(
                "UPDATE agent_runs SET status='rejected', answer=?, updated_at=? WHERE id=?",
                ("Proposed operation was cancelled by user.", now, run_id),
            )
            db.execute(
                """INSERT INTO messages (id, conversation_id, role, content, citations_json, created_at)
                   VALUES (?, ?, 'assistant', ?, '[]', ?)""",
                (str(uuid4()), row["conversation_id"], "Cancelled proposed clip rendering.", now),
            )
        return {"run_id": run_id, "status": "rejected", "rendered": []}

    action = json.loads(row["proposed_action_json"] or "{}")
    video_id = action["video_id"]
    clips = action.get("clips", [])
    if action.get("type") == "render_reel" and len(clips) >= 2:
        reel = execute_approved_reel(run_id, video_id, clips, aspect_ratio=aspect_ratio, burn_captions=burn_captions)
        rendered = [reel]
        summary_msg = f"Rendered highlight reel ({_fmt_ts(reel['duration_ms'])}): {reel['url']}"
    else:
        rendered = execute_approved_clips(run_id, video_id, clips, aspect_ratio=aspect_ratio, burn_captions=burn_captions)
        summary_msg = f"Rendered {len(rendered)} approved clip(s)."

    with database() as db:
        db.execute(
            "UPDATE agent_runs SET status='completed', answer=?, updated_at=? WHERE id=?",
            (summary_msg, now, run_id),
        )
        db.execute(
            """INSERT INTO messages (id, conversation_id, role, content, citations_json, created_at)
               VALUES (?, ?, 'assistant', ?, '[]', ?)""",
            (str(uuid4()), row["conversation_id"], summary_msg, now),
        )
    return {"run_id": run_id, "status": "completed", "answer": summary_msg, "rendered": rendered}
