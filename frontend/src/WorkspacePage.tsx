import { useCallback, useEffect, useRef, useState } from "react";
import {
  AudioLines, Bot, Check, ChevronRight, CircleAlert, Clock3, Edit3, Film,
  Keyboard, Library, LoaderCircle, Save, Sparkles,
} from "lucide-react";
import { api, message, recordingTitle, request, timecode } from "./api";
import type { Detail, InsightsPayload, Match } from "./api";
import { CopilotPanel } from "./CopilotPanel";
import { EvidenceSearch } from "./SearchWidget";
import { Studio } from "./Studio";

const pending = (v: Detail) => v.status === "queued" || v.status === "processing";

function StatusBadge({ video }: { video: Detail }) {
  const Icon = video.status === "ready" ? Check : video.status === "failed" ? CircleAlert : Clock3;
  return (
    <span className={"status " + video.status}>
      <Icon size={14} />
      {video.status === "failed" ? "Failed" : video.stage}
    </span>
  );
}

export function WorkspacePage({ id, at }: { id: string; at: number | null }) {
  const [video, setVideo] = useState<Detail | null>(null);
  const [insights, setInsights] = useState<InsightsPayload | null>(null);
  const [searchMatches, setSearchMatches] = useState<Match[]>([]);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [position, setPosition] = useState(0);
  const [rightTab, setRightTab] = useState<"Transcript" | "Screen & visual" | "AI Copilot">("Transcript");

  // Controlled clip selection markers synced with Studio + keyboard shortcuts I/O
  const [clipStart, setClipStart] = useState("0");
  const [clipEnd, setClipEnd] = useState("10");

  // Editable transcript state
  const [editingTranscript, setEditingTranscript] = useState(false);
  const [draftTranscript, setDraftTranscript] = useState<{ start_ms: number; end_ms: number; text: string; speaker?: string }[]>([]);
  const [savingTranscript, setSavingTranscript] = useState(false);

  // Similar visual frames lookup
  const [similarTime, setSimilarTime] = useState<number | null>(null);
  const [similarFrames, setSimilarFrames] = useState<{ time_ms: number; similarity: number; text: string }[]>([]);

  const [showShortcuts, setShowShortcuts] = useState(false);

  const player = useRef<HTMLVideoElement>(null);
  const deferredSeek = useRef<number | null>(at);
  const previewEnd = useRef<number | null>(null);
  const loadAgain = () => setRevision((n) => n + 1);

  useEffect(() => {
    const controller = new AbortController();
    let timer = 0;
    async function refresh() {
      try {
        const v = await request<Detail>("/videos/" + id, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setVideo(v);
        setClipEnd((prev) =>
          prev === "10" ? String(Math.min(30_000, v.duration_ms) / 1000) : prev
        );
        setError("");
        if (pending(v) || (v.status === "ready" && ["queued", "processing"].includes(v.screen_status))) {
          timer = window.setTimeout(refresh, 1250);
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id, revision]);

  const seek = useCallback((ms: number) => {
    previewEnd.current = null;
    const el = player.current;
    if (!el) return;
    if (el.readyState < 1) {
      deferredSeek.current = ms;
      el.load();
      return;
    }
    el.currentTime = ms / 1000;
    setPosition(ms);
    void el.play().catch(() => {});
  }, []);

  const preview = useCallback(
    (start: number, end: number) => {
      seek(start);
      previewEnd.current = end;
    },
    [seek]
  );

  // Keyboard shortcuts when focus is not inside an input/textarea/select
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      const el = player.current;
      if (e.key === " " && el) {
        e.preventDefault();
        if (el.paused) void el.play().catch(() => {});
        else el.pause();
      } else if (e.key.toLowerCase() === "j" && el) {
        e.preventDefault();
        seek(Math.max(0, el.currentTime * 1000 - 5000));
      } else if (e.key.toLowerCase() === "l" && el && video) {
        e.preventDefault();
        seek(Math.min(video.duration_ms, el.currentTime * 1000 + 5000));
      } else if (e.key.toLowerCase() === "i" && el) {
        e.preventDefault();
        setClipStart(String(Math.round(el.currentTime * 1000) / 1000));
      } else if (e.key.toLowerCase() === "o" && el && video) {
        e.preventDefault();
        setClipEnd(String(Math.min(video.duration_ms, Math.round(el.currentTime * 1000)) / 1000));
      } else if (e.key === "/") {
        e.preventDefault();
        document.getElementById("workspace-search-input")?.focus();
      } else if (e.key === "?") {
        e.preventDefault();
        setShowShortcuts((s) => !s);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [seek, video]);

  async function retry(screen = false) {
    try {
      await request("/videos/" + id + (screen ? "/screen/retry" : "/retry"), { method: "POST" });
      loadAgain();
    } catch (e) {
      setError(message(e));
    }
  }

  async function saveTranscript() {
    if (!video || savingTranscript) return;
    setSavingTranscript(true);
    try {
      const updated = await request<Detail>("/videos/" + id + "/transcript", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ segments: draftTranscript }),
      });
      setVideo(updated);
      setEditingTranscript(false);
    } catch (e) {
      setError(message(e));
    } finally {
      setSavingTranscript(false);
    }
  }

  async function findSimilar(timeMs: number) {
    setSimilarTime(timeMs);
    try {
      const res = await request<{ matches: { time_ms: number; similarity: number; text: string }[] }>(
        `/videos/${id}/frames/${timeMs}/similar`
      );
      setSimilarFrames(res.matches);
    } catch {
      setSimilarFrames([]);
    }
  }

  const dur = Math.max(1, video?.duration_ms ?? 1);
  const clipStartPct = Math.max(0, Math.min(100, (Number(clipStart) * 1000 / dur) * 100));
  const clipEndPct = Math.max(clipStartPct, Math.min(100, (Number(clipEnd) * 1000 / dur) * 100));
  const playheadPct = Math.max(0, Math.min(100, (position / dur) * 100));

  return (
    <>
      <div className="row-between breadcrumb-bar">
        <div className="breadcrumb">
          <a href="#/library">
            <Library size={15} /> Video library
          </a>
          <ChevronRight size={13} /> Recording workspace
        </div>
        <button
          type="button"
          className="subtle compact"
          onClick={() => setShowShortcuts((s) => !s)}
        >
          <Keyboard size={14} /> Shortcuts
        </button>
      </div>

      {showShortcuts && (
        <div className="panel shortcut-banner">
          <span><code>Space</code> Play / Pause</span>
          <span><code>J</code> / <code>L</code> -5s / +5s</span>
          <span><code>I</code> / <code>O</code> Set Clip In / Out</span>
          <span><code>/</code> Focus Search</span>
          <span><code>?</code> Toggle Help</span>
        </div>
      )}

      {error && (
        <div className="notice" role="alert">
          <CircleAlert size={18} />
          <span>{error}</span>
          <button className="subtle compact" onClick={loadAgain}>
            Reload
          </button>
        </div>
      )}

      {!video && !error && <p className="empty">Opening recording…</p>}

      {video && (
        <>
          <div className="work-title">
            <div>
              <h1>{recordingTitle(video)}</h1>
              <p className="hint">
                {video.width ? `${video.width}×${video.height} · ` : ""}
                {video.fps ? `${video.fps} fps · ` : ""}
                {video.language ? `Lang: ${video.language.toUpperCase()} · ` : ""}
                Project: {video.project || "Default"}
              </p>
            </div>
            <StatusBadge video={video} />
          </div>

          <div className="work-grid">
            <div className="left-pane">
              <section className="panel player-panel">
                <video
                  ref={player}
                  controls
                  preload="metadata"
                  src={api + "/videos/" + id + "/media"}
                  onLoadedMetadata={() => {
                    if (deferredSeek.current !== null) {
                      const ms = deferredSeek.current;
                      deferredSeek.current = null;
                      const end = previewEnd.current;
                      seek(Math.min(ms, video.duration_ms));
                      previewEnd.current = end;
                    }
                  }}
                  onTimeUpdate={(e) => {
                    const el = e.currentTarget;
                    if (previewEnd.current !== null && el.currentTime * 1000 >= previewEnd.current) {
                      const end = previewEnd.current;
                      previewEnd.current = null;
                      el.pause();
                      el.currentTime = end / 1000;
                    }
                    setPosition(el.currentTime * 1000);
                  }}
                  aria-label={video.name}
                >
                  {video.status === "ready" && video.segments.length > 0 && (
                    <track
                      kind="captions"
                      label="Transcript"
                      src={api + "/videos/" + id + "/exports/vtt"}
                    />
                  )}
                </video>

                {/* Interactive Timeline Marker Bar */}
                <div className="timeline-wrap" aria-label="Video intelligence timeline markers">
                  <div
                    className="timeline-track"
                    onClick={(e) => {
                      const rect = e.currentTarget.getBoundingClientRect();
                      const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
                      seek(Math.round(ratio * video.duration_ms));
                    }}
                  >
                    <div
                      className="timeline-clip-range"
                      style={{ left: `${clipStartPct}%`, width: `${Math.max(1, clipEndPct - clipStartPct)}%` }}
                      title="Active clip selection"
                    />
                    <div className="timeline-playhead" style={{ left: `${playheadPct}%` }} />
                    {insights?.chapters.map((ch, idx) => (
                      <button
                        key={"ch-" + idx}
                        type="button"
                        className="marker chapter-marker"
                        style={{ left: `${(ch.start_ms / dur) * 100}%` }}
                        title={`Chapter: ${ch.title} (${timecode(ch.start_ms)})`}
                        onClick={(e) => {
                          e.stopPropagation();
                          seek(ch.start_ms);
                        }}
                      />
                    ))}
                    {insights?.highlights.map((h, idx) => (
                      <button
                        key={"hl-" + idx}
                        type="button"
                        className="marker highlight-marker"
                        style={{ left: `${(h.start_ms / dur) * 100}%` }}
                        title={`Highlight (${timecode(h.start_ms)})`}
                        onClick={(e) => {
                          e.stopPropagation();
                          seek(h.start_ms);
                        }}
                      />
                    ))}
                    {video.scenes?.map((sc, idx) => (
                      <button
                        key={"sc-" + idx}
                        type="button"
                        className="marker scene-marker"
                        style={{ left: `${(sc.start_ms / dur) * 100}%` }}
                        title={`${sc.label} (${timecode(sc.start_ms)})`}
                        onClick={(e) => {
                          e.stopPropagation();
                          seek(sc.start_ms);
                        }}
                      />
                    ))}
                    {searchMatches.map((m, idx) => (
                      <button
                        key={"sm-" + idx}
                        type="button"
                        className="marker search-marker"
                        style={{ left: `${(m.start_ms / dur) * 100}%` }}
                        title={`Search match (${timecode(m.start_ms)})`}
                        onClick={(e) => {
                          e.stopPropagation();
                          seek(m.start_ms);
                        }}
                      />
                    ))}
                  </div>
                  <div className="timeline-legend">
                    <span><i className="dot chapter" /> Chapters</span>
                    <span><i className="dot highlight" /> Highlights</span>
                    <span><i className="dot scene" /> Scenes</span>
                    <span><i className="dot search" /> Search hits</span>
                    <span className="ml-auto">{timecode(position)} / {timecode(video.duration_ms)}</span>
                  </div>
                </div>

                <div className="player-foot">
                  <span>
                    <Film size={16} /> Source video
                  </span>
                  <span>
                    {timecode(video.duration_ms)} · {video.mime.split("/")[1].toUpperCase()}
                  </span>
                </div>
              </section>

              <EvidenceSearch video={video} seek={seek} onMatches={setSearchMatches} />

              {video.status === "ready" && (
                <Studio
                  id={id}
                  duration={video.duration_ms}
                  position={position}
                  seek={seek}
                  preview={preview}
                  startValue={clipStart}
                  endValue={clipEnd}
                  onStartChange={setClipStart}
                  onEndChange={setClipEnd}
                  onInsightsLoaded={setInsights}
                />
              )}
            </div>

            <section className="panel transcript">
              <header className="section-heading">
                <h2>
                  {rightTab === "AI Copilot" ? <Bot size={20} /> : <AudioLines size={20} />}
                  {rightTab === "AI Copilot" ? "Agentic Copilot" : "Source evidence"}
                </h2>
                {rightTab === "Transcript" && video.status === "ready" && video.segments.length > 0 && (
                  <button
                    type="button"
                    className="subtle compact"
                    onClick={() => {
                      if (editingTranscript) {
                        setEditingTranscript(false);
                      } else {
                        setDraftTranscript(
                          (video.speaker_segments || video.segments).map((s) => ({
                            start_ms: s.start_ms,
                            end_ms: s.end_ms,
                            text: s.text,
                            speaker: "speaker" in s ? String(s.speaker) : "Speaker 1",
                          }))
                        );
                        setEditingTranscript(true);
                      }
                    }}
                  >
                    <Edit3 size={13} /> {editingTranscript ? "Cancel" : "Edit"}
                  </button>
                )}
              </header>

              <div className="tool-tabs">
                {(["Transcript", "Screen & visual", "AI Copilot"] as const).map((label) => (
                  <button
                    key={label}
                    aria-pressed={label === rightTab}
                    onClick={() => setRightTab(label)}
                  >
                    {label === "AI Copilot" && <Sparkles size={13} />} {label}
                  </button>
                ))}
              </div>

              {pending(video) && rightTab !== "AI Copilot" && (
                <div className="transcript-state" role="status">
                  <LoaderCircle className="spin" size={24} />
                  <h3>{video.stage}</h3>
                  <p>The transcript and AI insights will appear here shortly.</p>
                </div>
              )}

              {video.status === "failed" && rightTab !== "AI Copilot" && (
                <div className="transcript-state">
                  <CircleAlert />
                  <h3>Processing stopped</h3>
                  <p>{video.error}</p>
                  <button className="subtle" onClick={() => void retry()}>
                    Retry processing
                  </button>
                </div>
              )}

              {rightTab === "Transcript" && video.status === "ready" && (
                <>
                  {!video.segments.length && <p className="empty">No speech detected.</p>}
                  {editingTranscript ? (
                    <div className="transcript-editor">
                      {draftTranscript.map((s, idx) => (
                        <div className="transcript-edit-row" key={idx}>
                          <time>{timecode(s.start_ms)}</time>
                          <textarea
                            rows={2}
                            value={s.text}
                            onChange={(e) =>
                              setDraftTranscript((prev) =>
                                prev.map((item, i) =>
                                  i === idx ? { ...item, text: e.target.value } : item
                                )
                              )
                            }
                          />
                        </div>
                      ))}
                      <div className="exports">
                        <button
                          type="button"
                          className="primary"
                          disabled={savingTranscript}
                          onClick={() => void saveTranscript()}
                        >
                          <Save size={14} /> {savingTranscript ? "Saving…" : "Save transcript"}
                        </button>
                      </div>
                    </div>
                  ) : (
                    video.segments.map((s, i) => {
                      const speaker = video.speaker_segments?.[i]?.speaker;
                      return (
                        <button
                          key={i}
                          className={
                            "segment" +
                            (position >= s.start_ms && position < s.end_ms ? " active" : "")
                          }
                          onClick={() => seek(s.start_ms)}
                        >
                          <time>{timecode(s.start_ms)}</time>
                          <span>
                            {speaker && <small className="speaker-tag">{speaker} · </small>}
                            {s.text}
                          </span>
                        </button>
                      );
                    })
                  )}
                </>
              )}

              {rightTab === "Screen & visual" && video.status === "ready" && (
                <>
                  {video.screen_status === "failed" ? (
                    <div className="transcript-state">
                      <p>Screen text & visual indexing failed.</p>
                      <button className="subtle" onClick={() => void retry(true)}>
                        Retry visual indexing
                      </button>
                    </div>
                  ) : video.screen_status !== "ready" ? (
                    <p className="empty" role="status">
                      Reading OCR text and visual scene descriptors…
                    </p>
                  ) : video.frames.length === 0 ? (
                    <p className="empty">No sampled frames available.</p>
                  ) : (
                    <>
                      {video.scenes && video.scenes.length > 0 && (
                        <div className="scenes-strip">
                          {video.scenes.map((sc) => (
                            <button
                              key={sc.position}
                              type="button"
                              className="pill scene-pill"
                              onClick={() => seek(sc.start_ms)}
                            >
                              {sc.label} ({timecode(sc.start_ms)})
                            </button>
                          ))}
                        </div>
                      )}
                      {video.frames.map((f) => (
                        <div key={f.time_ms} className="frame-card">
                          <button
                            className="frame-evidence"
                            onClick={() => seek(f.time_ms)}
                          >
                            <img
                              src={api + "/videos/" + id + "/frames/" + f.time_ms}
                              alt=""
                              loading="lazy"
                            />
                            <span>
                              <time>{timecode(f.time_ms)}</time>
                              {f.text || f.visual_summary || "No legible text in this frame."}
                              {f.visual_tags && f.visual_tags.length > 0 && (
                                <div className="tag-row compact-tags">
                                  {f.visual_tags.slice(0, 4).map((tag) => (
                                    <small key={tag} className="pill">
                                      {tag}
                                    </small>
                                  ))}
                                </div>
                              )}
                            </span>
                          </button>
                          <div className="frame-actions">
                            <button
                              type="button"
                              className="evidence-link"
                              onClick={() => void findSimilar(f.time_ms)}
                            >
                              Find visually similar frames
                            </button>
                          </div>
                          {similarTime === f.time_ms && similarFrames.length > 0 && (
                            <div className="similar-strip">
                              {similarFrames.map((sf) => (
                                <button
                                  key={sf.time_ms}
                                  type="button"
                                  className="similar-chip"
                                  onClick={() => seek(sf.time_ms)}
                                >
                                  <img
                                    src={api + "/videos/" + id + "/frames/" + sf.time_ms}
                                    alt=""
                                  />
                                  <span>
                                    {timecode(sf.time_ms)} ({Math.round(sf.similarity * 100)}%)
                                  </span>
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                    </>
                  )}
                </>
              )}

              {rightTab === "AI Copilot" && (
                video.status === "ready" ? (
                  <CopilotPanel
                    videoId={id}
                    seek={seek}
                    onClipCreated={loadAgain}
                  />
                ) : (
                  <p className="empty">AI Copilot becomes active once transcription completes.</p>
                )
              )}
            </section>
          </div>
        </>
      )}
    </>
  );
}
