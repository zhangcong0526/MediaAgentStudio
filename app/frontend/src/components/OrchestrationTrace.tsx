import React, { useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronUp, GitBranch, Hand, RotateCcw, ShieldCheck } from "lucide-react";
import { api, CreationTask, LogEntry, TaskTracesResponse, TraceSpanItem } from "../api/client";

export interface GraphPolicy {
  enable_critic_loop: boolean;
  critic_min_score: number;
  critic_max_rounds: number;
  pause_after_script: boolean;
  pause_before_render: boolean;
}

type NodeState = "pending" | "active" | "done" | "failed" | "paused" | "skipped" | "bypass";

interface GraphNode {
  key: string;
  label: string;
  sub: string;
  gate?: boolean;
}

// 与后端 app/agents/pipeline.py 中 StateGraph 的节点与条件边一一对应
const NODES: GraphNode[] = [
  { key: "download", label: "下载", sub: "download" },
  { key: "transcribe", label: "转写", sub: "transcribe" },
  { key: "scriptwriter", label: "编导", sub: "scriptwriter" },
  { key: "critic", label: "评审", sub: "critic" },
  { key: "gate_script", label: "脚本闸门", sub: "STEP 03", gate: true },
  { key: "tts", label: "配音", sub: "tts" },
  { key: "gate_render", label: "精剪闸门", sub: "STEP 05", gate: true },
  { key: "render", label: "渲染", sub: "render" },
  { key: "done", label: "待审", sub: "END" },
];

const RUNNING = ["DOWNLOADING", "TRANSCRIBING", "SCRIPTING", "TTS", "RENDERING", "PUBLISHING"];
const DONE = ["READY_FOR_REVIEW", "APPROVED", "PUBLISHING", "PUBLISHED"];

/** 把任务状态映射为图中的当前位置索引（-1 表示尚未开始）。 */
function positionOf(status: string, progress: number): number {
  switch (status) {
    case "DOWNLOADING":
      return 0;
    case "TRANSCRIBING":
      return 1;
    case "SCRIPTING":
      // 编导节点写入 25/85 进度，评审节点完成后写入 100；85 期间即 Critic 正在审稿
      return progress >= 85 ? 3 : 2;
    case "WAITING_SCRIPT":
      return 4;
    case "TTS":
      return 5;
    case "WAITING_RENDER":
      return 6;
    case "RENDERING":
      return 7;
    default:
      return DONE.includes(status) ? 8 : -1;
  }
}

function failedPosition(failedStage: string): number {
  return positionOf(failedStage || "DOWNLOADING", 0);
}

function nodeStates(t: CreationTask, policy: GraphPolicy | null): NodeState[] {
  const isFailed = t.status === "FAILED";
  const pos = isFailed ? failedPosition(t.failed_stage) : positionOf(t.status, t.stage_progress ?? 0);
  return NODES.map((n, idx) => {
    if (n.key === "tts" && t.tts_skipped && (pos > idx || DONE.includes(t.status))) return "skipped";
    if (n.key === "critic" && policy && !policy.enable_critic_loop && pos > idx) return "bypass";
    if (n.gate) {
      const enabled = n.key === "gate_script" ? policy?.pause_after_script : policy?.pause_before_render;
      if (pos === idx && !isFailed) return "paused";
      if (pos > idx) return enabled ? "done" : "bypass";
      return enabled ? "pending" : "bypass";
    }
    if (isFailed && pos === idx) return "failed";
    if (pos > idx) return "done";
    if (pos === idx) return n.key === "done" ? "done" : "active";
    return "pending";
  });
}

const NODE_CLS: Record<NodeState, string> = {
  pending: "border-white/[0.07] bg-black/30 text-zinc-500",
  active: "border-amber-500/60 bg-amber-500/[0.14] text-amber-200 shadow-[0_0_16px_-4px_rgba(245,158,11,0.6)] animate-pulse",
  done: "border-emerald-500/30 bg-emerald-500/[0.08] text-emerald-300",
  failed: "border-rose-500/50 bg-rose-500/[0.12] text-rose-300",
  paused: "border-cyan-400/60 bg-cyan-500/[0.14] text-cyan-200 shadow-[0_0_16px_-4px_rgba(34,211,238,0.6)]",
  skipped: "border-zinc-700/60 bg-zinc-900/50 text-zinc-500 line-through",
  bypass: "border-dashed border-white/[0.08] bg-transparent text-zinc-600",
};

const STAGE_CLS: Record<string, string> = {
  CRITIC: "bg-violet-500/20 text-violet-300",
  GATE: "bg-cyan-500/20 text-cyan-300",
  SCRIPTING: "bg-amber-500/15 text-amber-300",
  PIPELINE: "bg-white/[0.06] text-zinc-300",
};

interface CriticRound {
  score: number;
  verdict: string;
  feedback: string;
  at: string;
}

/** 从后端 CRITIC 日志「Critic 爆款评审：62/100（打回重写）· 意见」中解析每轮评审。 */
function parseCriticRounds(logs: LogEntry[]): CriticRound[] {
  const out: CriticRound[] = [];
  for (const l of logs) {
    if (l.stage !== "CRITIC") continue;
    const m = l.message.match(/(\d{1,3})\/100（([^）]*)）\s*·?\s*(.*)$/);
    if (m) out.push({ score: Number(m[1]), verdict: m[2], feedback: m[3], at: l.created_at });
  }
  return out;
}

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "--:--:--";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "--:--:--" : d.toLocaleTimeString();
}

function fmtDurationMs(ms: number): string {
  if (!ms || ms <= 0) return "--";
  if (ms < 1000) return `${ms}ms`;
  const sec = ms / 1000;
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}m ${s}s`;
}

const NODE_LABEL: Record<string, string> = {
  download: "下载原片",
  transcribe: "语音转写",
  scriptwriter: "LLM 编导",
  critic: "Critic 评审",
  clip_selector: "AI 选段",
  tts: "中文配音",
  render: "9:16 精剪",
};

interface Props {
  task: CreationTask;
  policy: GraphPolicy | null;
}

export const OrchestrationTrace: React.FC<Props> = ({ task: t, policy }) => {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"spans" | "logs">("spans");
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [trace, setTrace] = useState<TaskTracesResponse | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [expandedSpanId, setExpandedSpanId] = useState<number | null>(null);

  const states = useMemo(() => nodeStates(t, policy), [t, policy]);
  const isRunning = RUNNING.includes(t.status);
  const minScore = policy?.critic_min_score ?? 80;
  const maxRounds = policy?.critic_max_rounds ?? 2;
  const score = t.critic_score ?? 0;
  const rounds = t.rewrite_rounds ?? 0;
  const feedback = t.critic_feedback || "";
  const reviewSkipped = feedback.startsWith("评审跳过");
  const criticActive = states[3] === "active";
  const rewriting = t.status === "SCRIPTING" && rounds > 0 && !criticActive;

  // 折叠态也轻量拉一次 trace 摘要以显示总耗时与 LLM 次数
  useEffect(() => {
    let alive = true;
    const fetchAll = () => {
      api
        .taskTraces(t.id, selectedRunId)
        .then((res) => alive && setTrace(res))
        .catch(() => {});
      if (open) {
        api
          .taskLogs(t.id)
          .then((rows) => alive && setLogs(rows))
          .catch(() => {});
      }
    };
    fetchAll();
    const timer = isRunning && open ? setInterval(fetchAll, 2500) : undefined;
    return () => {
      alive = false;
      if (timer) clearInterval(timer);
    };
  }, [open, t.id, isRunning, t.status, selectedRunId]);

  const criticRounds = useMemo(() => parseCriticRounds(logs), [logs]);
  const spans: TraceSpanItem[] = trace?.spans || [];
  const totalMs = trace?.total_duration_ms || 0;
  const llmCalls = trace?.llm_calls || 0;
  const wfWindow = useMemo(() => {
    if (spans.length === 0) return { startMs: 0, spanMs: 1 };
    const starts = spans.map((s) => (s.started_at ? new Date(s.started_at).getTime() : 0)).filter(Boolean);
    if (starts.length === 0) return { startMs: 0, spanMs: Math.max(1, totalMs) };
    const minS = Math.min(...starts);
    const ends = spans.map((s, idx) => {
      const st = s.started_at ? new Date(s.started_at).getTime() : minS;
      return s.ended_at ? new Date(s.ended_at).getTime() : st + Math.max(200, s.duration_ms || 0) + (idx === spans.length - 1 ? 0 : 0);
    });
    const maxE = Math.max(...ends, minS + 1);
    return { startMs: minS, spanMs: Math.max(1, maxE - minS) };
  }, [spans, totalMs]);

  let verdict: { text: string; cls: string };
  if (criticActive) verdict = { text: "Critic 审稿中…", cls: "text-violet-300" };
  else if (rewriting) verdict = { text: `已打回，第 ${rounds} 轮重写中…`, cls: "text-amber-300" };
  else if (score <= 0) verdict = { text: policy && !policy.enable_critic_loop ? "未开启自动审稿" : "尚未评审", cls: "text-zinc-500" };
  else if (reviewSkipped) verdict = { text: "评审异常，已温和放行", cls: "text-zinc-400" };
  else if (score >= minScore) verdict = { text: "评审通过", cls: "text-emerald-300" };
  else verdict = { text: "达到重写上限，放行", cls: "text-amber-300" };

  return (
    <div className="mt-3 rounded-xl border border-white/[0.06] bg-black/30">
      {/* 常驻：LangGraph 节点流转条 */}
      <div className="flex flex-wrap items-center gap-2 px-3 py-2.5">
        <span className="flex shrink-0 items-center gap-1 font-mono text-[10px] font-semibold tracking-wider text-zinc-500">
          <GitBranch className="h-3 w-3 text-amber-400" /> LANGGRAPH
        </span>
        <div className="flex flex-1 flex-wrap items-center gap-1">
          {NODES.map((n, idx) => (
            <React.Fragment key={n.key}>
              {idx > 0 &&
                (n.key === "critic" ? (
                  <span
                    title="Critic 不及格时条件边回流 scriptwriter 重写"
                    className={`flex items-center gap-0.5 font-mono text-[10px] ${rounds > 0 ? "text-amber-400" : "text-zinc-600"}`}
                  >
                    ⇄{rounds > 0 && <span>×{rounds}</span>}
                  </span>
                ) : (
                  <span className="text-[10px] text-zinc-700">→</span>
                ))}
              <span
                title={`${n.sub}${states[idx] === "bypass" ? "（未启用 / 直通）" : ""}`}
                className={`flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${NODE_CLS[states[idx]]}`}
              >
                {n.gate && <Hand className="h-2.5 w-2.5" />}
                {n.label}
              </span>
            </React.Fragment>
          ))}
        </div>
        {totalMs > 0 && (
          <span
            title={`当前运行批次共 ${spans.length} 个调用节点，其中 ${llmCalls} 次大模型调用`}
            className="shrink-0 rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-zinc-300"
          >
            {fmtDurationMs(totalMs)} · {llmCalls} LLM
          </span>
        )}
        {score > 0 && (
          <span
            className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] ${
              score >= minScore ? "bg-emerald-500/12 text-emerald-300" : "bg-amber-500/15 text-amber-300"
            }`}
          >
            Critic {score}/{minScore}
          </span>
        )}
        <button
          onClick={() => setOpen((o) => !o)}
          className="flex shrink-0 items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] text-zinc-300 hover:border-amber-500/40 hover:text-amber-300"
        >
          编排轨迹 {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
        </button>
      </div>

      {(t.status === "WAITING_SCRIPT" || t.status === "WAITING_RENDER") && (
        <div className="mx-3 mb-2.5 flex items-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-3 py-1.5 text-[11px] text-cyan-200">
          <Hand className="h-3.5 w-3.5" />
          {t.status === "WAITING_SCRIPT"
            ? "已暂停在「STEP 03 脚本闸门」：可先「精修台词本」，确认后点右上角「确认脚本 →」继续"
            : "已暂停在「STEP 05 精剪闸门」：确认策略后点右上角「开始精剪 →」继续"}
        </div>
      )}

      {open && (
        <div className="grid grid-cols-1 gap-3 border-t border-white/[0.05] p-3 lg:grid-cols-5">
          {/* Critic 审计 */}
          <div className="space-y-3 rounded-lg border border-violet-500/20 bg-violet-500/[0.04] p-3 lg:col-span-2">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-violet-200">
                <ShieldCheck className="h-3.5 w-3.5" /> Critic 自动审计
              </span>
              <span className={`text-[11px] font-medium ${verdict.cls}`}>{verdict.text}</span>
            </div>

            <div>
              <div className="mb-1 flex items-baseline justify-between font-mono text-[11px] text-zinc-400">
                <span>
                  得分 <span className="text-base font-bold text-white">{score || "--"}</span> / 100
                </span>
                <span>及格线 {minScore}</span>
              </div>
              <div className="relative h-2 w-full overflow-hidden rounded-full bg-white/[0.06]">
                <div
                  className={`h-full rounded-full transition-all duration-700 ${
                    score >= minScore ? "bg-emerald-400" : "bg-gradient-to-r from-amber-400 to-orange-500"
                  }`}
                  style={{ width: `${Math.min(100, Math.max(0, score))}%` }}
                />
                <div className="absolute top-0 h-full w-0.5 bg-white/70" style={{ left: `${minScore}%` }} />
              </div>
            </div>

            <div className="flex items-center gap-1.5 text-[11px] text-zinc-400">
              <RotateCcw className="h-3 w-3" />
              打回重写
              {Array.from({ length: maxRounds }).map((_, i) => (
                <span
                  key={i}
                  className={`h-1.5 w-5 rounded-full ${i < rounds ? "bg-amber-400" : "bg-white/[0.08]"}`}
                />
              ))}
              <span className="font-mono">
                {rounds}/{maxRounds}
              </span>
            </div>

            {criticRounds.length > 0 && (
              <div className="flex flex-wrap items-center gap-1 font-mono text-[10px]">
                {criticRounds.map((r, i) => (
                  <React.Fragment key={i}>
                    {i > 0 && <span className="text-zinc-600">→</span>}
                    <span
                      title={r.feedback}
                      className={`rounded px-1.5 py-0.5 ${
                        r.score >= minScore ? "bg-emerald-500/15 text-emerald-300" : "bg-amber-500/15 text-amber-300"
                      }`}
                    >
                      第{i + 1}轮 {r.score}
                    </span>
                  </React.Fragment>
                ))}
              </div>
            )}

            <div className="rounded-md border border-white/[0.06] bg-black/40 p-2.5 text-[11px] leading-relaxed text-zinc-300">
              {feedback || <span className="text-zinc-600">评审意见将在 Critic 节点执行后显示</span>}
            </div>

            {t.clip_plan && (
              <div className="rounded-md border border-cyan-500/20 bg-cyan-500/[0.04] p-2.5 text-[11px] space-y-1">
                <div className="flex items-center justify-between text-cyan-200">
                  <span className="font-semibold">AI 剪辑选段 · {t.clip_plan.mode_label}</span>
                  <span className="font-mono text-[10px]">
                    {t.clip_plan.segments.length > 0 ? `${Math.round(t.clip_plan.total_duration)}s` : "完整"}
                  </span>
                </div>
                {t.clip_plan.segments.length > 0 && (
                  <div className="flex flex-wrap gap-1 font-mono text-[10px] text-cyan-300/90">
                    {t.clip_plan.segments.map((s, i) => (
                      <span key={i} className="rounded bg-cyan-500/10 px-1.5 py-0.5" title={s.summary}>
                        {String(Math.floor(s.start_sec / 60)).padStart(2, "0")}:
                        {String(Math.floor(s.start_sec % 60)).padStart(2, "0")}-
                        {String(Math.floor(s.end_sec / 60)).padStart(2, "0")}:
                        {String(Math.floor(s.end_sec % 60)).padStart(2, "0")}
                      </span>
                    ))}
                  </div>
                )}
                <p className="text-[10px] leading-relaxed text-zinc-400">{t.clip_plan.reason}</p>
              </div>
            )}
          </div>

          {/* 单任务全链路瀑布图 / 节点日志 */}
          <div className="rounded-lg border border-white/[0.06] bg-black/40 p-3 lg:col-span-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="inline-flex rounded-lg border border-white/[0.08] bg-black/50 p-0.5">
                <button
                  type="button"
                  onClick={() => setTab("spans")}
                  className={`rounded-md px-2 py-0.5 text-[11px] transition ${
                    tab === "spans" ? "bg-amber-500/20 font-medium text-amber-200" : "text-zinc-500 hover:text-zinc-200"
                  }`}
                >
                  调用链路 ({spans.length})
                </button>
                <button
                  type="button"
                  onClick={() => setTab("logs")}
                  className={`rounded-md px-2 py-0.5 text-[11px] transition ${
                    tab === "logs" ? "bg-white/10 font-medium text-zinc-100" : "text-zinc-500 hover:text-zinc-200"
                  }`}
                >
                  日志 ({logs.length})
                </button>
              </div>
              <div className="flex items-center gap-2 font-mono text-[10px] text-zinc-500">
                {(trace?.runs?.length || 0) > 1 && (
                  <select
                    value={trace?.run_id || ""}
                    onChange={(e) => setSelectedRunId(e.target.value)}
                    className="rounded border border-white/10 bg-black/70 px-1.5 py-0.5 text-[10px] text-zinc-300"
                  >
                    {trace!.runs.map((rid, idx) => (
                      <option key={rid} value={rid}>
                        批次 {idx + 1} ({rid})
                      </option>
                    ))}
                  </select>
                )}
                <span>
                  总耗时 {fmtDurationMs(totalMs)}
                  {isRunning ? " · LIVE" : ""}
                </span>
              </div>
            </div>

            {tab === "spans" ? (
              <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1 text-[11px]">
                {spans.length === 0 ? (
                  <div className="py-6 text-center text-zinc-600">
                    暂无调用链路 Trace（新启动或重跑任务后将自动记录每个 LLM/工具调用与耗时）
                  </div>
                ) : (
                  spans.map((sp) => {
                    const stMs = sp.started_at ? new Date(sp.started_at).getTime() : wfWindow.startMs;
                    const leftPct = Math.max(0, Math.min(96, ((stMs - wfWindow.startMs) / wfWindow.spanMs) * 100));
                    const rawWidth = sp.duration_ms > 0 ? (sp.duration_ms / wfWindow.spanMs) * 100 : 4;
                    const widthPct = Math.max(4, Math.min(100 - leftPct, rawWidth));
                    const isExpanded = expandedSpanId === sp.id;
                    const isLlm = sp.kind === "llm";
                    const barCls =
                      sp.status === "error"
                        ? "bg-rose-500"
                        : sp.status === "running"
                        ? "bg-amber-400 animate-pulse"
                        : isLlm
                        ? "bg-violet-400"
                        : "bg-emerald-400";
                    return (
                      <div key={sp.id} className="rounded-md border border-white/[0.06] bg-white/[0.02]">
                        <button
                          type="button"
                          onClick={() => setExpandedSpanId(isExpanded ? null : sp.id)}
                          className="grid w-full grid-cols-12 items-center gap-2 px-2 py-1.5 text-left hover:bg-white/[0.03]"
                        >
                          <div className="col-span-5 flex min-w-0 items-center gap-1.5">
                            <span
                              className={`shrink-0 rounded px-1 py-0.5 font-mono text-[9px] font-semibold uppercase ${
                                isLlm ? "bg-violet-500/20 text-violet-300" : "bg-emerald-500/15 text-emerald-300"
                              }`}
                            >
                              {sp.kind}
                            </span>
                            <span className="truncate font-medium text-zinc-200">{NODE_LABEL[sp.node] || sp.node}</span>
                            <span className="truncate font-mono text-[10px] text-zinc-500">{sp.name}</span>
                          </div>
                          <div className="col-span-5">
                            <div className="relative h-2 w-full overflow-hidden rounded-full bg-white/[0.06]">
                              <div
                                className={`absolute top-0 h-full rounded-full ${barCls}`}
                                style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                              />
                            </div>
                          </div>
                          <div className="col-span-2 flex items-center justify-end gap-1 font-mono text-[10px]">
                            <span
                              className={
                                sp.status === "error"
                                  ? "text-rose-300"
                                  : sp.status === "running"
                                  ? "text-amber-300"
                                  : "text-zinc-300"
                              }
                            >
                              {sp.status === "running" ? "运行中" : fmtDurationMs(sp.duration_ms)}
                            </span>
                          </div>
                        </button>
                        {isExpanded && (
                          <div className="space-y-1.5 border-t border-white/[0.05] bg-black/40 px-2.5 py-2 text-[10px]">
                            {sp.input_summary && (
                              <div>
                                <span className="font-mono text-zinc-500">IN: </span>
                                <span className="text-zinc-300">{sp.input_summary}</span>
                              </div>
                            )}
                            {sp.output_summary && (
                              <div>
                                <span className="font-mono text-zinc-500">OUT: </span>
                                <span className={sp.status === "error" ? "text-rose-300" : "text-emerald-200"}>
                                  {sp.output_summary}
                                </span>
                              </div>
                            )}
                            {sp.detail && (
                              <pre className="max-h-36 overflow-auto rounded bg-black/60 p-2 font-mono text-[10px] leading-relaxed text-zinc-400">
                                {JSON.stringify(sp.detail, null, 2)}
                              </pre>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            ) : (
              <div className="max-h-64 space-y-1 overflow-y-auto pr-1 font-mono text-[11px] leading-5">
                {logs.length === 0 ? (
                  <div className="py-6 text-center text-zinc-600">暂无该任务的节点事件</div>
                ) : (
                  logs.map((l, idx) => (
                    <div key={l.id ?? idx} className="flex items-start gap-2">
                      <span className="shrink-0 text-zinc-600">{fmtTime(l.created_at)}</span>
                      <span
                        className={`shrink-0 rounded px-1.5 text-[10px] font-semibold ${
                          l.level === "ERROR"
                            ? "bg-rose-500/20 text-rose-300"
                            : STAGE_CLS[l.stage] || "bg-white/[0.06] text-zinc-400"
                        }`}
                      >
                        {l.stage}
                      </span>
                      <span
                        className={
                          l.level === "ERROR" ? "text-rose-300" : l.level === "WARN" ? "text-amber-200" : "text-zinc-300"
                        }
                      >
                        {l.message}
                      </span>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
