export interface HealthResponse {
  status: string;
  root_dir: string;
  locks: { gpu_busy: boolean; browser_busy: boolean };
  tools: Record<string, boolean>;
}

export interface SourceChannel {
  id: number;
  platform: string;
  name: string;
  url: string;
  category: string;
  enabled: boolean;
  last_scanned_at: string | null;
}

export interface SourceVideo {
  id: number;
  platform: string;
  external_id: string;
  url: string;
  title: string;
  author: string;
  thumbnail_url: string;
  duration_sec: number;
  view_count: number;
  like_count: number;
  heat_score: number;
  raw_video_path: string;
  published_at: string;
  created_at: string | null;
}

export interface CreationTask {
  id: number;
  video_id: number;
  video_title: string;
  video_url: string;
  platform: string;
  has_raw_file?: boolean;
  raw_video_path?: string;
  status: string;
  stage_progress?: number;
  source_language?: string;
  tts_skipped?: boolean;
  critic_score?: number;
  critic_feedback?: string;
  rewrite_rounds?: number;
  failed_stage: string;
  error_message: string;
  transcript_text: string;
  hook_line: string;
  script: {
    hook_line?: string;
    narration_segments?: string[];
    titles?: string[];
    tags?: string[];
    cover_text?: string;
  };
  selected_title: string;
  tags_csv: string;
  cover_text: string;
  output_video_url: string;
  output_cover_url: string;
  target_platform: string;
  publish_mode: string;
  max_duration_sec?: number;
  clip_mode?: string;
  clip_plan?: {
    mode: string;
    mode_label: string;
    segments: { start_sec: number; end_sec: number; summary: string }[];
    total_duration: number;
    reason: string;
    used_ai: boolean;
  } | null;
  published_url: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface PublishAccount {
  id: number;
  platform: string;
  name: string;
  profile_dir: string;
  status: "UNKNOWN" | "ACTIVE" | "EXPIRED";
  last_checked_at: string | null;
}

export interface TrendItem {
  keyword: string;
  platform: string;
  source: string;
  traffic: string;
  summary: string;
  hits: number;
  score_pct: number;
  rank?: number;
}

export interface SourceAuthChannel {
  platform: string;
  label: string;
  logged_in: boolean;
  cookie_count: number;
  cookie_file: string;
  profile_dir: string;
  updated_at: string | null;
}

export interface LogEntry {
  id?: number;
  task_id: number | null;
  stage: string;
  level: string;
  message: string;
  created_at: string;
}

export interface TraceSpanItem {
  id: number;
  task_id: number;
  run_id: string;
  parent_span_id: number | null;
  node: string;
  kind: "tool" | "llm" | "gate" | string;
  name: string;
  status: "running" | "ok" | "skipped" | "error" | string;
  duration_ms: number;
  input_summary: string;
  output_summary: string;
  detail: Record<string, any> | null;
  started_at: string | null;
  ended_at: string | null;
}

export interface TaskTracesResponse {
  task_id: number;
  run_id: string;
  runs: string[];
  total_duration_ms: number;
  llm_calls: number;
  spans: TraceSpanItem[];
}

export interface AppSettingsData {
  proxy_url: string;
  ytdlp_cookies_browser: string;
  ytdlp_cookies_file: string;
  llm_provider: string;
  gemini_model: string;
  gemini_api_key: string;
  deepseek_api_key: string;
  deepseek_base_url: string;
  deepseek_model: string;
  tts_provider: string;
  tts_voice: string;
  doubao_tts_api_key: string;
  doubao_tts_resource_id: string;
  doubao_tts_voice: string;
  whisper_model: string;
  auto_approve_publish: boolean;
  default_publish_mode: string;
  enable_critic_loop: boolean;
  critic_min_score: number;
  critic_max_rounds: number;
  pause_after_script: boolean;
  pause_before_render: boolean;
  render_max_duration_sec: number;
  render_clip_mode: string;
  feishu_webhook_url: string;
  root_dir: string;
  storage_mb: { raw: number; work: number; output: number; cache: number };
  env_redirects: Record<string, string>;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || `HTTP ${resp.status}`);
  }
  return resp.json();
}

export const api = {
  health: () => req<HealthResponse>("/api/health"),
  getSettings: () => req<AppSettingsData>("/api/settings"),
  updateSettings: (body: Partial<AppSettingsData>) =>
    req<AppSettingsData>("/api/settings", { method: "PUT", body: JSON.stringify(body) }),
  testProxy: () => req<{ ok: boolean; message: string }>("/api/settings/test-proxy", { method: "POST" }),
  cleanupRaw: () => req<{ ok: boolean; removed_items: number }>("/api/settings/cleanup-raw", { method: "POST" }),
  uploadCookies: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch("/api/settings/upload-cookies", { method: "POST", body: fd });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json() as Promise<{ ok: boolean; path: string; size: number }>;
  },

  listChannels: () => req<SourceChannel[]>("/api/radar/channels"),
  addChannel: (body: { platform: string; name: string; url: string; category: string }) =>
    req<SourceChannel>("/api/radar/channels", { method: "POST", body: JSON.stringify(body) }),
  deleteChannel: (id: number) => req<{ ok: boolean }>(`/api/radar/channels/${id}`, { method: "DELETE" }),
  scanRadar: () => req<{ channels_scanned: number; new_videos: number; errors: string[] }>("/api/radar/scan", { method: "POST" }),
  getTrends: (platform: string, period: "daily" | "weekly" | "monthly", limit = 6, refresh = false, offset = 0) =>
    req<{ platform: string; period: string; region: string; limit: number; offset: number; total: number; items: TrendItem[]; error: string }>(
      `/api/radar/trends?platform=${encodeURIComponent(platform)}&period=${period}&region=US&limit=${limit}&offset=${offset}&refresh=${refresh}`
    ),
  translateTopic: (topic: string, platform: string) =>
    req<{ query: string; translated: boolean; original?: string }>("/api/radar/translate-query", {
      method: "POST",
      body: JSON.stringify({ topic, platform }),
    }),
  searchRadar: (body: { keyword: string; limit: number; sort_by: "relevance" | "date"; platform?: string }) =>
    req<{ platform: string; keyword: string; total_found: number; new_videos: number; video_ids: number[] }>("/api/radar/search", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  importChannel: (body: { channel: string; limit: number; save_to_monitor: boolean; platform?: string }) =>
    req<{ platform: string; channel_url: string; channel_name: string; total_found: number; new_videos: number; monitored: boolean; video_ids: number[] }>(
      "/api/radar/import-channel",
      { method: "POST", body: JSON.stringify(body) }
    ),
  clearUnusedVideos: () => req<{ ok: boolean; removed: number }>("/api/radar/videos/clear", { method: "DELETE" }),
  importUrl: (url: string) => req<SourceVideo>("/api/radar/import-url", { method: "POST", body: JSON.stringify({ url }) }),
  listVideos: () => req<SourceVideo[]>("/api/radar/videos"),
  preparePreview: (videoId: number) =>
    req<{ ok: boolean; preview_url: string; cached: boolean; source: string }>(
      `/api/radar/videos/${videoId}/preview`,
      { method: "POST" }
    ),

  listTasks: () => req<CreationTask[]>("/api/tasks"),
  createTask: (video_id: number, target_platform = "weixin_channels") =>
    req<CreationTask>("/api/tasks", {
      method: "POST",
      body: JSON.stringify({ video_id, target_platform, auto_run: true }),
    }),
  updateScript: (
    taskId: number,
    body: { selected_title?: string; tags_csv?: string; cover_text?: string; narration_segments?: string[] }
  ) => req<CreationTask>(`/api/tasks/${taskId}/script`, { method: "PATCH", body: JSON.stringify(body) }),
  updateRenderOptions: (
    taskId: number,
    body: { max_duration_sec?: number; clip_mode?: string }
  ) =>
    req<CreationTask>(`/api/tasks/${taskId}/render-options`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  retryTask: (taskId: number, start_from?: string) =>
    req<{ ok: boolean }>(`/api/tasks/${taskId}/retry`, {
      method: "POST",
      body: JSON.stringify({ start_from: start_from || null }),
    }),
  skipTtsAndRender: (taskId: number) =>
    req<{ ok: boolean; task_id: number; tts_skipped: boolean }>(`/api/tasks/${taskId}/skip-tts`, {
      method: "POST",
    }),
  confirmScriptGate: (taskId: number) =>
    req<{ ok: boolean }>(`/api/tasks/${taskId}/confirm-script`, { method: "POST" }),
  confirmRenderGate: (taskId: number) =>
    req<{ ok: boolean }>(`/api/tasks/${taskId}/confirm-render`, { method: "POST" }),
  approveTask: (taskId: number) => req<CreationTask>(`/api/tasks/${taskId}/approve`, { method: "POST" }),
  deleteTask: (taskId: number) => req<{ ok: boolean; deleted_id: number }>(`/api/tasks/${taskId}`, { method: "DELETE" }),
  clearFailedTasks: () => req<{ ok: boolean; removed: number }>("/api/tasks/failed/clear", { method: "DELETE" }),
  publishTask: (taskId: number, account_id: number, mode: string) =>
    req<{ ok: boolean; message: string }>(`/api/tasks/${taskId}/publish`, {
      method: "POST",
      body: JSON.stringify({ account_id, mode }),
    }),
  publishTaskBatch: (taskId: number, account_ids: number[], mode: string) =>
    req<{ ok: boolean; count: number; message: string }>(`/api/tasks/${taskId}/publish-batch`, {
      method: "POST",
      body: JSON.stringify({ account_ids, mode }),
    }),
  openTaskOutput: (taskId: number) =>
    req<{ ok: boolean; path: string }>(`/api/tasks/${taskId}/open-output`, { method: "POST" }),
  updatePublishMeta: (
    taskId: number,
    body: { selected_title?: string; tags_csv?: string; cover_text?: string }
  ) =>
    req<CreationTask>(`/api/tasks/${taskId}/publish-meta`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  uploadTaskCover: async (taskId: number, file: File): Promise<{ ok: boolean; cover_url: string }> => {
    const fd = new FormData();
    fd.append("file", file);
    const r = await fetch(`/api/tasks/${taskId}/cover`, { method: "POST", body: fd });
    if (!r.ok) {
      const err = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(err.detail || r.statusText);
    }
    return r.json();
  },
  generateCoverCandidates: (taskId: number) =>
    req<{ ok: boolean; candidates: { filename: string; label: string; url: string }[] }>(
      `/api/tasks/${taskId}/cover-candidates`,
      { method: "POST" }
    ),
  selectTaskCover: (taskId: number, filename: string) =>
    req<{ ok: boolean; cover_url: string }>(`/api/tasks/${taskId}/select-cover`, {
      method: "POST",
      body: JSON.stringify({ filename }),
    }),
  recentLogs: () => req<LogEntry[]>("/api/tasks/logs/recent"),
  taskLogs: (taskId: number, limit = 120) => req<LogEntry[]>(`/api/tasks/${taskId}/logs?limit=${limit}`),
  taskTraces: (taskId: number, runId = "") =>
    req<TaskTracesResponse>(
      `/api/tasks/${taskId}/traces${runId ? `?run_id=${encodeURIComponent(runId)}` : ""}`
    ),

  listAccounts: () => req<PublishAccount[]>("/api/accounts"),
  addAccount: (body: { platform: string; name: string }) =>
    req<PublishAccount>("/api/accounts", { method: "POST", body: JSON.stringify(body) }),
  deleteAccount: (id: number) => req<{ ok: boolean }>(`/api/accounts/${id}`, { method: "DELETE" }),
  loginAccount: (id: number) => req<{ ok: boolean; message: string }>(`/api/accounts/${id}/login`, { method: "POST" }),
  checkAccount: (id: number) => req<{ ok: boolean; status: string }>(`/api/accounts/${id}/check`, { method: "POST" }),

  listSourceAuth: () => req<SourceAuthChannel[]>("/api/source-auth"),
  loginSourceAuth: (platform: string) =>
    req<{ ok: boolean; message: string }>(`/api/source-auth/${platform}/login`, { method: "POST" }),
  checkSourceAuth: (platform: string) =>
    req<{ ok: boolean; platform: string; cookie_count: number }>(`/api/source-auth/${platform}/check`, {
      method: "POST",
    }),
  clearSourceAuth: (platform: string) =>
    req<{ ok: boolean }>(`/api/source-auth/${platform}`, { method: "DELETE" }),
  uploadSourceCookies: async (platform: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch(`/api/source-auth/${platform}/upload-cookies`, { method: "POST", body: fd });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json() as Promise<{ ok: boolean; platform: string; path: string; size: number }>;
  },
};
