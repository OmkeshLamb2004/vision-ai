import { useEffect, useState } from "react";
import {
  Activity, BarChart3, Check, ChevronRight, CircleAlert, Clapperboard, Clock3,
  Download, FileVideo, Film, FolderOpen, HardDrive, Layers, Library, LoaderCircle, Pencil,
  Play, RefreshCw, Scissors, Search, Settings as SettingsIcon, Sparkles, Trash2, Upload, XCircle,
} from "lucide-react";
import { api, formatBytes, message, recordingTitle, request, timecode } from "./api";
import type {
  AnalyticsOverview, Detail, JobItem, Recording, SettingsResponse,
} from "./api";
import { CopilotPanel } from "./CopilotPanel";
import { EvidenceSearch } from "./SearchWidget";
import { Studio } from "./Studio";

function RecordingThumbnail({ video }: { video: Recording }) {
  const [failedUrl, setFailedUrl] = useState("");
  const url = video.preview_ms == null ? "" : api + "/videos/" + video.id + "/frames/" + video.preview_ms;
  if (!url || url === failedUrl) return <span className="file-icon"><FileVideo size={21} /></span>;
  return <img className="recording-thumb" src={url} alt="" loading="lazy" onError={() => setFailedUrl(url)} />;
}

function Status({ video }: { video: Recording }) {
  const Icon = video.status === "ready" ? Check : video.status === "failed" ? CircleAlert : Clock3;
  return (
    <span className={"status " + video.status}>
      <Icon size={14} />
      {video.status === "failed" ? "Failed" : video.stage}
    </span>
  );
}

function Notice({ text }: { text: string }) {
  return (
    <div className="notice" role="alert">
      <CircleAlert size={18} />
      <span>{text}</span>
    </div>
  );
}

function useVideosPolling(intervalMs = 4000) {
  const [videos, setVideos] = useState<Recording[] | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer = 0;
    async function refresh() {
      try {
        const rows = await request<Recording[]>("/videos", { signal: controller.signal });
        if (!controller.signal.aborted) {
          setVideos(rows);
          setError("");
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, intervalMs);
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [intervalMs, tick]);

  return { videos, error, reload: () => setTick((t) => t + 1) };
}

export function DashboardPage({
  upload,
  choose,
  example,
  busy,
}: {
  upload: (file: File) => void;
  choose: () => void;
  example: () => void;
  busy: boolean;
}) {
  const { videos, error } = useVideosPolling(4000);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    request<AnalyticsOverview>("/analytics/overview", { signal: controller.signal })
      .then(setOverview)
      .catch(() => {});
    return () => controller.abort();
  }, [videos]);

  return (
    <>
      <div className="page-head">
        <div>
          <div className="breadcrumb">
            <Sparkles size={15} /> Workspace <ChevronRight size={13} /> Overview
          </div>
          <h1>VISION AI Control Center</h1>
          <p>
            Upload footage, search speech and visual scenes, inspect chapters, and produce clips with traceable timestamp citations.
          </p>
        </div>
      </div>

      {overview && (
        <section className="kpi-grid" aria-label="Workspace statistics">
          <div className="panel kpi-card">
            <span>Recordings</span>
            <strong>{overview.total_videos}</strong>
            <small>{overview.ready_videos} ready · {overview.processing_videos} active</small>
          </div>
          <div className="panel kpi-card">
            <span>Indexed Duration</span>
            <strong>{timecode(overview.total_duration_ms)}</strong>
            <small>{overview.segment_count} speech segments</small>
          </div>
          <div className="panel kpi-card">
            <span>Visual & OCR Index</span>
            <strong>{overview.frame_count} frames</strong>
            <small>{overview.scene_count} detected scenes</small>
          </div>
          <div className="panel kpi-card">
            <span>Storage & Output</span>
            <strong>{formatBytes(overview.total_storage_bytes)}</strong>
            <small>{overview.clip_count} clips · {overview.reel_count} reels</small>
          </div>
        </section>
      )}

      <div className="landing-grid">
        <section className="example-card" aria-label="Example recording">
          <img
            className="cover"
            src={api + "/example/cover"}
            alt="The shape of sound. Frequency, amplitude and timbre, illustrated with layered waveforms."
          />
          <div className="example-foot">
            <span>
              <Clapperboard size={18} /> Example recording
            </span>
            <button className="subtle" onClick={example} disabled={busy}>
              <Play size={15} fill="currentColor" /> Open example
            </button>
          </div>
        </section>

        <section
          className={"dropzone" + (dragging ? " dragging" : "")}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            if (!busy && e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]);
          }}
        >
          <div className="upload-symbol">
            <Upload size={29} strokeWidth={1.6} />
          </div>
          <h2>{busy ? "Opening recording…" : "Add a recording"}</h2>
          <p>
            Drop an MP4 or WebM here
            <br />
            Up to 30 minutes · 1 GB per file
          </p>
          <button className="primary" onClick={choose} disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={16} /> : <FolderOpen size={16} />} Choose file
          </button>
        </section>
      </div>

      {!!videos?.length && <EvidenceSearch />}

      <section className="library-list">
        <header className="section-heading">
          <h2>
            <Library size={20} /> Recent recordings <span className="count">{videos?.length ?? "—"}</span>
          </h2>
          <a className="subtle compact" href="#/library">
            Manage all
          </a>
        </header>
        {error && <Notice text={error} />}
        {!videos && !error && <p className="empty">Loading library…</p>}
        {videos && videos.length === 0 && (
          <div className="empty">
            <Film size={25} />
            <p>Your recordings will appear here.</p>
          </div>
        )}
        {videos?.slice(0, 6).map((v) => (
          <a className="library-row" key={v.id} href={"#/videos/" + v.id}>
            <RecordingThumbnail video={v} />
            <strong>{recordingTitle(v)}</strong>
            <span className="duration">{timecode(v.duration_ms)}</span>
            <Status video={v} />
            <ChevronRight size={16} />
          </a>
        ))}
      </section>
    </>
  );
}

function RecordingEditor({ video, onClose, onSaved }: {
  video: Recording; onClose: () => void; onSaved: () => void;
}) {
  const [name, setName] = useState(video.name);
  const [project, setProject] = useState(video.project || "Default");
  const [tags, setTags] = useState((video.tags ?? []).join(", "));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (saving) return;
    const changes: Partial<Recording> = {};
    if (name.trim() !== video.name) changes.name = name.trim();
    if (project.trim() !== (video.project || "Default")) changes.project = project.trim();
    if (tags !== (video.tags ?? []).join(", ")) changes.tags = [...new Set(tags.split(",").map(t => t.trim()).filter(Boolean))];
    if ((changes.tags?.length ?? 0) > 20) { setError("Use up to 20 tags."); return; }
    setSaving(true); setError("");
    try {
      if (Object.keys(changes).length) await request("/videos/" + video.id, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes),
      });
      onSaved();
    } catch (e) { setError(message(e)); setSaving(false); }
  }
  return <form className="tool-body recording-editor" onSubmit={save}>
    <h3>Edit recording details</h3>
    <fieldset disabled={saving} className="settings-grid">
      <label>Recording name<input autoFocus required maxLength={250} value={name} onChange={e => setName(e.target.value)} /></label>
      <label>Project<input required maxLength={80} value={project} onChange={e => setProject(e.target.value)} /></label>
      <label>Tags (comma-separated)<input value={tags} onChange={e => setTags(e.target.value)} /></label>
    </fieldset>
    {error && <Notice text={error} />}
    <div className="row-actions"><button className="primary" disabled={saving || !name.trim() || !project.trim()}>{saving ? "Saving…" : "Save changes"}</button>
      <button className="subtle" type="button" disabled={saving} onClick={onClose}>Cancel</button></div>
  </form>;
}

export function LibraryPage({
  upload,
  choose,
  busy,
}: {
  upload: (file: File) => void;
  choose: () => void;
  busy: boolean;
}) {
  const { videos, error, reload } = useVideosPolling(4000);
  const [filter, setFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [projectFilter, setProjectFilter] = useState("");
  const [editing, setEditing] = useState<Recording | null>(null);
  const [actionError, setActionError] = useState("");
  const [deleting, setDeleting] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  const filtered =
    videos?.filter((v) => {
      const term = filter.trim().toLowerCase();
      const matchText = [v.name, v.project || "Default", ...(v.tags || [])].some(text => text.toLowerCase().includes(term));
      const matchStatus = statusFilter === "all" || v.status === statusFilter;
      return matchText && matchStatus && (!projectFilter || projectFilter === (v.project || "Default"));
    }) ?? [];

  async function removeVideo(e: React.MouseEvent, id: string) {
    e.preventDefault();
    e.stopPropagation();
    if (deleting) return;
    setDeleting(id);
    setActionError("");
    try {
      await request("/videos/" + id, { method: "DELETE" });
      reload();
    } catch (e) { setActionError(message(e)); } finally {
      setDeleting(null);
    }
  }

  return (
    <>
      <div className="page-head row-between">
        <div>
          <div className="breadcrumb">
            <Library size={15} /> Workspace <ChevronRight size={13} /> Video library
          </div>
          <h1>Video library</h1>
          <p>Browse, filter, upload, and manage indexed video assets.</p>
        </div>
        <button className="primary" onClick={choose} disabled={busy}>
          <Upload size={16} /> Upload video
        </button>
      </div>

      <section
        className={"dropzone compact-dropzone" + (dragging ? " dragging" : "")}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false);
        }}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (!busy && e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]);
        }}
      >
        <p>Drop MP4 or WebM files anywhere here (up to 30 minutes · 1 GB)</p>
      </section>

      <section className="library-list">
        <header className="section-heading">
          <h2>
            <Film size={20} /> All assets <span className="count">{filtered.length}</span>
          </h2>
          <div className="row-actions">
            <select aria-label="Filter by project" className="inline-select" value={projectFilter} onChange={e => setProjectFilter(e.target.value)}>
              <option value="">All projects</option>
              {[...new Set([...(videos || []).map(v => v.project || "Default"), projectFilter].filter(Boolean))].sort().map(p => <option key={p}>{p}</option>)}
            </select>
            <select
              aria-label="Filter by status"
              className="inline-select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="all">All statuses</option>
              <option value="ready">Ready</option>
              <option value="processing">Processing</option>
              <option value="queued">Queued</option>
              <option value="failed">Failed</option>
            </select>
            <label className="filter">
              <Search size={16} />
              <input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Name, project or tag"
                aria-label="Filter recordings"
              />
            </label>
          </div>
        </header>
        {error && <Notice text={error} />}
        {actionError && <Notice text={actionError} />}
        {editing && <RecordingEditor key={editing.id} video={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />}
        {!videos && !error && <p className="empty">Loading recordings…</p>}
        {videos && filtered.length === 0 && (
          <div className="empty">
            <Film size={25} />
            <p>No matching recordings found.</p>
          </div>
        )}
        {filtered.map((v) => (
          <div className="library-row" key={v.id}><a className="recording-link" href={"#/videos/" + v.id}>
            <RecordingThumbnail video={v} />
            <div className="row-main">
              <strong>{recordingTitle(v)}</strong>
              <small className="hint">
                {v.project || "Default"}
                {v.width ? ` · ${v.width}×${v.height}` : ""}
                {v.size_bytes ? ` · ${formatBytes(v.size_bytes)}` : ""}
                {v.tags?.length ? " · " + v.tags.join(", ") : ""}
              </small>
            </div>
            <span className="duration">{timecode(v.duration_ms)}</span>
            <Status video={v} />
            </a>
            <button className="icon-button" type="button" aria-label={"Edit " + recordingTitle(v)} title="Edit recording details"
              onClick={() => setEditing(v)}><Pencil size={15} /></button>
            <button
              type="button"
              className="icon-button"
              title="Delete recording"
              aria-label={"Delete " + recordingTitle(v)}
              disabled={deleting === v.id}
              onClick={(e) => void removeVideo(e, v.id)}
            >
              <Trash2 size={15} />
            </button>
          </div>
        ))}
      </section>
    </>
  );
}

export function GlobalSearchPage() {
  return (
    <>
      <div className="page-head">
        <div>
          <div className="breadcrumb">
            <Search size={15} /> Workspace <ChevronRight size={13} /> Global AI Search
          </div>
          <h1>Global Multimodal Search</h1>
          <p>
            Query across every indexed video by spoken concepts, on-screen OCR text, visual colors/scenes, or temporal overlap.
          </p>
        </div>
      </div>
      <div className="search-grid">
        <EvidenceSearch />
        <section className="panel">
          <header className="section-heading">
            <h2>
              <Sparkles size={19} /> Cross-Library AI Copilot
            </h2>
          </header>
          <CopilotPanel />
        </section>
      </div>
    </>
  );
}

export function ContentStudioPage() {
  const { videos } = useVideosPolling(6000);
  const readyVideos = (videos || []).filter((v) => v.status === "ready");
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);

  useEffect(() => {
    if (!selectedId && readyVideos.length > 0) {
      setSelectedId(readyVideos[0].id);
    }
  }, [readyVideos, selectedId]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    request<Detail>("/videos/" + selectedId, { signal: controller.signal })
      .then(setDetail)
      .catch(() => {
        if (!controller.signal.aborted) setDetail(null);
      });
    return () => controller.abort();
  }, [selectedId]);

  return (
    <>
      <div className="page-head row-between">
        <div>
          <div className="breadcrumb">
            <Scissors size={15} /> Workspace <ChevronRight size={13} /> Content Studio
          </div>
          <h1>Content Studio</h1>
          <p>Extract 16:9, 9:16, or 1:1 clips, burn captions, assemble highlight reels, and generate social copy.</p>
        </div>
        {readyVideos.length > 0 && (
          <select
            aria-label="Select recording"
            className="inline-select"
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
          >
            {readyVideos.map((v) => (
              <option key={v.id} value={v.id}>
                {recordingTitle(v)}
              </option>
            ))}
          </select>
        )}
      </div>

      {!readyVideos.length ? (
        <div className="panel empty">
          <Layers size={26} />
          <p>Upload and process a recording first to use Content Studio.</p>
        </div>
      ) : detail && detail.id === selectedId ? (
        <div className="work-grid">
          <div className="left-pane">
            <Studio
              key={detail.id}
              id={detail.id}
              duration={detail.duration_ms}
              position={0}
              seek={(ms) => {
                window.location.hash = `/videos/${detail.id}?t=${ms}`;
              }}
              preview={(start) => {
                window.location.hash = `/videos/${detail.id}?t=${start}`;
              }}
              initialTab="Clip studio"
            />
          </div>
          <section className="panel">
            <header className="section-heading">
              <h2>
                <Film size={19} /> Rendered Clips & Reels
              </h2>
              <a className="subtle compact" href={"#/videos/" + detail.id}>
                Open player
              </a>
            </header>
            <div className="tool-body">
              <h3>Clips ({detail.clips?.length ?? 0})</h3>
              {!detail.clips?.length && <p className="hint">No rendered clips yet.</p>}
              {detail.clips?.map((c) => (
                <div className="chapter row-between" key={c.id}>
                  <div>
                    <strong>{c.title}</strong>
                    <p className="hint">
                      {timecode(c.start_ms)}–{timecode(c.end_ms)} · {c.aspect_ratio}
                      {c.burn_captions ? " · Burned captions" : ""}
                    </p>
                  </div>
                  <a className="subtle compact" href={c.url} download>
                    <Download size={14} /> MP4
                  </a>
                </div>
              ))}
              <h3>Highlight Reels ({detail.reels?.length ?? 0})</h3>
              {!detail.reels?.length && <p className="hint">No highlight reels yet.</p>}
              {detail.reels?.map((r) => (
                <div className="chapter row-between" key={r.id}>
                  <div>
                    <strong>{r.title}</strong>
                    <p className="hint">
                      {r.segments.length} segments · {timecode(r.duration_ms)} · {r.aspect_ratio}
                    </p>
                  </div>
                  <a className="subtle compact" href={r.url} download>
                    <Download size={14} /> MP4
                  </a>
                </div>
              ))}
            </div>
          </section>
        </div>
      ) : (
        <p className="empty">Loading studio asset…</p>
      )}
    </>
  );
}

export function ProcessingPage() {
  const [jobs, setJobs] = useState<JobItem[] | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer = 0;
    async function load() {
      try {
        const rows = await request<JobItem[]>("/jobs", { signal: controller.signal });
        if (!controller.signal.aborted) {
          setJobs(rows);
          setError("");
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(load, 2000);
    }
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [tick]);

  async function retryJob(id: string) {
    try {
      await request("/jobs/" + encodeURIComponent(id) + "/retry", { method: "POST" });
      setTick((t) => t + 1);
    } catch (e) {
      setError(message(e));
    }
  }

  async function cancelJob(id: string) {
    try {
      await request("/jobs/" + encodeURIComponent(id) + "/cancel", { method: "POST" });
      setTick((t) => t + 1);
    } catch (e) {
      setError(message(e));
    }
  }

  return (
    <>
      <div className="page-head row-between">
        <div>
          <div className="breadcrumb">
            <Activity size={15} /> Workspace <ChevronRight size={13} /> Processing center
          </div>
          <h1>Processing Center</h1>
          <p>Monitor transcription, OCR, visual indexing, retry failures, or cancel queued tasks.</p>
        </div>
        <button className="subtle" onClick={() => setTick((t) => t + 1)}>
          <RefreshCw size={15} /> Refresh
        </button>
      </div>
      {error && <Notice text={error} />}
      <section className="panel">
        <header className="section-heading">
          <h2>
            <Activity size={19} /> Pipeline jobs <span className="count">{jobs?.length ?? "—"}</span>
          </h2>
        </header>
        {!jobs && <p className="empty">Loading pipeline jobs…</p>}
        {jobs && jobs.length === 0 && <p className="empty">No processing jobs recorded yet.</p>}
        {jobs?.map((job) => (
          <div className="job-row" key={job.id}>
            <div className="row-main">
              <a href={"#/videos/" + job.video_id}>
                <strong>{job.video_name || job.video_id}</strong>
              </a>
              <small className="hint">
                {job.job_type} · {job.stage} · Attempts: {job.attempts}
              </small>
              {job.error && <small className="error-text">{job.error}</small>}
            </div>
            <div className="progress-wrap">
              <div className="progress-bar">
                <div style={{ width: `${job.progress}%` }} />
              </div>
              <span>{job.progress}%</span>
            </div>
            <span className={"status " + job.status}>{job.status}</span>
            <div className="row-actions">
              {(job.status === "failed" || job.status === "cancelled") && (
                <button className="subtle compact" onClick={() => void retryJob(job.id)}>
                  <RefreshCw size={13} /> Retry
                </button>
              )}
              {job.status === "queued" && (
                <button className="subtle compact" onClick={() => void cancelJob(job.id)}>
                  <XCircle size={13} /> Cancel
                </button>
              )}
            </div>
          </div>
        ))}
      </section>
    </>
  );
}

export function ReportsPage() {
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const { videos } = useVideosPolling(8000);

  useEffect(() => {
    request<AnalyticsOverview>("/analytics/overview")
      .then(setOverview)
      .catch(() => {});
  }, [videos]);

  const maxKw = Math.max(1, ...(overview?.top_keywords.map((k) => k.count) || [1]));

  return (
    <>
      <div className="page-head">
        <div>
          <div className="breadcrumb">
            <BarChart3 size={15} /> Workspace <ChevronRight size={13} /> Analytics & reports
          </div>
          <h1>Analytics & Reports</h1>
          <p>Topic distributions, indexed evidence volume, and downloadable intelligence reports.</p>
        </div>
      </div>

      {overview && (
        <div className="search-grid">
          <section className="panel">
            <header className="section-heading">
              <h2>
                <BarChart3 size={19} /> Top indexed topics
              </h2>
            </header>
            <div className="tool-body">
              {overview.top_keywords.length === 0 ? (
                <p className="hint">Process videos to populate topic frequency distributions.</p>
              ) : (
                overview.top_keywords.map((kw) => (
                  <div className="bar-row" key={kw.keyword}>
                    <span>#{kw.keyword}</span>
                    <div className="progress-bar">
                      <div style={{ width: `${(kw.count / maxKw) * 100}%` }} />
                    </div>
                    <small>{kw.count}</small>
                  </div>
                ))
              )}
            </div>
          </section>

          <section className="panel">
            <header className="section-heading">
              <h2>
                <HardDrive size={19} /> Exportable recording reports
              </h2>
            </header>
            <div className="tool-body">
              {(videos || []).filter((v) => v.status === "ready").length === 0 ? (
                <p className="hint">No ready videos available for report export.</p>
              ) : (
                (videos || [])
                  .filter((v) => v.status === "ready")
                  .map((v) => (
                    <div className="chapter row-between" key={v.id}>
                      <div>
                        <strong>{recordingTitle(v)}</strong>
                        <p className="hint">{timecode(v.duration_ms)}</p>
                      </div>
                      <div className="row-actions">
                        <a className="subtle compact" href={`${api}/videos/${v.id}/exports/md`} download>
                          <Download size={13} /> MD
                        </a>
                        <a className="subtle compact" href={`${api}/videos/${v.id}/exports/json`} download>
                          <Download size={13} /> JSON
                        </a>
                        <a className="subtle compact" href={`${api}/videos/${v.id}/exports/srt`} download>
                          <Download size={13} /> SRT
                        </a>
                      </div>
                    </div>
                  ))
              )}
            </div>
          </section>
        </div>
      )}
    </>
  );
}

export function SettingsPage() {
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    request<SettingsResponse>("/settings")
      .then(setData)
      .catch((e) => setError(message(e)));
  }, []);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!data || saving) return;
    setSaving(true);
    setSavedMsg("");
    setError("");
    try {
      const res = await request<SettingsResponse>("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data.settings),
      });
      setData(res);
      setSavedMsg("Workspace settings saved.");
    } catch (err) {
      setError(message(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <div className="breadcrumb">
            <SettingsIcon size={15} /> Workspace <ChevronRight size={13} /> Settings
          </div>
          <h1>Workspace Settings</h1>
          <p>Configure speech transcription models, visual sampling cadence, and AI Copilot LLM backend.</p>
        </div>
      </div>

      {error && <Notice text={error} />}
      {!data ? (
        <p className="empty">Loading workspace configuration…</p>
      ) : (
        <form className="panel settings-form" onSubmit={save}>
          <header className="section-heading">
            <h2>
              <SettingsIcon size={19} /> AI & Media Pipeline Preferences
            </h2>
            <span className={"status " + (data.llm.configured ? "ready" : "queued")}>
              {data.llm.configured ? `LLM Active (${data.llm.model})` : "Local Grounded Mode"}
            </span>
          </header>
          <div className="tool-body settings-grid">
            <label>
              Whisper transcription model
              <select
                value={data.settings.whisper_model}
                onChange={(e) =>
                  setData({
                    ...data,
                    settings: {
                      ...data.settings,
                      whisper_model: e.target.value as SettingsResponse["settings"]["whisper_model"],
                    },
                  })
                }
              >
                <option value="tiny">tiny (fastest CPU)</option>
                <option value="base">base</option>
                <option value="small">small (recommended default)</option>
                <option value="medium">medium</option>
                <option value="large-v3-turbo">large-v3-turbo</option>
              </select>
            </label>

            <label>
              Frame sampling interval (seconds)
              <input
                type="number"
                min={2}
                max={30}
                value={data.settings.frame_interval_sec}
                onChange={(e) =>
                  setData({
                    ...data,
                    settings: {
                      ...data.settings,
                      frame_interval_sec: Number(e.target.value) || 4,
                    },
                  })
                }
              />
            </label>

            <label>
              LLM Provider Mode
              <select
                value={data.settings.llm_provider}
                onChange={(e) =>
                  setData({
                    ...data,
                    settings: {
                      ...data.settings,
                      llm_provider: e.target.value as SettingsResponse["settings"]["llm_provider"],
                    },
                  })
                }
              >
                <option value="auto">Auto (use API key from env if present)</option>
                <option value="openai">OpenAI-compatible endpoint</option>
                <option value="ollama">Local Ollama (127.0.0.1:11434)</option>
                <option value="local">Local grounded engine only</option>
              </select>
            </label>

            <label>
              LLM Model Name
              <input
                value={data.settings.llm_model}
                onChange={(e) =>
                  setData({
                    ...data,
                    settings: { ...data.settings, llm_model: e.target.value },
                  })
                }
              />
            </label>

            <label>
              Custom OpenAI-Compatible Base URL (optional)
              <input
                placeholder="https://api.openai.com/v1 or http://127.0.0.1:11434/v1"
                value={data.settings.llm_base_url}
                onChange={(e) =>
                  setData({
                    ...data,
                    settings: { ...data.settings, llm_base_url: e.target.value },
                  })
                }
              />
            </label>

            <label className="checkbox-inline">
              <input
                type="checkbox"
                checked={data.settings.auto_generate_intelligence}
                onChange={(e) =>
                  setData({
                    ...data,
                    settings: {
                      ...data.settings,
                      auto_generate_intelligence: e.target.checked,
                    },
                  })
                }
              />
              Auto-generate summaries, chapters & keywords after transcription
            </label>
          </div>
          <div className="tool-body row-between">
            <span className="hint">
              Set <code>OPENAI_API_KEY</code> or <code>GEMINI_API_KEY</code> in environment variables for cloud LLM inference.
            </span>
            <button className="primary" type="submit" disabled={saving}>
              {saving ? "Saving…" : "Save settings"}
            </button>
          </div>
          {savedMsg && <p className="tool-body status ready">{savedMsg}</p>}
        </form>
      )}
    </>
  );
}
