import React, { useEffect, useState } from "react";
import {
  Check,
  Copy,
  Download,
  Film,
  FolderOpen,
  Image as ImageIcon,
  Loader2,
  Save,
  Send,
  Sparkles,
  Upload,
} from "lucide-react";
import { api, CreationTask, PublishAccount } from "../api/client";

type CandidateItem = { filename: string; label: string; url: string };

export const ReviewPage: React.FC = () => {
  const [tasks, setTasks] = useState<CreationTask[]>([]);
  const [accounts, setAccounts] = useState<PublishAccount[]>([]);
  const [selectedAccIds, setSelectedAccIds] = useState<number[]>([]);
  const [publishMode, setPublishMode] = useState<"draft" | "publish">("draft");
  const [notice, setNotice] = useState("");

  // P0/P1/P2 审片态
  const [previewMode, setPreviewMode] = useState<Record<number, "video" | "cover">>({});
  const [coverVer, setCoverVer] = useState<Record<number, string>>({});
  const [candidates, setCandidates] = useState<Record<number, CandidateItem[]>>({});
  const [loadingCand, setLoadingCand] = useState<Record<number, boolean>>({});
  const [drafts, setDrafts] = useState<
    Record<number, { title: string; tags: string; coverText: string }>
  >({});

  const load = async () => {
    const [t, a] = await Promise.all([api.listTasks(), api.listAccounts()]);
    const reviewable = t.filter((x) =>
      ["READY_FOR_REVIEW", "APPROVED", "PUBLISHING", "PUBLISHED"].includes(x.status)
    );
    setTasks(reviewable);
    setAccounts(a);
    setDrafts((prev) => {
      const next = { ...prev };
      for (const x of reviewable) {
        if (!next[x.id]) {
          next[x.id] = {
            title: x.selected_title || "",
            tags: x.tags_csv || "",
            coverText: x.cover_text || "",
          };
        }
      }
      return next;
    });
    setSelectedAccIds((prev) => {
      if (prev.length > 0) {
        const valid = new Set(a.map((x) => x.id));
        const kept = prev.filter((id) => valid.has(id));
        if (kept.length > 0) return kept;
      }
      const activeIds: number[] = [];
      const seenPlat = new Set<string>();
      for (const acc of a) {
        if (acc.status === "ACTIVE" && !seenPlat.has(acc.platform)) {
          seenPlat.add(acc.platform);
          activeIds.push(acc.id);
        }
      }
      return activeIds.length > 0 ? activeIds : a.length > 0 ? [a[0].id] : [];
    });
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const toggleAccount = (id: number) => {
    setSelectedAccIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const setDraftField = (
    task: CreationTask,
    field: "title" | "tags" | "coverText",
    val: string
  ) => {
    setDrafts((prev) => {
      const cur = prev[task.id] || {
        title: task.selected_title || "",
        tags: task.tags_csv || "",
        coverText: task.cover_text || "",
      };
      return { ...prev, [task.id]: { ...cur, [field]: val } };
    });
  };

  const saveMeta = async (task: CreationTask) => {
    const d = drafts[task.id];
    if (!d) return;
    try {
      const updated = await api.updatePublishMeta(task.id, {
        selected_title: d.title,
        tags_csv: d.tags,
        cover_text: d.coverText,
      });
      setTasks((prev) => prev.map((x) => (x.id === task.id ? updated : x)));
      setDrafts((prev) => ({
        ...prev,
        [task.id]: {
          title: updated.selected_title || "",
          tags: updated.tags_csv || "",
          coverText: updated.cover_text || "",
        },
      }));
      setNotice(`TASK #${task.id} 标题、封面大字与话题标签已保存，发布将严格按预览内容上传`);
    } catch (e: any) {
      setNotice(`保存失败：${e.message}`);
    }
  };

  const chooseTitle = async (task: CreationTask, title: string) => {
    setDraftField(task, "title", title);
    await api.updatePublishMeta(task.id, { selected_title: title });
    await load();
  };

  const handleUploadCover = async (taskId: number, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const res = await api.uploadTaskCover(taskId, file);
      setCoverVer((prev) => ({ ...prev, [taskId]: res.cover_url }));
      setPreviewMode((prev) => ({ ...prev, [taskId]: "cover" }));
      setNotice(`TASK #${taskId} 已更换自定义封面（已同步至 cover.jpg）`);
      await load();
    } catch (err: any) {
      setNotice(`上传封面失败：${err.message}`);
    } finally {
      e.target.value = "";
    }
  };

  const handleGenCandidates = async (task: CreationTask) => {
    setLoadingCand((prev) => ({ ...prev, [task.id]: true }));
    try {
      // 先同步封面大字，抽帧时自动叠加最新文字
      const d = drafts[task.id];
      if (d) {
        await api.updatePublishMeta(task.id, { cover_text: d.coverText });
      }
      const res = await api.generateCoverCandidates(task.id);
      setCandidates((prev) => ({ ...prev, [task.id]: res.candidates }));
      setPreviewMode((prev) => ({ ...prev, [task.id]: "cover" }));
      setNotice(`已为 TASK #${task.id} 抽取 ${res.candidates.length} 张候选封面帧，点击即可切换`);
    } catch (err: any) {
      setNotice(`抽取候选帧失败：${err.message}`);
    } finally {
      setLoadingCand((prev) => ({ ...prev, [task.id]: false }));
    }
  };

  const handleSelectCandidate = async (taskId: number, filename: string) => {
    try {
      const res = await api.selectTaskCover(taskId, filename);
      setCoverVer((prev) => ({ ...prev, [taskId]: res.cover_url }));
      setPreviewMode((prev) => ({ ...prev, [taskId]: "cover" }));
      setNotice(`已设为 TASK #${taskId} 正式发布封面`);
      await load();
    } catch (err: any) {
      setNotice(`切换封面失败：${err.message}`);
    }
  };

  const handlePublish = async (task: CreationTask) => {
    if (selectedAccIds.length === 0) {
      setNotice("请至少勾选一个发布账号（如微信视频号或抖音）！");
      return;
    }
    try {
      // 发布前自动落库最新编辑的标题/标签/封面大字
      const d = drafts[task.id];
      if (d) {
        await api.updatePublishMeta(task.id, {
          selected_title: d.title,
          tags_csv: d.tags,
          cover_text: d.coverText,
        });
      }
      const res =
        selectedAccIds.length === 1
          ? await api.publishTask(task.id, selectedAccIds[0], publishMode)
          : await api.publishTaskBatch(task.id, selectedAccIds, publishMode);
      setNotice(res.message);
      setTimeout(load, 2000);
    } catch (e: any) {
      setNotice(`发布触发失败：${e.message}`);
    }
  };

  const primaryAccName =
    accounts.find((a) => selectedAccIds.includes(a.id))?.name || accounts[0]?.name || "我的账号";

  return (
    <div className="space-y-6">
      {/* 顶部发布控制台 */}
      <div className="studio-panel flex flex-wrap items-center justify-between gap-4 rounded-2xl p-5">
        <div>
          <div className="mb-1 inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-widest text-emerald-400 ring-1 ring-emerald-500/25">
            SCREENING ROOM
          </div>
          <h1 className="text-lg font-bold text-white">成品审片与一键发布</h1>
          <p className="mt-0.5 text-xs text-zinc-400">
            所见即所得：选好封面、安全区排版、标题与话题，确认后后台静默推送（或一键打开目录手动上传）
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {accounts.length === 0 ? (
            <span className="rounded-xl border border-white/10 bg-black/40 px-3 py-2 text-xs text-zinc-500">
              请先前往「账号矩阵」新增账号
            </span>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              {accounts.map((a) => {
                const checked = selectedAccIds.includes(a.id);
                const platLabel = a.platform === "weixin_channels" ? "视频号" : "抖音";
                return (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => toggleAccount(a.id)}
                    className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs transition ${
                      checked
                        ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                        : "border-white/10 bg-black/50 text-zinc-400 hover:border-white/25 hover:text-zinc-200"
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        a.status === "ACTIVE" ? "bg-emerald-400" : "bg-zinc-600"
                      }`}
                    />
                    <span className="font-mono text-[10px] opacity-75">[{platLabel}]</span>
                    <span>{a.name}</span>
                    {checked && <Check className="h-3 w-3 text-amber-400" />}
                  </button>
                );
              })}
            </div>
          )}

          <select
            value={publishMode}
            onChange={(e) => setPublishMode(e.target.value as "draft" | "publish")}
            className="rounded-xl border border-white/10 bg-black/60 px-3.5 py-2 text-xs text-zinc-100 focus:border-amber-500/50 focus:outline-none"
          >
            <option value="draft">安全模式：存入草稿箱（推荐）</option>
            <option value="publish">直发模式：立即发表</option>
          </select>
        </div>
      </div>

      {notice && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
          {notice}
        </div>
      )}

      {tasks.length === 0 ? (
        <div className="studio-panel flex flex-col items-center justify-center rounded-2xl border-dashed py-16 text-center">
          <Film className="mb-3 h-8 w-8 text-zinc-600" />
          <p className="text-sm font-medium text-zinc-200">审片室暂无待发布成片</p>
          <p className="mt-1 text-xs text-zinc-500">流水线渲染完成后，9:16 竖屏成片与封面将自动出现在这里</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          {tasks.map((t) => {
            const d = drafts[t.id] || {
              title: t.selected_title || "",
              tags: t.tags_csv || "",
              coverText: t.cover_text || "",
            };
            const liveTags = d.tags
              .replace(/，/g, ",")
              .split(",")
              .map((s) => s.trim().replace(/^#/, ""))
              .filter(Boolean);
            const mode = previewMode[t.id] || "video";
            const coverSrc = coverVer[t.id] || t.output_cover_url || "";
            const candList = candidates[t.id] || [];

            return (
              <div
                key={t.id}
                className="studio-panel flex flex-col gap-5 rounded-2xl p-5 sm:flex-row"
              >
                {/* 左侧：9:16 真机边框预览 + 信息流排版叠加层 */}
                <div className="mx-auto w-56 shrink-0 space-y-2.5 sm:mx-0">
                  <div className="flex rounded-xl border border-white/10 bg-black/50 p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setPreviewMode((p) => ({ ...p, [t.id]: "video" }))}
                      className={`flex flex-1 items-center justify-center gap-1 rounded-lg py-1 transition ${
                        mode === "video"
                          ? "bg-amber-500/20 text-amber-200"
                          : "text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      <Film className="h-3 w-3" /> 视频
                    </button>
                    <button
                      type="button"
                      onClick={() => setPreviewMode((p) => ({ ...p, [t.id]: "cover" }))}
                      className={`flex flex-1 items-center justify-center gap-1 rounded-lg py-1 transition ${
                        mode === "cover"
                          ? "bg-amber-500/20 text-amber-200"
                          : "text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      <ImageIcon className="h-3 w-3" /> 封面排版
                    </button>
                  </div>

                  <div className="relative overflow-hidden rounded-[26px] border-[5px] border-zinc-800 bg-black shadow-2xl ring-1 ring-white/10">
                    <div className="pointer-events-none absolute left-1/2 top-2 z-20 h-3 w-14 -translate-x-1/2 rounded-full bg-black/80" />
                    {mode === "cover" ? (
                      <div className="relative aspect-[9/16] w-full bg-black">
                        {coverSrc ? (
                          <img
                            src={coverSrc}
                            alt="封面预览"
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <div className="flex h-full items-center justify-center text-xs text-zinc-600">
                            暂无封面
                          </div>
                        )}
                        {/* 抖音/视频号 3:4 信息流居中裁切安全区参考线 */}
                        <div className="pointer-events-none absolute inset-x-0 top-1/2 z-10 aspect-[3/4] -translate-y-1/2 border border-dashed border-amber-400/60">
                          <span className="absolute right-1.5 top-1 rounded bg-black/70 px-1 py-0.5 font-mono text-[9px] text-amber-300">
                            3:4 安全区
                          </span>
                        </div>
                      </div>
                    ) : t.output_video_url ? (
                      <video
                        controls
                        poster={coverSrc || undefined}
                        src={t.output_video_url}
                        className="aspect-[9/16] w-full bg-black object-cover"
                      />
                    ) : (
                      <div className="flex aspect-[9/16] items-center justify-center text-xs text-zinc-600">
                        暂无视频
                      </div>
                    )}

                    {/* 模拟抖音/视频号底部信息流文案叠加层 */}
                    <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 bg-gradient-to-t from-black/85 via-black/45 to-transparent px-2.5 pb-10 pt-8 text-white">
                      <div className="text-[10px] font-semibold text-white/95">
                        @{primaryAccName}
                      </div>
                      <div className="mt-0.5 line-clamp-2 text-[10px] leading-snug text-white/90">
                        {d.title || "未填写标题"}
                        {liveTags.length > 0 && (
                          <span className="ml-1 text-amber-300">
                            {liveTags.slice(0, 4).map((tg) => `#${tg}`).join(" ")}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* 封面更换工具条 */}
                  <div className="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      onClick={() => handleGenCandidates(t)}
                      disabled={Boolean(loadingCand[t.id])}
                      className="flex items-center justify-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 py-1.5 text-[11px] text-amber-200 transition hover:bg-amber-500/20 disabled:opacity-50"
                    >
                      {loadingCand[t.id] ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Sparkles className="h-3 w-3" />
                      )}
                      抽 3 帧
                    </button>
                    <label className="flex cursor-pointer items-center justify-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] py-1.5 text-[11px] text-zinc-200 transition hover:border-amber-500/40 hover:text-amber-300">
                      <Upload className="h-3 w-3" /> 上传封面
                      <input
                        type="file"
                        accept="image/*"
                        className="hidden"
                        onChange={(e) => handleUploadCover(t.id, e)}
                      />
                    </label>
                  </div>

                  {/* P2 候选帧缩略图点选 */}
                  {candList.length > 0 && (
                    <div className="grid grid-cols-3 gap-1.5 pt-0.5">
                      {candList.map((c) => (
                        <button
                          key={c.filename}
                          type="button"
                          onClick={() => handleSelectCandidate(t.id, c.filename)}
                          className="group overflow-hidden rounded-lg border border-white/10 bg-black transition hover:border-amber-400"
                          title={`点击选用 ${c.label}`}
                        >
                          <img
                            src={c.url}
                            alt={c.label}
                            className="aspect-[9/16] w-full object-cover"
                          />
                          <div className="bg-black/80 py-0.5 text-center font-mono text-[9px] text-zinc-400 group-hover:text-amber-300">
                            {c.label}
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* 右侧：文案/排版编辑 + 备选标题 + 发布与手动下载 */}
                <div className="flex flex-1 flex-col justify-between space-y-4">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-xs font-semibold text-amber-400">
                        TASK #{t.id}
                      </span>
                      <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-300 ring-1 ring-emerald-500/30">
                        {t.status}
                      </span>
                    </div>

                    {/* P0 直接编辑标题 / 封面大字 / 话题标签 */}
                    <div className="space-y-2.5 rounded-xl border border-white/[0.08] bg-black/35 p-3">
                      <div>
                        <label className="mb-1 block text-[10px] font-medium text-zinc-400">
                          发布标题（实时同步真机排版预览）
                        </label>
                        <input
                          value={d.title}
                          onChange={(e) => setDraftField(t, "title", e.target.value)}
                          placeholder="填写作品标题..."
                          className="w-full rounded-lg border border-white/10 bg-black/60 px-2.5 py-1.5 text-xs text-white focus:border-amber-500/50 focus:outline-none"
                        />
                      </div>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        <div>
                          <label className="mb-1 block text-[10px] font-medium text-zinc-400">
                            封面大字（点「抽 3 帧」生效）
                          </label>
                          <input
                            value={d.coverText}
                            onChange={(e) => setDraftField(t, "coverText", e.target.value)}
                            placeholder="封面短句..."
                            className="w-full rounded-lg border border-white/10 bg-black/60 px-2.5 py-1.5 text-xs text-white focus:border-amber-500/50 focus:outline-none"
                          />
                        </div>
                        <div>
                          <label className="mb-1 block text-[10px] font-medium text-zinc-400">
                            话题标签（逗号分隔）
                          </label>
                          <input
                            value={d.tags}
                            onChange={(e) => setDraftField(t, "tags", e.target.value)}
                            placeholder="经典老歌,怀旧,港乐"
                            className="w-full rounded-lg border border-white/10 bg-black/60 px-2.5 py-1.5 text-xs text-white focus:border-amber-500/50 focus:outline-none"
                          />
                        </div>
                      </div>
                      <div className="flex justify-end">
                        <button
                          type="button"
                          onClick={() => saveMeta(t)}
                          className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[11px] text-emerald-300 transition hover:bg-emerald-500/20"
                        >
                          <Save className="h-3 w-3" /> 保存排版文案
                        </button>
                      </div>
                    </div>

                    {(t.script?.titles || []).length > 0 && (
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-1 text-[11px] font-medium text-zinc-400">
                          <Sparkles className="h-3 w-3 text-amber-400" />
                          AI 备选标题（点击填入）
                        </div>
                        {t.script.titles!.map((cand, i) => {
                          const selected = cand === d.title;
                          return (
                            <button
                              key={i}
                              onClick={() => chooseTitle(t, cand)}
                              className={`flex w-full items-center justify-between rounded-xl border px-3 py-1.5 text-left text-xs transition ${
                                selected
                                  ? "border-amber-500/50 bg-amber-500/10 text-amber-200"
                                  : "border-white/[0.07] bg-black/40 text-zinc-300 hover:border-white/20"
                              }`}
                            >
                              <span className="line-clamp-1 pr-2">{cand}</span>
                              {selected && <Check className="h-3.5 w-3.5 shrink-0 text-amber-400" />}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* 底部操作：手动下载/打开目录/复制文案 + 一键静默发布 */}
                  <div className="space-y-3 border-t border-white/[0.06] pt-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-[10px] text-zinc-500">
                        {coverSrc ? "已绑定 cover.jpg 封面" : "无自定义封面"}
                      </span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {t.output_video_url && (
                          <a
                            href={`${t.output_video_url}?download=1`}
                            download={`task_${t.id}_final_vertical.mp4`}
                            className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[11px] text-zinc-200 transition hover:border-amber-500/40 hover:text-amber-300"
                          >
                            <Download className="h-3 w-3" /> 下载成片
                          </a>
                        )}
                        {coverSrc && (
                          <a
                            href={`${t.output_cover_url}?download=1`}
                            download={`task_${t.id}_cover.jpg`}
                            className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[11px] text-zinc-200 transition hover:border-amber-500/40 hover:text-amber-300"
                          >
                            <Download className="h-3 w-3" /> 封面
                          </a>
                        )}
                        <button
                          onClick={async () => {
                            try {
                              await api.openTaskOutput(t.id);
                              setNotice(`已打开 TASK #${t.id} 成片目录，可直接拖拽上传`);
                            } catch (e: any) {
                              setNotice(`打开目录失败：${e.message}`);
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[11px] text-zinc-200 transition hover:border-cyan-500/40 hover:text-cyan-300"
                        >
                          <FolderOpen className="h-3 w-3" /> 打开目录
                        </button>
                        <button
                          onClick={async () => {
                            const hashStr = liveTags.map((tg) => `#${tg}`).join(" ");
                            const caption = `${d.title || ""}${hashStr ? ` ${hashStr}` : ""}`.trim();
                            try {
                              await navigator.clipboard.writeText(caption);
                              setNotice(`已复制 TASK #${t.id} 标题与话题标签，可直接 Ctrl+V 粘贴`);
                            } catch {
                              setNotice("复制失败，请手动选中标题复制");
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[11px] text-zinc-200 transition hover:border-emerald-500/40 hover:text-emerald-300"
                        >
                          <Copy className="h-3 w-3" /> 复制文案
                        </button>
                      </div>
                    </div>
                    <button
                      onClick={() => handlePublish(t)}
                      disabled={selectedAccIds.length === 0}
                      className="btn-primary flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs"
                    >
                      <Send className="h-3.5 w-3.5" />
                      {selectedAccIds.length >= 2
                        ? `一键分发至 ${selectedAccIds.length} 个账号（${publishMode === "draft" ? "草稿箱" : "直发"}）`
                        : publishMode === "draft"
                        ? "推送至所选账号草稿箱"
                        : "立即发表至所选账号"}
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
