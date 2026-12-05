export const api = "/api/v1";

export type Segment = { start_ms: number; end_ms: number; text: string };
export type SpeakerSegment = Segment & { speaker: string };

export type Recording = {
  id: string;
  name: string;
  mime: string;
  preview_ms?: number | null;
  duration_ms: number;
  created_at: number;
  status: "queued" | "processing" | "ready" | "failed";
  stage: string;
  progress?: number;
  error: string | null;
  project?: string;
  tags?: string[];
  size_bytes?: number;
  width?: number;
  height?: number;
  fps?: number;
  video_codec?: string;
  audio_codec?: string;
  language?: string;
};

export type ScreenFrame = {
  time_ms: number;
  text: string;
  visual_summary?: string;
  visual_tags?: string[];
  dominant_colors?: string[];
  scene_change?: boolean;
};

export type SceneItem = {
  position: number;
  start_ms: number;
  end_ms: number;
  keyframe_ms: number;
  shot_score: number;
  label: string;
};

export type ClipItem = {
  id: string;
  title: string;
  start_ms: number;
  end_ms: number;
  aspect_ratio: "16:9" | "9:16" | "1:1";
  burn_captions: number;
  url: string;
  created_at: number;
};

export type ReelItem = {
  id: string;
  title: string;
  segments: { start_ms: number; end_ms: number }[];
  aspect_ratio: string;
  duration_ms: number;
  url: string;
  created_at: number;
};

export type Detail = Recording & {
  segments: Segment[];
  speaker_segments?: SpeakerSegment[];
  screen_status: string;
  frames: ScreenFrame[];
  scenes?: SceneItem[];
  clips?: ClipItem[];
  reels?: ReelItem[];
};

export type Match = Segment & {
  video_id: string;
  name: string;
  source: "speech" | "screen" | "visual" | "multimodal";
  score?: number;
  frame_time_ms?: number;
};

export type Chapter = {
  id?: string;
  title: string;
  summary?: string;
  start_ms: number;
  end_ms: number;
  edited?: boolean;
  evidence: Segment;
};

export type Highlight = {
  start_ms: number;
  end_ms: number;
  score?: number;
  reason?: string;
  evidence: Segment;
};

export type InsightsPayload = {
  overview: Segment[];
  chapters: Chapter[];
  highlights: Highlight[];
  intelligence: {
    executive_summary: string;
    detailed_summary: string;
    takeaways: Segment[];
    entities: string[];
    action_items: (Segment & { kind?: string })[];
    keywords: string[];
    content_metadata: {
      title?: string;
      youtube_description?: string;
      tags?: string[];
      instagram_caption?: string;
      linkedin_post?: string;
    };
  };
  scenes: SceneItem[];
  analytics: {
    segment_count: number;
    frame_count: number;
    scene_count: number;
    word_count: number;
    estimated_wpm: number;
    speech_coverage_pct: number;
    speaker_distribution: { speaker: string; duration_ms: number; share_pct: number }[];
    topic_distribution: { title: string; start_ms: number; end_ms: number; duration_ms: number; share_pct: number }[];
  };
};

export type JobItem = {
  id: string;
  video_id: string;
  video_name?: string;
  job_type: string;
  status: "queued" | "processing" | "ready" | "failed" | "cancelled";
  stage: string;
  progress: number;
  attempts: number;
  error: string | null;
  created_at: number;
  updated_at: number;
};

export type CopilotCitation = {
  video_id?: string;
  name?: string;
  source?: string;
  start_ms: number;
  end_ms: number;
  text: string;
};

export type CopilotProposedAction = {
  type: "render_clips" | "render_reel";
  video_id: string;
  aspect_ratio: "16:9" | "9:16" | "1:1";
  burn_captions: boolean;
  clips: { index: number; start_ms: number; end_ms: number; score: number; caption: string }[];
};

export type CopilotResponse = {
  run_id: string;
  conversation_id: string;
  intent: string;
  status: "running" | "awaiting_approval" | "completed" | "rejected" | "failed";
  answer: string;
  citations: CopilotCitation[];
  proposed_action: CopilotProposedAction | null;
  verification: { passed?: boolean; checked_citations?: number; retries?: number; notes?: string[] };
  tool_calls: { id: string; tool: string; status: string; duration_ms: number; result_count?: number }[];
};

export type AnalyticsOverview = {
  total_videos: number;
  ready_videos: number;
  processing_videos: number;
  failed_videos: number;
  total_duration_ms: number;
  total_storage_bytes: number;
  segment_count: number;
  frame_count: number;
  scene_count: number;
  clip_count: number;
  reel_count: number;
  top_keywords: { keyword: string; count: number }[];
  recent_jobs: JobItem[];
};

export type SettingsResponse = {
  settings: {
    whisper_model: "tiny" | "base" | "small" | "medium" | "large-v3-turbo";
    frame_interval_sec: number;
    llm_provider: "auto" | "openai" | "ollama" | "local";
    llm_model: string;
    llm_base_url: string;
    auto_generate_intelligence: boolean;
  };
  llm: {
    configured: boolean;
    provider: string;
    model: string;
    base_url: string;
    mode: string;
  };
};

export const message = (error: unknown) =>
  error instanceof Error ? error.message : "Request failed.";

export const recordingTitle = (video: { name: string }) =>
  video.name.replace(/\.(mp4|webm)$/i, "");

export function timecode(ms: number) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  const secs = seconds % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatBytes(bytes = 0) {
  if (!bytes) return "0 MB";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(api + path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(
      typeof body.detail === "string" ? body.detail : "The request could not be completed."
    );
  }
  return response.json();
}
