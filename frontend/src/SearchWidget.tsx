import { useState } from "react";
import type { FormEvent } from "react";
import { LoaderCircle, Play, Search, TextQuote } from "lucide-react";
import { api, message, request, timecode } from "./api";
import type { Detail, Match } from "./api";

export function EvidenceSearch({
  video,
  seek,
  onMatches,
}: {
  video?: Detail;
  seek?: (ms: number) => void;
  onMatches?: (matches: Match[]) => void;
}) {
  const [query, setQuery] = useState("");
  const [asked, setAsked] = useState("");
  const [result, setResult] = useState<Match[] | null>(null);
  const [source, setSource] = useState(video ? "all" : "all");
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!query.trim() || searching) return;
    setSearching(true);
    setError("");
    setResult(null);
    setAsked(query.trim());
    try {
      const data = await request<{ matches: Match[] }>("/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: query.trim(),
          video_id: video?.id,
          source,
        }),
      });
      setResult(data.matches);
      onMatches?.(data.matches);
    } catch (e) {
      setError(message(e));
    } finally {
      setSearching(false);
    }
  }

  function play(match: Match) {
    if (seek) seek(match.start_ms);
    else window.location.hash = "/videos/" + match.video_id + "?t=" + match.start_ms;
  }

  const disabled = Boolean(video && video.status !== "ready");
  const sourceLabel = (m: Match) => {
    const typeName =
      m.source === "speech"
        ? "Speech"
        : m.source === "screen"
        ? "Screen OCR"
        : m.source === "visual"
        ? "Visual scene"
        : "Multimodal overlap";
    return (video ? "" : m.name + " · ") + typeName;
  };

  return (
    <section className="panel search-panel">
      <header className="section-heading">
        <h2>
          <Search size={19} /> {video ? "Search this video" : "Global multimodal search"}
        </h2>
        <select
          aria-label="Search source"
          value={source}
          disabled={searching}
          onChange={(e) => {
            setSource(e.target.value);
            setResult(null);
          }}
        >
          <option value="all">All modalities</option>
          <option value="multimodal">Multimodal overlap</option>
          <option value="speech">Speech transcript</option>
          <option value="screen">Screen OCR text</option>
          <option value="visual">Visual & colors</option>
        </select>
      </header>
      <form onSubmit={submit}>
        <input
          id={video ? "workspace-search-input" : "global-search-input"}
          aria-label="Search recording evidence"
          placeholder={
            source === "screen"
              ? "Find text shown on a slide or frame…"
              : source === "visual"
              ? "Search visual scenes, colors, charts, waveforms…"
              : "Ask a question, topic, or visual+speech moment…"
          }
          maxLength={500}
          value={query}
          disabled={disabled}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button
          className="primary"
          disabled={disabled || !query.trim() || searching}
        >
          {searching ? <LoaderCircle className="spin" size={16} /> : <Search size={16} />} Search
        </button>
      </form>
      <div aria-live="polite">
        {searching && <p className="hint">Searching multimodal indexes…</p>}
        {error && (
          <div className="notice" role="alert">
            <span>{error}</span>
          </div>
        )}
        {result && (
          <div className="results">
            <p className="hint">{asked}</p>
            {result.length ? (
              <>
                <p className="source-label">
                  {sourceLabel(result[0])}
                  {result[0].score !== undefined ? ` · score ${result[0].score.toFixed(2)}` : ""}
                </p>
                <div className="quote">
                  {(result[0].source === "screen" || result[0].source === "visual" || result[0].frame_time_ms !== undefined) ? (
                    <img
                      className="search-thumb"
                      src={
                        api +
                        "/videos/" +
                        result[0].video_id +
                        "/frames/" +
                        (result[0].frame_time_ms ?? result[0].start_ms)
                      }
                      alt=""
                    />
                  ) : (
                    <TextQuote size={22} />
                  )}
                  <blockquote>{result[0].text}</blockquote>
                </div>
                <button className="cite" onClick={() => play(result[0])}>
                  <Play size={13} /> Play source at {timecode(result[0].start_ms)}
                </button>
                {result.length > 1 && (
                  <details>
                    <summary>More matching moments ({result.length - 1})</summary>
                    {result.slice(1).map((s, i) => (
                      <button className="segment" key={i} onClick={() => play(s)}>
                        <time>{timecode(s.start_ms)}</time>
                        <span>
                          <small className="source-label">{sourceLabel(s)}</small>
                          {s.text}
                        </span>
                      </button>
                    ))}
                  </details>
                )}
              </>
            ) : (
              <p>No supporting evidence found. Try another phrase or switch modality.</p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
