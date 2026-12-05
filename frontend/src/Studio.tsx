import { useEffect, useState } from "react";
import {
  BookOpen, Check, Copy, Download, Edit3, Film, Globe, Layers, Play, Plus, RefreshCw, Scissors, Sparkles, Trash2,
} from "lucide-react";
import { api, message, request, timecode } from "./api";
import type { Chapter, InsightsPayload } from "./api";

type Selection = { start_ms: number; end_ms: number };
type SubtitleFormat = "srt" | "vtt";
type TranslatedSubtitles = { language: string; files: Record<SubtitleFormat, string> };

export function Studio({
  id,
  duration,
  position,
  seek,
  preview,
  startValue,
  endValue,
  onStartChange,
  onEndChange,
  onInsightsLoaded,
  initialTab = "Overview",
}: {
  id: string;
  duration: number;
  position: number;
  seek: (ms: number) => void;
  preview: (start: number, end: number) => void;
  startValue?: string;
  endValue?: string;
  onStartChange?: (val: string) => void;
  onEndChange?: (val: string) => void;
  onInsightsLoaded?: (insights: InsightsPayload) => void;
  initialTab?: "Overview" | "Chapters" | "Clip studio" | "Social";
}) {
  const [tab, setTab] = useState<string>(initialTab);
  const [insights, setInsights] = useState<InsightsPayload | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);

  const [localStart, setLocalStart] = useState("0");
  const [localEnd, setLocalEnd] = useState(String(Math.min(30_000, duration) / 1000));
  const start = startValue ?? localStart;
  const end = endValue ?? localEnd;
  const setStart = onStartChange ?? setLocalStart;
  const setEnd = onEndChange ?? setLocalEnd;

  const [aspectRatio, setAspectRatio] = useState<"16:9" | "9:16" | "1:1">("16:9");
  const [burnCaptions, setBurnCaptions] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [clip, setClip] = useState("");
  const [error, setError] = useState("");

  // Highlight reel builder
  const [reelTitle, setReelTitle] = useState("Highlight reel");
  const [reelSegments, setReelSegments] = useState<Selection[]>([]);
  const [renderingReel, setRenderingReel] = useState(false);
  const [reelUrl, setReelUrl] = useState("");

  // Editable chapters
  const [editingChapters, setEditingChapters] = useState(false);
  const [draftChapters, setDraftChapters] = useState<Chapter[]>([]);
  const [savingChapters, setSavingChapters] = useState(false);

  // Translation & copy feedback
  const [targetLang, setTargetLang] = useState("Hindi");
  const [translating, setTranslating] = useState(false);
  const [translationNote, setTranslationNote] = useState("");
  const [translation, setTranslation] = useState<TranslatedSubtitles | null>(null);
  const [copiedKey, setCopiedKey] = useState("");

  const root = "/videos/" + id;

  useEffect(() => {
    const controller = new AbortController();
    setLoadError("");
    request<InsightsPayload>(root + "/insights", { signal: controller.signal })
      .then((data) => {
        setInsights(data);
        setDraftChapters(data.chapters);
        onInsightsLoaded?.(data);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setLoadError(message(e));
      });
    return () => controller.abort();
  }, [root, attempt]);

  function select(range: Selection) {
    setStart(String(range.start_ms / 1000));
    setEnd(String(range.end_ms / 1000));
    setClip("");
    setError("");
    setTab("Clip studio");
    preview(range.start_ms, range.end_ms);
  }

  const from = Math.round(Number(start) * 1000);
  const to = Math.round(Number(end) * 1000);
  const valid =
    Boolean(start.trim() && end.trim()) &&
    from >= 0 &&
    to <= duration &&
    to - from >= 100 &&
    to - from <= 120_000;

  async function render() {
    if (!valid || rendering) return;
    setRendering(true);
    setError("");
    setClip("");
    try {
      const result = await request<{ url: string }>(root + "/clips", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          start_ms: from,
          end_ms: to,
          aspect_ratio: aspectRatio,
          burn_captions: burnCaptions,
        }),
      });
      setClip(result.url);
    } catch (e) {
      setError(message(e));
    } finally {
      setRendering(false);
    }
  }

  function addToReel(range: Selection) {
    if (range.end_ms <= range.start_ms || reelSegments.length >= 10) return;
    setReelSegments((prev) => [...prev, range]);
    setReelUrl("");
  }

  async function buildReel() {
    if (!reelSegments.length || renderingReel) return;
    setRenderingReel(true);
    setError("");
    setReelUrl("");
    try {
      const res = await request<{ url: string }>(root + "/reels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: reelTitle.trim() || "Highlight reel",
          ranges: reelSegments,
          aspect_ratio: aspectRatio,
          burn_captions: burnCaptions,
        }),
      });
      setReelUrl(res.url);
    } catch (e) {
      setError(message(e));
    } finally {
      setRenderingReel(false);
    }
  }

  async function saveChapters() {
    if (savingChapters) return;
    setSavingChapters(true);
    setError("");
    try {
      const updated = await request<InsightsPayload>(root + "/chapters", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chapters: draftChapters.map((c) => ({
            id: c.id,
            title: c.title,
            summary: c.summary || "",
            start_ms: c.start_ms,
            end_ms: c.end_ms,
          })),
        }),
      });
      setInsights(updated);
      setDraftChapters(updated.chapters);
      setEditingChapters(false);
      onInsightsLoaded?.(updated);
    } catch (e) {
      setError(message(e));
    } finally {
      setSavingChapters(false);
    }
  }

  async function refreshIntelligence() {
    setLoadError("");
    try {
      const updated = await request<InsightsPayload>(root + "/intelligence/refresh", {
        method: "POST",
      });
      setInsights(updated);
      setDraftChapters(updated.chapters);
      onInsightsLoaded?.(updated);
    } catch (e) {
      setError(message(e));
    }
  }

  async function runTranslate() {
    if (translating) return;
    setTranslating(true);
    setTranslationNote("");
    setTranslation(null);
    try {
      const res = await request<{
        language: string;
        provider_required: boolean;
        message?: string;
        subtitle_files: Partial<Record<SubtitleFormat, string>>;
      }>(root + "/translate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ language: targetLang }),
      });
      const { srt, vtt } = res.subtitle_files;
      if (res.provider_required) {
        setTranslationNote(res.message || "Translation is unavailable.");
      } else if (srt && vtt) {
        setTranslation({ language: res.language, files: { srt, vtt } });
      } else {
        setTranslationNote("This recording has no transcript cues to translate.");
      }
    } catch (e) {
      setTranslationNote(message(e));
    } finally {
      setTranslating(false);
    }
  }

  function downloadTranslation(format: SubtitleFormat) {
    if (!translation) return;
    const type = format === "vtt" ? "text/vtt" : "application/x-subrip";
    const url = URL.createObjectURL(new Blob([translation.files[format]], { type: type + ";charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `vision-${id}-${translation.language.toLowerCase()}.${format}`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function copyText(key: string, text: string) {
    void navigator.clipboard?.writeText(text);
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey(""), 1800);
  }

  return (
    <section className="panel studio">
      <header className="section-heading">
        <h2>
          <Film size={20} /> Intelligence & Studio
        </h2>
        <button
          type="button"
          className="subtle compact"
          onClick={() => void refreshIntelligence()}
          title="Regenerate chapters & summaries"
        >
          <RefreshCw size={13} /> Refresh AI
        </button>
      </header>

      <div className="tool-tabs">
        {["Overview", "Chapters", "Clip studio", "Social"].map((label) => (
          <button
            key={label}
            aria-pressed={tab === label}
            onClick={() => setTab(label)}
          >
            {label}
          </button>
        ))}
      </div>

      {loadError && (
        <div className="tool-body" role="alert">
          {loadError}{" "}
          <button className="subtle" onClick={() => setAttempt((a) => a + 1)}>
            Retry insights
          </button>
        </div>
      )}

      {tab !== "Clip studio" && !loadError && !insights && (
        <p className="empty">Preparing outline…</p>
      )}

      {tab === "Overview" && insights && (
        <div className="tool-body">
          {insights.intelligence?.executive_summary && (
            <>
              <h3>
                <Sparkles size={16} /> Executive summary
              </h3>
              <p className="summary-copy">{insights.intelligence.executive_summary}</p>
            </>
          )}

          {insights.analytics && (
            <div className="mini-metrics">
              <div>
                <span>Words</span>
                <strong>{insights.analytics.word_count}</strong>
              </div>
              <div>
                <span>Pace</span>
                <strong>{insights.analytics.estimated_wpm} WPM</strong>
              </div>
              <div>
                <span>Speech</span>
                <strong>{insights.analytics.speech_coverage_pct}%</strong>
              </div>
              <div>
                <span>Scenes</span>
                <strong>{insights.analytics.scene_count}</strong>
              </div>
            </div>
          )}

          <h3>Key passages</h3>
          {!insights.overview.length && (
            <p className="hint">This recording has no detected speech.</p>
          )}
          {insights.overview.map((s) => (
            <button
              className="segment"
              key={s.start_ms}
              onClick={() => seek(s.start_ms)}
            >
              <time>{timecode(s.start_ms)}</time>
              <span>{s.text}</span>
            </button>
          ))}

          {insights.intelligence?.action_items?.length > 0 && (
            <>
              <h3>Decisions & action items</h3>
              {insights.intelligence.action_items.map((a, idx) => (
                <button
                  className="segment"
                  key={idx}
                  onClick={() => seek(a.start_ms)}
                >
                  <time>{timecode(a.start_ms)}</time>
                  <span>{a.text}</span>
                </button>
              ))}
            </>
          )}

          {(insights.intelligence?.keywords?.length > 0 ||
            insights.intelligence?.entities?.length > 0) && (
            <>
              <h3>Keywords & entities</h3>
              <div className="tag-row">
                {insights.intelligence.entities.map((e) => (
                  <span key={"e-" + e} className="pill entity">
                    {e}
                  </span>
                ))}
                {insights.intelligence.keywords.map((k) => (
                  <span key={"k-" + k} className="pill">
                    #{k}
                  </span>
                ))}
              </div>
            </>
          )}

          <h3>Exports</h3>
          <div className="exports">
            {(["srt", "vtt", "txt", "json", "md"] as const).map((fmt) => (
              <a
                className="subtle"
                key={fmt}
                href={api + root + "/exports/" + fmt}
                download
              >
                <Download size={15} />
                {fmt === "json"
                  ? "Report (JSON)"
                  : fmt === "md"
                  ? "Report (MD)"
                  : fmt === "txt"
                  ? "Transcript (TXT)"
                  : fmt.toUpperCase() + " subtitles"}
              </a>
            ))}
          </div>
        </div>
      )}

      {tab === "Chapters" && insights && (
        <div className="tool-body">
          <div className="row-between">
            <h3>
              <BookOpen size={17} /> Transcript chapters
            </h3>
            {insights.chapters.length > 0 && (
              <button
                type="button"
                className="subtle compact"
                onClick={() => {
                  setDraftChapters(insights.chapters);
                  setEditingChapters((v) => !v);
                }}
              >
                <Edit3 size={13} /> {editingChapters ? "Cancel" : "Edit chapters"}
              </button>
            )}
          </div>

          {insights.chapters.length === 0 && (
            <p className="hint">Chapters appear for recordings with speech.</p>
          )}

          {!editingChapters ? (
            insights.chapters.map((c) => (
              <div className="chapter" key={c.id || c.start_ms}>
                <button
                  className="chapter-title"
                  onClick={() => seek(c.start_ms)}
                >
                  <time>
                    {timecode(c.start_ms)}–{timecode(c.end_ms)}
                  </time>
                  <span>{c.title}</span>
                  {c.edited && <span className="pill">Edited</span>}
                </button>
                {c.summary && <p className="hint">{c.summary}</p>}
                <button
                  className="evidence-link"
                  onClick={() => seek(c.evidence.start_ms)}
                >
                  <Play size={12} /> {c.evidence.text}
                </button>
              </div>
            ))
          ) : (
            <div className="chapter-editor">
              {draftChapters.map((c, idx) => (
                <div className="chapter-edit-card" key={idx}>
                  <label>
                    Title
                    <input
                      value={c.title}
                      onChange={(e) =>
                        setDraftChapters((prev) =>
                          prev.map((item, i) =>
                            i === idx ? { ...item, title: e.target.value } : item
                          )
                        )
                      }
                    />
                  </label>
                  <div className="clip-fields">
                    <label>
                      Start (sec)
                      <input
                        type="number"
                        step="0.1"
                        min="0"
                        max={duration / 1000}
                        value={c.start_ms / 1000}
                        onChange={(e) =>
                          setDraftChapters((prev) =>
                            prev.map((item, i) =>
                              i === idx
                                ? { ...item, start_ms: Math.round(Number(e.target.value) * 1000) }
                                : item
                            )
                          )
                        }
                      />
                    </label>
                    <label>
                      End (sec)
                      <input
                        type="number"
                        step="0.1"
                        min="0"
                        max={duration / 1000}
                        value={c.end_ms / 1000}
                        onChange={(e) =>
                          setDraftChapters((prev) =>
                            prev.map((item, i) =>
                              i === idx
                                ? { ...item, end_ms: Math.round(Number(e.target.value) * 1000) }
                                : item
                            )
                          )
                        }
                      />
                    </label>
                  </div>
                </div>
              ))}
              <button
                type="button"
                className="primary"
                disabled={savingChapters}
                onClick={() => void saveChapters()}
              >
                {savingChapters ? "Saving…" : "Save chapters"}
              </button>
            </div>
          )}
        </div>
      )}

      {tab === "Clip studio" && (
        <div className="tool-body">
          {Boolean(insights?.highlights.length) && (
            <>
              <h3>Suggested highlights</h3>
              <div className="highlights">
                {insights?.highlights.map((h) => (
                  <div className="highlight-card" key={h.start_ms}>
                    <button
                      disabled={rendering}
                      onClick={() => select(h)}
                    >
                      <time>
                        {timecode(h.start_ms)}–{timecode(h.end_ms)}
                        {h.score !== undefined ? ` · Relevance ${h.score}` : ""}
                      </time>
                      {h.evidence.text}
                    </button>
                    <button
                      type="button"
                      className="subtle compact"
                      onClick={() => addToReel({ start_ms: h.start_ms, end_ms: h.end_ms })}
                    >
                      <Plus size={13} /> Add to reel
                    </button>
                  </div>
                ))}
              </div>
            </>
          )}

          <h3>
            <Scissors size={17} /> Trim & aspect ratio
          </h3>
          <fieldset className="clip-fields" disabled={rendering}>
            {[
              { label: "Start", value: start, setter: setStart },
              { label: "End", value: end, setter: setEnd },
            ].map(({ label, value, setter }) => (
              <div key={label}>
                <label>
                  {label} (seconds)
                  <input
                    type="number"
                    min="0"
                    max={duration / 1000}
                    step="0.001"
                    value={value}
                    onChange={(e) => {
                      setter(e.target.value);
                      setClip("");
                      setError("");
                    }}
                  />
                </label>
                <button
                  type="button"
                  className="evidence-link"
                  onClick={() => {
                    setter(String(Math.min(duration, Math.round(position)) / 1000));
                    setClip("");
                    setError("");
                  }}
                >
                  Use playhead
                </button>
              </div>
            ))}
          </fieldset>

          <div className="studio-options">
            <label>
              Aspect ratio
              <select
                value={aspectRatio}
                onChange={(e) => {
                  setAspectRatio(e.target.value as "16:9" | "9:16" | "1:1");
                  setClip("");
                }}
              >
                <option value="16:9">16:9 Landscape</option>
                <option value="9:16">9:16 Vertical (Shorts/Reels)</option>
                <option value="1:1">1:1 Square</option>
              </select>
            </label>
            <label className="checkbox-inline">
              <input
                type="checkbox"
                checked={burnCaptions}
                onChange={(e) => {
                  setBurnCaptions(e.target.checked);
                  setClip("");
                }}
              />
              Burn subtitles into MP4
            </label>
          </div>

          {!valid && (
            <p className="hint">Choose 0.1 to 120 seconds within this recording.</p>
          )}
          <div className="exports">
            <button
              type="button"
              className="subtle"
              disabled={!valid}
              onClick={() => preview(from, to)}
            >
              <Play size={15} /> Preview range
            </button>
            <button
              type="button"
              className="primary"
              disabled={!valid || rendering}
              onClick={() => void render()}
            >
              <Scissors size={16} />
              {rendering ? "Rendering…" : "Render selection"}
            </button>
            <button
              type="button"
              className="subtle"
              disabled={!valid}
              onClick={() => addToReel({ start_ms: from, end_ms: to })}
            >
              <Plus size={15} /> Queue in reel
            </button>
            {clip && (
              <a className="subtle" href={clip} download>
                <Download size={16} /> Download MP4
              </a>
            )}
          </div>

          <h3>
            <Layers size={17} /> Highlight reel builder ({reelSegments.length})
          </h3>
          {reelSegments.length === 0 ? (
            <p className="hint">Add suggested highlights or trimmed ranges to assemble one continuous highlight reel.</p>
          ) : (
            <div className="reel-builder">
              <label>
                Reel title
                <input
                  value={reelTitle}
                  onChange={(e) => setReelTitle(e.target.value)}
                />
              </label>
              <div className="reel-list">
                {reelSegments.map((seg, i) => (
                  <div className="reel-item" key={i}>
                    <span>
                      #{i + 1} · {timecode(seg.start_ms)}–{timecode(seg.end_ms)}
                    </span>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label="Remove reel segment"
                      onClick={() =>
                        setReelSegments((prev) => prev.filter((_, idx) => idx !== i))
                      }
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </div>
              <div className="exports">
                <button
                  type="button"
                  className="primary"
                  disabled={renderingReel}
                  onClick={() => void buildReel()}
                >
                  <Film size={15} />
                  {renderingReel ? "Assembling reel…" : "Assemble highlight reel"}
                </button>
                {reelUrl && (
                  <a className="subtle" href={reelUrl} download>
                    <Download size={15} /> Download reel MP4
                  </a>
                )}
              </div>
            </div>
          )}

          {error && (
            <p className="notice" role="alert">
              {error}
            </p>
          )}
        </div>
      )}

      {tab === "Social" && insights && (
        <div className="tool-body">
          <h3>Publish-ready content</h3>
          {[
            { key: "title", label: "Title", value: insights.intelligence.content_metadata.title || "" },
            {
              key: "yt",
              label: "YouTube description",
              value: insights.intelligence.content_metadata.youtube_description || "",
            },
            {
              key: "ig",
              label: "Instagram caption",
              value: insights.intelligence.content_metadata.instagram_caption || "",
            },
            {
              key: "li",
              label: "LinkedIn summary",
              value: insights.intelligence.content_metadata.linkedin_post || "",
            },
          ].map((block) => (
            <div className="social-block" key={block.key}>
              <div className="row-between">
                <strong>{block.label}</strong>
                <button
                  type="button"
                  className="subtle compact"
                  onClick={() => copyText(block.key, block.value)}
                >
                  {copiedKey === block.key ? <Check size={13} /> : <Copy size={13} />}
                  {copiedKey === block.key ? "Copied" : "Copy"}
                </button>
              </div>
              <pre>{block.value}</pre>
            </div>
          ))}

          <h3>
            <Globe size={16} /> Translate subtitles
          </h3>
          <div className="studio-options">
            <select
              aria-label="Subtitle language"
              value={targetLang}
              disabled={translating}
              onChange={(e) => {
                setTargetLang(e.target.value);
                setTranslation(null);
                setTranslationNote("");
              }}
            >
              {["Hindi", "Spanish", "French", "Marathi", "German", "Japanese"].map((lang) => (
                <option key={lang} value={lang}>
                  {lang}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="primary"
              disabled={translating}
              onClick={() => void runTranslate()}
            >
              {translating ? "Translating…" : "Translate subtitles"}
            </button>
          </div>
          {translationNote && <p className="hint" role="status">{translationNote}</p>}
          {translation && (
            <>
              <h3>{translation.language} subtitles</h3>
              <div className="exports">
                {(["srt", "vtt"] as const).map((fmt) => (
                  <button className="subtle" type="button" key={fmt} onClick={() => downloadTranslation(fmt)}>
                    <Download size={15} /> Download {fmt.toUpperCase()}
                  </button>
                ))}
              </div>
              <pre className="social-pre">{translation.files.srt}</pre>
            </>
          )}
        </div>
      )}
    </section>
  );
}
