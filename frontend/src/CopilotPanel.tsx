import { useState } from "react";
import type { FormEvent } from "react";
import {
  Bot, CheckCircle2, LoaderCircle, Play, Scissors, Send, ShieldCheck, Sparkles, Wrench, XCircle,
} from "lucide-react";
import { message, request, timecode } from "./api";
import type { CopilotCitation, CopilotResponse } from "./api";

type ChatEntry = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations?: CopilotCitation[];
  run?: CopilotResponse;
  rendered?: { url: string; start_ms?: number; end_ms?: number; aspect_ratio?: string }[];
  actionDone?: "approved" | "rejected";
};

const QUICK_PROMPTS = [
  "Summarize this video",
  "Find key moments and create a clip",
  "Generate YouTube description and tags",
  "What decisions or action items were mentioned?",
  "Translate subtitles into Hindi",
];

export function CopilotPanel({
  videoId,
  seek,
  onClipCreated,
}: {
  videoId?: string;
  seek?: (ms: number) => void;
  onClipCreated?: () => void;
}) {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [aspectRatio, setAspectRatio] = useState<"16:9" | "9:16" | "1:1">("16:9");
  const [burnCaptions, setBurnCaptions] = useState(false);
  const [error, setError] = useState("");

  async function ask(text: string) {
    const clean = text.trim();
    if (!clean || busy) return;
    setBusy(true);
    setError("");
    const userId = "u-" + Date.now();
    setEntries((prev) => [...prev, { id: userId, role: "user", content: clean }]);
    setPrompt("");
    try {
      const res = await request<CopilotResponse>("/copilot/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: clean,
          video_id: videoId ?? null,
          conversation_id: conversationId,
        }),
      });
      setConversationId(res.conversation_id);
      setEntries((prev) => [
        ...prev,
        {
          id: res.run_id,
          role: "assistant",
          content: res.answer,
          citations: res.citations,
          run: res,
        },
      ]);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void ask(prompt);
  }

  async function handleApproval(entryId: string, runId: string, approved: boolean) {
    if (approvingId) return;
    setApprovingId(runId);
    setError("");
    try {
      const res = await request<{
        status: string;
        answer?: string;
        rendered: { url: string; start_ms?: number; end_ms?: number; aspect_ratio?: string }[];
      }>(`/agent-runs/${runId}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          approved,
          aspect_ratio: aspectRatio,
          burn_captions: burnCaptions,
        }),
      });
      setEntries((prev) =>
        prev.map((item) =>
          item.id === entryId
            ? {
                ...item,
                actionDone: approved ? "approved" : "rejected",
                rendered: res.rendered,
              }
            : item
        )
      );
      if (approved && onClipCreated) onClipCreated();
    } catch (e) {
      setError(message(e));
    } finally {
      setApprovingId(null);
    }
  }

  function jumpToCitation(c: CopilotCitation) {
    if (seek) {
      seek(c.start_ms);
    } else if (c.video_id) {
      window.location.hash = `/videos/${c.video_id}?t=${c.start_ms}`;
    }
  }

  return (
    <div className="copilot-shell">
      <div className="copilot-prompts" aria-label="Quick AI Copilot instructions">
        {QUICK_PROMPTS.map((q) => (
          <button
            key={q}
            type="button"
            className="chip-button"
            disabled={busy}
            onClick={() => void ask(q)}
          >
            <Sparkles size={12} /> {q}
          </button>
        ))}
      </div>

      <div className="copilot-feed" aria-live="polite">
        {entries.length === 0 && (
          <div className="copilot-empty">
            <Bot size={26} />
            <p>
              Ask questions, request summaries, locate visual moments, generate social posts, or ask Copilot to propose & render clips.
            </p>
          </div>
        )}

        {entries.map((entry) => (
          <div key={entry.id} className={`copilot-msg ${entry.role}`}>
            <div className="copilot-msg-head">
              <strong>{entry.role === "user" ? "You" : "VISION Copilot"}</strong>
              {entry.run && (
                <span className="verify-badge" title="Evidence and bounds verification">
                  <ShieldCheck size={12} />
                  {entry.run.verification?.passed ? "Verified" : "Checked"}
                  {entry.run.intent ? ` · ${entry.run.intent}` : ""}
                </span>
              )}
            </div>
            <div className="copilot-body">{entry.content}</div>

            {entry.run && entry.run.tool_calls?.length > 0 && (
              <details className="tool-trace">
                <summary>
                  <Wrench size={12} /> Tool execution ({entry.run.tool_calls.length})
                </summary>
                <ul>
                  {entry.run.tool_calls.map((tc) => (
                    <li key={tc.id}>
                      <code>{tc.tool}()</code> · {tc.status} · {tc.duration_ms}ms
                    </li>
                  ))}
                </ul>
              </details>
            )}

            {entry.citations && entry.citations.length > 0 && (
              <div className="citation-list">
                {entry.citations.map((c, idx) => (
                  <button
                    key={idx}
                    type="button"
                    className="citation-chip"
                    onClick={() => jumpToCitation(c)}
                  >
                    <Play size={11} />
                    <span>{timecode(c.start_ms)}</span>
                    <small>{c.source || "speech"}</small>
                    <em>{c.text.slice(0, 72)}{c.text.length > 72 ? "…" : ""}</em>
                  </button>
                ))}
              </div>
            )}

            {entry.run?.proposed_action && !entry.actionDone && (
              <div className="approval-card">
                <div className="approval-title">
                  <Scissors size={14} /> Proposed FFmpeg render ({entry.run.proposed_action.clips.length} segment
                  {entry.run.proposed_action.clips.length > 1 ? "s" : ""})
                </div>
                <div className="approval-options">
                  <label>
                    Aspect
                    <select
                      value={aspectRatio}
                      onChange={(e) => setAspectRatio(e.target.value as "16:9" | "9:16" | "1:1")}
                    >
                      <option value="16:9">16:9 Landscape</option>
                      <option value="9:16">9:16 Vertical</option>
                      <option value="1:1">1:1 Square</option>
                    </select>
                  </label>
                  <label className="checkbox-inline">
                    <input
                      type="checkbox"
                      checked={burnCaptions}
                      onChange={(e) => setBurnCaptions(e.target.checked)}
                    />
                    Burn captions
                  </label>
                </div>
                <div className="approval-actions">
                  <button
                    type="button"
                    className="primary"
                    disabled={approvingId === entry.run.run_id}
                    onClick={() => void handleApproval(entry.id, entry.run!.run_id, true)}
                  >
                    {approvingId === entry.run.run_id ? (
                      <LoaderCircle className="spin" size={14} />
                    ) : (
                      <CheckCircle2 size={14} />
                    )}{" "}
                    Approve & render
                  </button>
                  <button
                    type="button"
                    className="subtle"
                    disabled={approvingId === entry.run.run_id}
                    onClick={() => void handleApproval(entry.id, entry.run!.run_id, false)}
                  >
                    <XCircle size={14} /> Cancel
                  </button>
                </div>
              </div>
            )}

            {entry.actionDone === "approved" && entry.rendered && (
              <div className="rendered-links">
                {entry.rendered.map((r, i) => (
                  <a key={i} className="cite" href={r.url} download>
                    Download rendered MP4 #{i + 1}
                  </a>
                ))}
              </div>
            )}
          </div>
        ))}
        {busy && (
          <p className="hint">
            <LoaderCircle className="spin" size={14} /> Orchestrating tools & verifying evidence…
          </p>
        )}
      </div>

      {error && <p className="notice" role="alert">{error}</p>}

      <form className="copilot-form" onSubmit={handleSubmit}>
        <input
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder={
            videoId
              ? "Ask Copilot about this video or request clips…"
              : "Ask Copilot across your library…"
          }
          maxLength={1000}
          disabled={busy}
        />
        <button className="primary" type="submit" disabled={busy || !prompt.trim()}>
          {busy ? <LoaderCircle className="spin" size={15} /> : <Send size={15} />} Send
        </button>
      </form>
    </div>
  );
}
