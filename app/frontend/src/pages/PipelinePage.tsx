import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Edit3,
  Loader2,
  RefreshCw,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, CreationTask } from "../api/client";
import { GraphPolicy, OrchestrationTrace } from "../components/OrchestrationTrace";

const STEPS = [
  { key: "DOWNLOADING", label: "下载原片", code: "01" },
  { key: "TRANSCRIBING", label: "CUDA 转写", code: "02" },
  { key: "SCRIPTING", label: "LLM 编导", code: "03" },
  { key: "TTS", label: "中文配音", code: "04" },
  { key: "RENDERING", label: "9:16 精剪", code: "05" },
  { key: "READY_FOR_REVIEW", label: "成品待审", code: "06" },
];

interface RenderPreset {
  key: string;
  label: string;
  desc: string;
  clip_mode: string;
  max_duration_sec: number;
}

const RENDER_PRESETS: RenderPreset[] = [
  {
    key: "highlight_60",
    label: "高光 60s",
    desc: "单段完整高光",
    clip_mode: "single_highlight",
    max_duration_sec: 60,
  },
  {
    key: "multi_90",
    label: "拼剪 90s",
    desc: "多段精华拼接",
    clip_mode: "multi_highlight",
    max_duration_sec: 90,
  },
  {
    key: "fast_30",
    label: "快剪 30s",
    desc: "极速短片钩子",
    clip_mode: "single_highlight",
    max_duration_sec: 30,
  },
  {
    key: "full",
    label: "完整原片",
    desc: "保留全片不剪",
    clip_mode: "full",
    max_duration_sec: 0,
  },
];

function matchPreset(t: CreationTask): RenderPreset {
  if (t.clip_mode === "full" || (t.max_duration_sec ?? 60) === 0) {
    return RENDER_PRESETS[3];
  }
  const exact = RENDER_PRESETS.find(
    (p) => p.clip_mode === (t.clip_mode || "single_highlight") && p.max_duration_sec === (t.max_duration_sec ?? 60)
  );
  if (exact) return exact;
  if (t.clip_mode === "multi_highlight") return RENDER_PRESETS[1];
  if ((t.max_duration_sec ?? 60) <= 35) return RENDER_PRESETS[2];
  return RENDER_PRESETS[0];
}

export const PipelinePage: React.FC<{ onGoReview?: () => void }> = ({ onGoReview }) => {
  const [tasks, setTasks] = useState<CreationTask[]>([]);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [titleDraft, setTitleDraft] = useState("");
  const [coverDraft, setCoverDraft] = useState("");
  const [segmentsDraft, setSegmentsDraft] = useState("");
  const [policy, setPolicy] = useState<GraphPolicy | null>(null);
  const [openPresetTaskId, setOpenPresetTaskId] = useState<number | null>(null);

  const load = () => api.listTasks().then(setTasks).catch(() => {});

  useEffect(() => {
    load();
    api
      .getSettings()
      .then((s) =>
        setPolicy({
          enable_critic_loop: s.enable_critic_loop,
          critic_min_score: s.critic_min_score,
          critic_max_rounds: s.critic_max_rounds,
          pause_after_script: s.pause_after_script,
          pause_before_render: s.pause_before_render,
        })
      )
      .catch(() => {});
    const timer = setInterval(load, 2000);
    return () => clearInterval(timer);
  }, []);

  const openEdit = (t: CreationTask) => {
    setEditingId(t.id);
    setTitleDraft(t.selected_title);
    setCoverDraft(t.cover_text);
    setSegmentsDraft((t.script?.narration_segments || []).join("\n"));
  };

  const saveEdit = async (taskId: number, rerender: boolean) => {
    const segs = segmentsDraft
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    await api.updateScript(taskId, {
      selected_title: titleDraft,
      cover_text: coverDraft,
      narration_segments: segs,
    });
    if (rerender) {
      await api.retryTask(taskId, "TTS");
    }
    setEditingId(null);
    load();
  };

  const runningCount = tasks.filter((t) =>
    ["PENDING", "DOWNLOADING", "TRANSCRIBING", "SCRIPTING", "WAITING_SCRIPT", "TTS", "WAITING_RENDER", "RENDERING", "PUBLISHING"].includes(t.status)
  ).length;
  const reviewCount = tasks.filter((t) => ["READY_FOR_REVIEW", "APPROVED"].includes(t.status)).length;
  const publishedCount = tasks.filter((t) => t.status === "PUBLISHED").length;
  const failedCount = tasks.filter((t) => t.status === "FAILED").length;

  const handleDelete = async (taskId: number) => {
    await api.deleteTask(taskId);
    load();
  };

  const handleClearFailed = async () => {
    await api.clearFailedTasks();
    load();
  };

  const charCount = segmentsDraft.replace(/\s+/g, "").length;
  const estSeconds = Math.round(charCount / 4.2);

  return (
    <div className="space-y-6">
      {/* 顶部 4 格产线 KPI 仪表 */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {[
          { label: "累计任务", val: tasks.length, sub: "TOTAL PIPELINE", accent: "text-white" },
          { label: "AI 生产中", val: runningCount, sub: "ACTIVE WORKERS", accent: "text-amber-400" },
          { label: "待审核成片", val: reviewCount, sub: "READY TO SHIP", accent: "text-cyan-400" },
          { label: "已发布成品", val: publishedCount, sub: "PUBLISHED", accent: "text-emerald-400" },
        ].map((k) => (
          <div key={k.label} className="studio-panel rounded-2xl p-4">
            <div className="font-mono text-[10px] tracking-widest text-zinc-500">{k.sub}</div>
            <div className="mt-1 flex items-baseline justify-between">
              <span className="text-xs text-zinc-400">{k.label}</span>
              <span className={`font-mono text-2xl font-bold ${k.accent}`}>{k.val}</span>
            </div>
          </div>
        ))}
      </div>

      {/* 标题栏 */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-white">AI 二创生产流水线</h1>
          <p className="text-xs text-zinc-400">每步中间产物自动落盘 D 盘，支持随时微调口播台词并从任意节点断点续跑</p>
        </div>
        <div className="flex items-center gap-2">
          {failedCount > 0 && (
            <button
              onClick={handleClearFailed}
              title="一键硬删除所有失败任务及其无引用原片/中间文件"
              className="flex items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300 hover:bg-rose-500/20"
            >
              <Trash2 className="h-3.5 w-3.5" /> 清理失败 ({failedCount})
            </button>
          )}
          <button
            onClick={load}
            className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 py-2 text-xs text-zinc-200 hover:border-amber-500/40 hover:text-amber-300"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 刷新状态
          </button>
        </div>
      </div>

      {tasks.length === 0 ? (
        <div className="studio-panel flex flex-col items-center justify-center rounded-2xl border-dashed py-16 text-center">
          <Sparkles className="mb-3 h-8 w-8 text-amber-500/60" />
          <p className="text-sm font-medium text-zinc-200">当前没有运行中的产线任务</p>
          <p className="mt-1 text-xs text-zinc-500">前往「选题雷达」选择一条海外视频点击「一键 AI 二创」</p>
        </div>
      ) : (
        <div className="space-y-4">
          {tasks.map((t) => {
            const activeIdx = STEPS.findIndex((s) => s.key === t.status);
            const isDone = ["READY_FOR_REVIEW", "APPROVED", "PUBLISHING", "PUBLISHED"].includes(t.status);

            return (
              <div key={t.id} className="studio-panel rounded-2xl p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-md bg-amber-500/15 px-2 py-0.5 font-mono text-xs font-semibold text-amber-400 ring-1 ring-amber-500/30">
                        TASK #{t.id}
                      </span>
                      <h3 className="text-sm font-semibold text-white">
                        {t.selected_title || t.video_title}
                      </h3>
                      <span
                        className={`rounded-full px-2.5 py-0.5 font-mono text-[10px] font-semibold ${
                          t.status === "FAILED"
                            ? "bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/30"
                            : isDone
                            ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30"
                            : "bg-amber-500/15 text-amber-300 ring-1 ring-amber-500/30"
                        }`}
                      >
                        {t.status}
                      </span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                      <span>海外源片：{t.video_title}</span>
                      {t.has_raw_file && (
                        <span
                          title={`原片已持久化保存在 D 盘：${t.raw_video_path || ""}`}
                          className="rounded bg-emerald-500/12 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300"
                        >
                          已缓存原片
                        </span>
                      )}
                      <span
                        title="默认 9:16 竖屏去重剪辑策略：低分辨率柔和模糊背景 + 居中高清主体 + 1.03× 轻变速 + 色彩微调(对比度1.04/饱和度1.08) + libx264 veryfast / NVENC 自动优选 + 自动生成带大字竖屏封面"
                        className="rounded bg-white/[0.04] px-1.5 py-0.5 text-[10px] text-zinc-400"
                      >
                        策略：9:16模糊背景 · 1.03× · {t.tts_skipped ? "保留原声" : "中文配音+字幕"} ·{" "}
                        {matchPreset(t).label} · 极速编码
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center gap-2">
                    {["READY_FOR_REVIEW", "APPROVED"].includes(t.status) && onGoReview && (
                      <button
                        onClick={onGoReview}
                        className="btn-primary flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs"
                      >
                        去审核发布 →
                      </button>
                    )}
                    <button
                      onClick={() => openEdit(t)}
                      className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs text-zinc-200 hover:border-amber-500/40 hover:text-amber-300"
                    >
                      <Edit3 className="h-3.5 w-3.5" /> 精修台词本
                    </button>
                    {t.status === "WAITING_SCRIPT" && (
                      <button
                        onClick={() => api.confirmScriptGate(t.id).then(load)}
                        className="btn-primary rounded-lg px-3 py-1.5 text-xs"
                      >
                        确认脚本 →
                      </button>
                    )}
                    {t.status === "WAITING_RENDER" && (
                      <button
                        onClick={() => api.confirmRenderGate(t.id).then(load)}
                        className="btn-primary rounded-lg px-3 py-1.5 text-xs"
                      >
                        开始精剪 →
                      </button>
                    )}
                    <button
                      onClick={() => api.retryTask(t.id, t.failed_stage || "DOWNLOADING").then(load)}
                      className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs text-cyan-300 hover:border-cyan-500/40 hover:bg-cyan-500/10"
                    >
                      <RotateCcw className="h-3.5 w-3.5" /> 断点重跑
                    </button>
                    <button
                      onClick={() => handleDelete(t.id)}
                      title="彻底硬删除任务（若无其他任务引用则同步清理原片）"
                      className="rounded-lg border border-white/10 bg-white/[0.04] p-1.5 text-zinc-500 transition hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                {/* 连接式 6 步时间轴 Stepper（含每步独立百分比进度条与跳过标识） */}
                <div className="mt-5 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                  {STEPS.map((st, idx) => {
                    const effectiveIdx =
                      t.status === "WAITING_SCRIPT"
                        ? 3
                        : t.status === "WAITING_RENDER"
                        ? 4
                        : activeIdx;
                    const passed = isDone || (effectiveIdx > idx && effectiveIdx !== -1);
                    const current =
                      t.status === st.key ||
                      (t.status === "WAITING_SCRIPT" && st.key === "SCRIPTING") ||
                      (t.status === "WAITING_RENDER" && st.key === "RENDERING");
                    const skipped = st.key === "TTS" && Boolean(t.tts_skipped);
                    const pct = skipped
                      ? 100
                      : passed
                      ? 100
                      : current
                      ? Math.max(5, Math.min(99, t.stage_progress ?? 15))
                      : 0;
                    const canJumpReview =
                      st.key === "READY_FOR_REVIEW" &&
                      ["READY_FOR_REVIEW", "APPROVED"].includes(t.status) &&
                      Boolean(onGoReview);
                    return (
                      <div
                        key={st.key}
                        onClick={canJumpReview ? onGoReview : undefined}
                        title={canJumpReview ? "点击直达「审核发布」查看成片并推送" : undefined}
                        className={`relative flex flex-col gap-1.5 rounded-xl border px-3 py-2.5 transition ${
                          canJumpReview ? "cursor-pointer hover:border-amber-400/70" : ""
                        } ${
                          st.key === "RENDERING" && openPresetTaskId === t.id ? "z-30" : ""
                        } ${
                          skipped
                            ? "border-zinc-700/60 bg-zinc-900/50 text-zinc-400"
                            : passed
                            ? "border-emerald-500/30 bg-emerald-500/[0.08] text-emerald-300"
                            : current
                            ? "border-amber-500/60 bg-amber-500/[0.12] text-amber-200 shadow-[0_0_20px_-6px_rgba(245,158,11,0.5)]"
                            : "border-white/[0.06] bg-black/35 text-zinc-500"
                        }`}
                      >
                        <div className="flex items-center justify-between font-mono text-[10px]">
                          <span>STEP {st.code}</span>
                          <span className="flex items-center gap-1">
                            <span
                              className={
                                skipped
                                  ? "text-zinc-400"
                                  : passed
                                  ? "text-emerald-400"
                                  : current
                                  ? "text-amber-300"
                                  : "text-zinc-600"
                              }
                            >
                              {skipped ? "已跳过" : `${pct}%`}
                            </span>
                            {passed && !skipped ? (
                              <CheckCircle2 className="h-3 w-3 text-emerald-400" />
                            ) : current ? (
                              <Loader2 className="h-3 w-3 animate-spin text-amber-400" />
                            ) : null}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-1">
                          <span className="text-xs font-medium">{st.label}</span>
                          {st.key === "TTS" && !isDone && !skipped && (
                            <button
                              onClick={() => api.skipTtsAndRender(t.id).then(load)}
                              title="手动跳过中文配音，保留原视频原声直接进入 9:16 精剪"
                              className="shrink-0 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-medium text-amber-200 ring-1 ring-amber-500/35 transition hover:bg-amber-500/35"
                            >
                              跳过 →
                            </button>
                          )}
                          {st.key === "RENDERING" && (() => {
                            const activePreset = matchPreset(t);
                            const isOpen = openPresetTaskId === t.id;
                            return (
                              <div className="relative shrink-0">
                                <button
                                  type="button"
                                  onClick={() => setOpenPresetTaskId(isOpen ? null : t.id)}
                                  title="切换 9:16 精剪预设（修改后点「断点重跑」生效）"
                                  className="flex items-center gap-0.5 rounded-md border border-amber-500/35 bg-amber-500/12 px-1.5 py-0.5 text-[10px] font-medium text-amber-200 transition hover:bg-amber-500/20"
                                >
                                  <span>{activePreset.label}</span>
                                  <ChevronDown className={`h-2.5 w-2.5 transition-transform ${isOpen ? "rotate-180" : ""}`} />
                                </button>
                                {isOpen && (
                                  <>
                                    <div
                                      className="fixed inset-0 z-20"
                                      onClick={() => setOpenPresetTaskId(null)}
                                    />
                                    <div className="absolute right-0 top-7 z-30 w-52 space-y-1 rounded-xl border border-white/12 bg-[#14141A]/98 p-2 shadow-2xl backdrop-blur-xl">
                                      {RENDER_PRESETS.map((p) => {
                                        const selected = p.key === activePreset.key;
                                        return (
                                          <button
                                            key={p.key}
                                            type="button"
                                            onClick={() => {
                                              setOpenPresetTaskId(null);
                                              api
                                                .updateRenderOptions(t.id, {
                                                  clip_mode: p.clip_mode,
                                                  max_duration_sec: p.max_duration_sec,
                                                })
                                                .then(load)
                                                .catch(() => {});
                                            }}
                                            className={`flex w-full items-center justify-between gap-2 whitespace-nowrap rounded-lg px-3 py-2 text-left transition ${
                                              selected
                                                ? "bg-amber-500/15 text-amber-200"
                                                : "text-zinc-200 hover:bg-white/[0.06]"
                                            }`}
                                          >
                                            <div className="flex items-baseline gap-2">
                                              <span className="text-[11px] font-semibold">{p.label}</span>
                                              <span className="text-[10px] text-zinc-500">{p.desc}</span>
                                            </div>
                                            {selected && <Check className="h-3.5 w-3.5 shrink-0 text-amber-400" />}
                                          </button>
                                        );
                                      })}
                                    </div>
                                  </>
                                )}
                              </div>
                            );
                          })()}
                        </div>
                        {/* 底部细进度条 */}
                        <div className="h-1 w-full overflow-hidden rounded-full bg-white/[0.06]">
                          <div
                            className={`h-full rounded-full transition-all duration-500 ${
                              skipped
                                ? "bg-zinc-600"
                                : passed
                                ? "bg-emerald-400"
                                : current
                                ? "bg-gradient-to-r from-amber-400 to-orange-500"
                                : "bg-transparent"
                            }`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* LangGraph 编排轨迹 + Critic 自动审计 */}
                <OrchestrationTrace task={t} policy={policy} />

                {t.error_message && (
                  <div className="mt-4 flex items-start gap-2.5 rounded-xl border border-rose-500/30 bg-rose-950/30 p-3 text-xs text-rose-300">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                    <div>
                      <span className="font-mono font-semibold">[{t.failed_stage}]</span> {t.error_message}
                    </div>
                  </div>
                )}

                {/* 剪辑台台词本内联编辑器 */}
                {editingId === t.id && (
                  <div className="mt-4 space-y-3 rounded-xl border border-amber-500/30 bg-black/60 p-4">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-amber-300">二创口播台词本</span>
                      <span className="font-mono text-[11px] text-zinc-400">
                        共 {charCount} 字 · 预计口播 ~{estSeconds} 秒
                      </span>
                    </div>
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <input
                        value={titleDraft}
                        onChange={(e) => setTitleDraft(e.target.value)}
                        placeholder="主发布标题"
                        className="rounded-lg border border-white/10 bg-zinc-950 px-3 py-2 text-xs text-white focus:border-amber-500/60 focus:outline-none"
                      />
                      <input
                        value={coverDraft}
                        onChange={(e) => setCoverDraft(e.target.value)}
                        placeholder="竖屏封面大字（6-12字）"
                        className="rounded-lg border border-white/10 bg-zinc-950 px-3 py-2 text-xs text-white focus:border-amber-500/60 focus:outline-none"
                      />
                    </div>
                    <textarea
                      rows={6}
                      value={segmentsDraft}
                      onChange={(e) => setSegmentsDraft(e.target.value)}
                      placeholder="每行一句中文口播分镜台词，自动对应逐句配音与高亮字幕..."
                      className="w-full rounded-lg border border-white/10 bg-zinc-950 p-3 font-mono text-xs leading-relaxed text-zinc-100 focus:border-amber-500/60 focus:outline-none"
                    />
                    <div className="flex justify-end gap-2">
                      <button
                        onClick={() => setEditingId(null)}
                        className="rounded-lg border border-white/10 px-3.5 py-1.5 text-xs text-zinc-400 hover:text-white"
                      >
                        取消
                      </button>
                      <button
                        onClick={() => saveEdit(t.id, false)}
                        className="flex items-center gap-1 rounded-lg bg-zinc-800 px-3.5 py-1.5 text-xs text-white hover:bg-zinc-700"
                      >
                        <Save className="h-3.5 w-3.5" /> 仅保存文案
                      </button>
                      <button
                        onClick={() => saveEdit(t.id, true)}
                        className="btn-primary rounded-lg px-4 py-1.5 text-xs"
                      >
                        保存并重新配音渲染
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
