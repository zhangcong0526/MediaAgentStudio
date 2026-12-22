import React, { useEffect, useMemo, useState } from "react";
import {
  Clock,
  ExternalLink,
  Eye,
  Flame,
  Loader2,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api, SourceAuthChannel, SourceChannel, SourceVideo, TrendItem } from "../api/client";

interface Props {
  onTaskCreated: () => void;
}

type Mode = "keyword" | "channel" | "url";
type SourcePlatform = "youtube" | "tiktok" | "x";

const CHANNELS_META: { key: SourcePlatform; label: string; hint: string }[] = [
  { key: "youtube", label: "YouTube", hint: "yt-dlp 原生支持关键词搜索、@账号抓取与单链下载" },
  { key: "tiktok", label: "TikTok", hint: "复用已登录 Profile 支持关键词搜索视频、账号名与单链下载" },
  { key: "x", label: "X", hint: "使用 twscrape 直连 GraphQL 搜索视频与 X News 中文热榜" },
];

const PLATFORM_STYLE: Record<string, { label: string; cls: string }> = {
  youtube: { label: "YouTube", cls: "bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/30" },
  tiktok: { label: "TikTok", cls: "bg-cyan-500/20 text-cyan-300 ring-1 ring-cyan-500/30" },
  x: { label: "X", cls: "bg-zinc-500/25 text-zinc-200 ring-1 ring-white/20" },
};

function fmtDuration(sec: number): string {
  if (!sec) return "--:--";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export const RadarPage: React.FC<Props> = ({ onTaskCreated }) => {
  const [mode, setMode] = useState<Mode>("keyword");
  const [targetPlatform, setTargetPlatform] = useState<SourcePlatform>("youtube");
  const [channels, setChannels] = useState<SourceChannel[]>([]);
  const [videos, setVideos] = useState<SourceVideo[]>([]);
  const [sourceAuths, setSourceAuths] = useState<SourceAuthChannel[]>([]);

  // 采集输入状态
  const [keyword, setKeyword] = useState("");
  const [searchLimit, setSearchLimit] = useState(10);
  const [sortBy, setSortBy] = useState<"relevance" | "date">("relevance");

  const [channelInput, setChannelInput] = useState("");
  const [channelLimit, setChannelLimit] = useState(8);
  const [saveMonitor, setSaveMonitor] = useState(true);

  const [importUrl, setImportUrl] = useState("");

  // 素材库筛选状态
  const [platformFilter, setPlatformFilter] = useState<string>("all");
  const [shortOnly, setShortOnly] = useState(false);
  const [activeResultIds, setActiveResultIds] = useState<number[] | null>(null);
  const [activeResultLabel, setActiveResultLabel] = useState<string>("");

  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; err?: boolean } | null>(null);
  const [previewVideo, setPreviewVideo] = useState<SourceVideo | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string>("");
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewErr, setPreviewErr] = useState<string>("");
  const [fallbackEmbed, setFallbackEmbed] = useState(false);

  useEffect(() => {
    setPreviewUrl("");
    setPreviewBusy(false);
    setPreviewErr("");
    setFallbackEmbed(false);
    if (!previewVideo) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPreviewVideo(null);
    };
    window.addEventListener("keydown", onKey);

    // 所有未缓存原片的平台（YouTube / TikTok / X）统一默认带登录态自动拉取 480p 预览
    // 若 YouTube 遇风控(403/验证登录态)失败，自动平滑回退到内嵌播放器，确保不黑屏报错
    let cancelled = false;
    if (!previewVideo.raw_video_path) {
      setPreviewBusy(true);
      api
        .preparePreview(previewVideo.id)
        .then((res) => {
          if (!cancelled) setPreviewUrl(res.preview_url);
        })
        .catch((e: any) => {
          if (cancelled) return;
          if (previewVideo.platform === "youtube" && previewVideo.external_id) {
            setFallbackEmbed(true);
            setPreviewErr(e.message || "");
          } else {
            setPreviewErr(e.message || "拉取预览失败");
          }
        })
        .finally(() => {
          if (!cancelled) setPreviewBusy(false);
        });
    }

    return () => {
      cancelled = true;
      window.removeEventListener("keydown", onKey);
    };
  }, [previewVideo]);

  const handleLoadCookiePreview = async () => {
    if (!previewVideo || previewBusy) return;
    setPreviewBusy(true);
    setPreviewErr("");
    try {
      const res = await api.preparePreview(previewVideo.id);
      setPreviewUrl(res.preview_url);
    } catch (e: any) {
      setPreviewErr(e.message || "拉取预览失败");
    } finally {
      setPreviewBusy(false);
    }
  };
  const trendPeriod = "daily" as const;
  const [trendSource, setTrendSource] = useState<"weibo" | "douyin" | "x">("weibo");
  const [autoTranslate, setAutoTranslate] = useState(true);
  const [trends, setTrends] = useState<TrendItem[]>([]);
  const [trendBusy, setTrendBusy] = useState(false);
  const [trendOffset, setTrendOffset] = useState(0);
  const [trendTotal, setTrendTotal] = useState(0);

  const activeTrendPlatform = trendSource;
  const isDomesticTrend = trendSource === "weibo" || trendSource === "douyin";
  const trendSourceLabel = trendSource === "weibo" ? "微博热搜" : trendSource === "douyin" ? "抖音热榜" : "X 热搜";

  const loadTrends = async (platform: string, period: "daily" | "weekly" | "monthly", refresh = false, offset = 0) => {
    setTrendBusy(true);
    try {
      const res = await api.getTrends(platform, period, 6, refresh, offset);
      setTrends(res.items || []);
      setTrendOffset(res.offset ?? 0);
      setTrendTotal(res.total ?? (res.items?.length || 0));
      if (refresh && res.error) {
        setMsg({ text: `热榜刷新提示：${res.error}`, err: true });
      }
    } catch {
      setTrends([]);
      setTrendTotal(0);
    } finally {
      setTrendBusy(false);
    }
  };

  const handleNextTrendsBatch = () => {
    const nextOffset = trendTotal > 6 ? (trendOffset + 6) % trendTotal : 0;
    const shouldRefresh = trendTotal <= 6 || nextOffset === 0;
    loadTrends(activeTrendPlatform, trendPeriod, shouldRefresh, nextOffset);
  };

  const load = async () => {
    const [c, v, s] = await Promise.all([
      api.listChannels(),
      api.listVideos(),
      api.listSourceAuth().catch(() => []),
    ]);
    setChannels(c);
    setVideos(v);
    setSourceAuths(s);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  useEffect(() => {
    setTrendOffset(0);
    loadTrends(activeTrendPlatform, trendPeriod, false, 0).catch(() => {});
  }, [activeTrendPlatform, trendPeriod]);

  const authMap = useMemo(() => {
    const m: Record<string, boolean> = {};
    for (const s of sourceAuths) m[s.platform] = s.logged_in;
    return m;
  }, [sourceAuths]);

  const scopedVideos = useMemo(() => {
    if (activeResultIds === null) return videos;
    const idSet = new Set(activeResultIds);
    return videos.filter((v) => idSet.has(v.id));
  }, [videos, activeResultIds]);

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: scopedVideos.length, youtube: 0, tiktok: 0, x: 0 };
    for (const v of scopedVideos) {
      c[v.platform] = (c[v.platform] || 0) + 1;
    }
    return c;
  }, [scopedVideos]);

  const handleSearch = async (overrideKw?: string) => {
    const q = (overrideKw ?? keyword).trim();
    if (!q) return;
    if (overrideKw) setKeyword(overrideKw);
    setBusy(true);
    setMsg({ text: `正在从 ${targetPlatform.toUpperCase()} 搜索「${q}」...` });
    try {
      const res = await api.searchRadar({
        keyword: q,
        limit: searchLimit,
        sort_by: sortBy,
        platform: targetPlatform,
      });
      setActiveResultIds(res.video_ids || []);
      setActiveResultLabel(`「${q}」`);
      setPlatformFilter("all");
      setMsg({ text: `搜索完成：命中 ${res.total_found} 条，新入库 ${res.new_videos} 条（仅展示本次结果，历史已保留）` });
      await load();
    } catch (e: any) {
      setMsg({ text: e.message, err: true });
    } finally {
      setBusy(false);
    }
  };

  const handleImportChannel = async () => {
    const ch = channelInput.trim();
    if (!ch) return;
    setBusy(true);
    setMsg({ text: `正在从 ${targetPlatform.toUpperCase()} 抓取「${ch}」...` });
    try {
      const res = await api.importChannel({
        channel: ch,
        limit: channelLimit,
        save_to_monitor: saveMonitor,
        platform: targetPlatform,
      });
      setChannelInput("");
      setActiveResultIds(res.video_ids || []);
      setActiveResultLabel(`@${res.channel_name}`);
      setPlatformFilter("all");
      setMsg({
        text: `已抓取「${res.channel_name}」：发现 ${res.total_found} 条，新入库 ${res.new_videos} 条${
          res.monitored ? "（已加入监控池）" : ""
        }`,
      });
      await load();
    } catch (e: any) {
      setMsg({ text: `账号抓取失败：${e.message}`, err: true });
    } finally {
      setBusy(false);
    }
  };

  const handleImportUrl = async () => {
    if (!importUrl.trim()) return;
    setBusy(true);
    setMsg(null);
    try {
      const v = await api.importUrl(importUrl.trim());
      setImportUrl("");
      setMsg({ text: `已捕获单条素材：《${v.title}》` });
      await load();
    } catch (e: any) {
      setMsg({ text: `导入失败：${e.message}`, err: true });
    } finally {
      setBusy(false);
    }
  };

  const handleScan = async () => {
    setBusy(true);
    setMsg({ text: "正在巡检监控池中的所有博主..." });
    try {
      const res = await api.scanRadar();
      setMsg({ text: `巡检完成：扫描 ${res.channels_scanned} 个频道，新入库 ${res.new_videos} 条` });
      await load();
    } catch (e: any) {
      setMsg({ text: `巡检失败：${e.message}`, err: true });
    } finally {
      setBusy(false);
    }
  };

  const handleClearUnused = async () => {
    const res = await api.clearUnusedVideos();
    setActiveResultIds(null);
    setActiveResultLabel("");
    setMsg({ text: `已清空 ${res.removed} 条未二创候选素材` });
    await load();
  };

  const handleStartCreation = async (videoId: number) => {
    try {
      await api.createTask(videoId, "weixin_channels");
      onTaskCreated();
    } catch (e: any) {
      setMsg({ text: `创建二创任务失败：${e.message}`, err: true });
    }
  };

  const filteredVideos = useMemo(() => {
    return scopedVideos.filter((v) => {
      if (platformFilter !== "all" && v.platform !== platformFilter) return false;
      if (shortOnly && (v.duration_sec <= 0 || v.duration_sec > 300)) return false;
      return true;
    });
  }, [scopedVideos, platformFilter, shortOnly]);

  const currentPlatMeta = CHANNELS_META.find((c) => c.key === targetPlatform)!;

  return (
    <div className="space-y-5">
      {/* 极简采集指挥栏 */}
      <section className="studio-panel relative overflow-hidden rounded-2xl p-5">
        <div className="pointer-events-none absolute -right-24 -top-24 h-52 w-52 rounded-full bg-amber-500/8 blur-3xl" />

        {/* 顶行：极简纯文字模式 Tab + 右侧巡检 */}
        <div className="relative flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="inline-flex rounded-xl border border-white/[0.08] bg-black/50 p-1">
              {[
                { key: "keyword" as Mode, label: "关键词", tip: "按中/英文关键词检索热点视频" },
                { key: "channel" as Mode, label: "账号名", tip: "按博主名或 @Handle 抓取最新视频" },
                { key: "url" as Mode, label: "链接", tip: "粘贴单条 YouTube / TikTok / X 视频链接" },
              ].map((t) => (
                <button
                  key={t.key}
                  title={t.tip}
                  onClick={() => {
                    setMode(t.key);
                    setMsg(null);
                  }}
                  className={`rounded-lg px-3.5 py-1.5 text-xs font-medium transition ${
                    mode === t.key
                      ? "bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/35"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {/* 渠道选择器（仅关键词 / 账号名模式显示，极简纯文字 + hover 说明） */}
            {mode !== "url" && (
              <div className="inline-flex rounded-xl border border-white/[0.08] bg-black/40 p-1">
                {CHANNELS_META.map((c) => {
                  const active = targetPlatform === c.key;
                  const logged = authMap[c.key];
                  return (
                    <button
                      key={c.key}
                      title={`${c.hint}（${logged ? "已在账号矩阵登录" : "未登录"}）`}
                      onClick={() => {
                        setTargetPlatform(c.key);
                        setMsg(null);
                      }}
                      className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs transition ${
                        active
                          ? "bg-white/10 font-medium text-white"
                          : "text-zinc-500 hover:text-zinc-200"
                      }`}
                    >
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${
                          logged ? "bg-emerald-400" : "bg-zinc-600"
                        }`}
                      />
                      {c.label}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <button
            onClick={handleScan}
            disabled={busy || channels.length === 0}
            title="巡检监控池中所有已订阅的博主"
            className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs text-zinc-200 transition hover:border-amber-500/40 hover:text-amber-300 disabled:opacity-40"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin text-amber-400" : ""}`} />
            巡检 ({channels.length})
          </button>
        </div>

        {/* 模式 1：关键词 */}
        {mode === "keyword" && (
          <div className="relative mt-4 space-y-3">
            <div className="flex flex-wrap gap-2">
              <div className="relative min-w-[240px] flex-1">
                <Search className="absolute left-3.5 top-2.5 h-4 w-4 text-zinc-500" />
                <input
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleSearch()}
                  placeholder={`在 ${currentPlatMeta.label} 按关键词检索（如 AI Agent、OpenAI）`}
                  className="w-full rounded-xl border border-white/10 bg-black/60 py-2 pl-10 pr-3 text-sm text-white placeholder:text-zinc-500 focus:border-amber-500/60 focus:outline-none"
                />
              </div>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as "relevance" | "date")}
                className="rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-zinc-200 focus:outline-none"
              >
                <option value="relevance">按相关性</option>
                <option value="date">按最新</option>
              </select>
              <select
                value={searchLimit}
                onChange={(e) => setSearchLimit(Number(e.target.value))}
                className="rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-zinc-200 focus:outline-none"
              >
                <option value={5}>5 条</option>
                <option value={10}>10 条</option>
                <option value={20}>20 条</option>
              </select>
              <button
                onClick={() => handleSearch()}
                disabled={busy || !keyword.trim()}
                className="btn-primary rounded-xl px-5 py-2 text-xs"
              >
                检索入库
              </button>
            </div>

            {/* 渠道联动热点脉冲榜（2×3 紧凑排行榜，最多 6 条，含新闻摘要与热度条） */}
            <div className="rounded-xl border border-white/[0.06] bg-black/35 p-3">
              <div className="mb-2.5 flex items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] font-semibold tracking-wide text-zinc-300">
                    热点脉冲
                  </span>
                  <div className="inline-flex rounded-lg border border-white/[0.08] bg-black/50 p-0.5">
                    <button
                      title="国内新浪微博实时热搜（点击后可自动转译英文去海外捞一手视频素材）"
                      onClick={() => setTrendSource("weibo")}
                      className={`rounded-md px-2 py-0.5 text-[10px] transition ${
                        trendSource === "weibo"
                          ? "bg-rose-500/20 font-medium text-rose-300"
                          : "text-zinc-500 hover:text-zinc-200"
                      }`}
                    >
                      微博热搜
                    </button>
                    <button
                      title="国内抖音实时热门话题（点击后可自动转译英文去海外捞一手视频素材）"
                      onClick={() => setTrendSource("douyin")}
                      className={`rounded-md px-2 py-0.5 text-[10px] transition ${
                        trendSource === "douyin"
                          ? "bg-cyan-500/20 font-medium text-cyan-300"
                          : "text-zinc-500 hover:text-zinc-200"
                      }`}
                    >
                      抖音热榜
                    </button>
                    <button
                      title="海外 X 社交媒体实时趋势话题（需先在「账号矩阵」登录 X）"
                      onClick={() => setTrendSource("x")}
                      className={`rounded-md px-2 py-0.5 text-[10px] transition ${
                        trendSource === "x"
                          ? "bg-white/15 font-medium text-white"
                          : "text-zinc-500 hover:text-zinc-200"
                      }`}
                    >
                      X 热搜
                    </button>
                  </div>
                  <span className="rounded-md border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                    实时
                  </span>
                  {isDomesticTrend && (
                    <label
                      title="点击国内热搜/抖音热榜词时，先调用 AI 提炼成英文关键词，再去当前所选海外渠道捞一手素材"
                      className="flex cursor-pointer items-center gap-1 text-[10px] text-zinc-400"
                    >
                      <input
                        type="checkbox"
                        checked={autoTranslate}
                        onChange={(e) => setAutoTranslate(e.target.checked)}
                        className="accent-amber-500"
                      />
                      AI转英文捞片
                    </label>
                  )}
                </div>

                <div className="flex items-center gap-1">
                  <button
                    onClick={() => loadTrends(activeTrendPlatform, trendPeriod, true, 0)}
                    disabled={trendBusy}
                    title={`立即强制刷新最新 ${trendSourceLabel}`}
                    className="flex items-center gap-1 rounded-lg px-2 py-1 text-[10px] text-zinc-400 transition hover:bg-white/[0.05] hover:text-emerald-300 disabled:opacity-40"
                  >
                    <RefreshCw className={`h-3 w-3 ${trendBusy ? "animate-spin text-emerald-400" : ""}`} />
                    刷新
                  </button>
                  <button
                    onClick={handleNextTrendsBatch}
                    disabled={trendBusy}
                    title={`切换下一批热点（当前第 ${Math.floor(trendOffset / 6) + 1} 批，共 ${trendTotal} 条）`}
                    className="flex items-center gap-1 rounded-lg px-2 py-1 text-[10px] text-zinc-300 transition hover:bg-white/[0.05] hover:text-amber-300 disabled:opacity-40"
                  >
                    换一批
                  </button>
                </div>
              </div>

              {trends.length === 0 ? (
                <div className="py-4 text-center text-[11px] text-zinc-500">
                  {trendBusy
                    ? `正在拉取 ${trendSourceLabel}...`
                    : trendSource === "x"
                    ? "点击右上角「换一批」将从你已登录的 X 抓取实时热搜"
                    : `暂无当日 ${trendSourceLabel}，点击右上角「换一批」拉取`}
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-2 md:grid-cols-2 lg:grid-cols-3">
                  {trends.map((item, idx) => {
                    const rankNum = item.rank ?? (trendOffset + idx + 1);
                    const rank = String(rankNum).padStart(2, "0");
                    const hasZhSummary =
                      item.platform === "x" &&
                      item.source !== "用户检索" &&
                      !/trending/i.test(item.summary || "") &&
                      /[\u4e00-\u9fff]/.test(item.summary || "");
                    const mainTitle = hasZhSummary ? item.summary : item.keyword;
                    const subTitle = hasZhSummary
                      ? `原词：${item.keyword}`
                      : item.summary || `${item.source} · 点击立即检索相关视频`;
                    const tip = [
                      item.keyword,
                      item.summary ? `说明：${item.summary}` : "",
                      `来源：${item.source}`,
                      item.traffic ? `热度：${item.traffic}` : `频次：${item.hits}`,
                    ]
                      .filter(Boolean)
                      .join("\n");
                    return (
                      <button
                        key={`${item.platform}-${item.keyword}-${item.source}`}
                        disabled={busy}
                        title={tip}
                        onClick={async () => {
                          setSortBy("relevance");
                          let query = item.keyword;
                          if (isDomesticTrend && autoTranslate) {
                            setBusy(true);
                            setMsg({ text: `正在用 AI 将「${item.keyword}」提炼为海外英文检索词...` });
                            try {
                              const tr = await api.translateTopic(item.keyword, targetPlatform);
                              if (tr.query) query = tr.query;
                            } catch {
                              // 回退原词
                            } finally {
                              setBusy(false);
                            }
                          }
                          handleSearch(query);
                        }}
                        className="group flex flex-col justify-between gap-1.5 rounded-lg border border-white/[0.06] bg-white/[0.025] px-3 py-2 text-left transition hover:border-amber-500/40 hover:bg-amber-500/[0.06] disabled:opacity-50"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <span
                              className={`shrink-0 font-mono text-[11px] font-bold ${
                                idx === 0
                                  ? "text-amber-400"
                                  : idx < 3
                                  ? "text-orange-300/90"
                                  : "text-zinc-500"
                              }`}
                            >
                              {rank}
                            </span>
                            <span className="truncate text-xs font-medium text-zinc-100 group-hover:text-amber-200">
                              {mainTitle}
                            </span>
                          </div>
                          <span className="shrink-0 font-mono text-[10px] text-amber-400/90">
                            {item.traffic || `×${item.hits}`}
                          </span>
                        </div>

                        <div className="h-1 w-full overflow-hidden rounded-full bg-white/[0.06]">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-amber-500 to-orange-500 transition-all duration-500"
                            style={{ width: `${item.score_pct || 40}%` }}
                          />
                        </div>

                        <p className="line-clamp-1 text-[10px] text-zinc-500 group-hover:text-zinc-400">
                          {subTitle}
                        </p>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        {/* 模式 2：账号名 */}
        {mode === "channel" && (
          <div className="relative mt-4 space-y-2.5">
            <div className="flex flex-wrap gap-2">
              <input
                value={channelInput}
                onChange={(e) => setChannelInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleImportChannel()}
                placeholder={`输入 ${currentPlatMeta.label} 博主名或 @handle（如 Fireship、@OpenAI）`}
                className="min-w-[240px] flex-1 rounded-xl border border-white/10 bg-black/60 px-3.5 py-2 text-sm text-white placeholder:text-zinc-500 focus:border-amber-500/60 focus:outline-none"
              />
              <select
                value={channelLimit}
                onChange={(e) => setChannelLimit(Number(e.target.value))}
                className="rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-zinc-200 focus:outline-none"
              >
                <option value={5}>最近 5 条</option>
                <option value={8}>最近 8 条</option>
                <option value={15}>最近 15 条</option>
              </select>
              <button
                onClick={handleImportChannel}
                disabled={busy || !channelInput.trim()}
                className="btn-primary rounded-xl px-5 py-2 text-xs"
              >
                抓取博主
              </button>
            </div>
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-zinc-400">
              <input
                type="checkbox"
                checked={saveMonitor}
                onChange={(e) => setSaveMonitor(e.target.checked)}
                className="accent-amber-500"
              />
              同时加入长期监控池（每 2 小时自动巡检）
            </label>
          </div>
        )}

        {/* 模式 3：单链 */}
        {mode === "url" && (
          <div className="relative mt-4 flex flex-wrap gap-2">
            <input
              value={importUrl}
              onChange={(e) => setImportUrl(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleImportUrl()}
              placeholder="粘贴任意 YouTube / TikTok / X 视频链接..."
              className="min-w-[240px] flex-1 rounded-xl border border-white/10 bg-black/60 px-3.5 py-2 text-sm text-white placeholder:text-zinc-500 focus:border-amber-500/60 focus:outline-none"
            />
            <button
              onClick={handleImportUrl}
              disabled={busy || !importUrl.trim()}
              className="btn-primary rounded-xl px-5 py-2 text-xs"
            >
              抓取入库
            </button>
          </div>
        )}

        {msg && (
          <div
            className={`mt-3 rounded-lg px-3 py-1.5 text-xs ${
              msg.err
                ? "border border-rose-500/30 bg-rose-500/10 text-rose-300"
                : "border border-emerald-500/20 bg-emerald-500/10 text-emerald-300"
            }`}
          >
            {msg.text}
          </div>
        )}

        {channels.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-1.5 border-t border-white/[0.06] pt-3">
            <span className="mr-1 text-[11px] text-zinc-500">已监控：</span>
            {channels.map((c) => (
              <div
                key={c.id}
                title={c.url}
                className="flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-black/40 py-0.5 pl-2.5 pr-1.5 text-[11px]"
              >
                <span className="text-zinc-200">{c.name}</span>
                <button
                  onClick={() => api.deleteChannel(c.id).then(load)}
                  className="rounded-full p-0.5 text-zinc-600 transition hover:text-rose-400"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* 候选热点素材库 + 极简渠道计数筛选条 */}
      <section>
        <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold text-zinc-200">
              {activeResultIds !== null ? `本次结果 ${activeResultLabel}` : "历史素材库"}
            </h2>
            {activeResultIds !== null && (
              <button
                onClick={() => {
                  setActiveResultIds(null);
                  setActiveResultLabel("");
                }}
                className="rounded-lg border border-amber-500/35 bg-amber-500/10 px-2.5 py-1 text-[11px] text-amber-300 transition hover:bg-amber-500/20"
              >
                查看全部历史 ({videos.length})
              </button>
            )}
            <div className="inline-flex rounded-lg border border-white/[0.08] bg-black/40 p-0.5">
              {[
                { key: "all", label: "全部" },
                { key: "youtube", label: "YouTube" },
                { key: "tiktok", label: "TikTok" },
                { key: "x", label: "X" },
              ].map((pf) => (
                <button
                  key={pf.key}
                  onClick={() => setPlatformFilter(pf.key)}
                  title={`筛选来源渠道：${pf.label}`}
                  className={`rounded-md px-2.5 py-1 text-[11px] transition ${
                    platformFilter === pf.key
                      ? "bg-white/10 font-medium text-white"
                      : "text-zinc-500 hover:text-zinc-300"
                  }`}
                >
                  {pf.label}
                  <span className="ml-1 font-mono text-[10px] text-zinc-500">
                    {counts[pf.key] ?? 0}
                  </span>
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <button
              onClick={() => setShortOnly((v) => !v)}
              title="仅显示时长不超过 5 分钟的短视频"
              className={`rounded-lg border px-2.5 py-1 text-[11px] transition ${
                shortOnly
                  ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
                  : "border-white/[0.08] bg-black/40 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              ≤5min
            </button>

            {videos.length > 0 && (
              <button
                onClick={handleClearUnused}
                title="清空尚未创建二创任务的候选素材"
                className="flex items-center gap-1 rounded-lg border border-white/[0.08] bg-black/40 px-2.5 py-1 text-[11px] text-zinc-400 transition hover:border-rose-500/40 hover:text-rose-300"
              >
                <Trash2 className="h-3 w-3" /> 清空
              </button>
            )}
          </div>
        </div>

        {filteredVideos.length === 0 ? (
          <div className="studio-panel flex flex-col items-center justify-center rounded-2xl border-dashed py-14 text-center">
            <Play className="mb-2.5 h-7 w-7 text-amber-500/60" />
            <p className="text-sm font-medium text-zinc-200">
              {videos.length === 0 ? "素材库还是空的" : "当前筛选渠道暂无视频"}
            </p>
            <p className="mt-1 text-xs text-zinc-500">
              {videos.length === 0
                ? "点击上方任意热词或输入关键词，几秒即可抓回一批海外热点"
                : "切换上方渠道筛选或关闭 ≤5min 试试"}
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {filteredVideos.map((v, idx) => {
              const pStyle = PLATFORM_STYLE[v.platform] || {
                label: v.platform,
                cls: "bg-zinc-700/40 text-zinc-300",
              };
              return (
                <article
                  key={v.id}
                  style={{ animationDelay: `${Math.min(idx * 35, 240)}ms` }}
                  className="studio-card animate-fade-up group flex flex-col overflow-hidden rounded-2xl"
                >
                  {previewVideo?.id === v.id ? (
                    <div className="relative aspect-video w-full bg-black">
                      {v.raw_video_path || previewUrl ? (
                        <video
                          controls
                          autoPlay
                          src={previewUrl || `/api/radar/videos/${v.id}/raw`}
                          className="h-full w-full"
                        />
                      ) : fallbackEmbed && v.platform === "youtube" && v.external_id ? (
                        <iframe
                          src={`https://www.youtube.com/embed/${v.external_id}?autoplay=1&rel=0`}
                          title={v.title}
                          className="h-full w-full border-0"
                          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                          allowFullScreen
                        />
                      ) : (
                        <div className="flex h-full flex-col items-center justify-center gap-2 p-4 text-center text-[11px] text-zinc-400">
                          {previewBusy ? (
                            <>
                              <Loader2 className="h-6 w-6 animate-spin text-amber-400" />
                              <span className="text-zinc-300">带登录态加载 360p 预览...</span>
                            </>
                          ) : (
                            <>
                              <span className="line-clamp-2 text-rose-300/90">
                                {previewErr || "正在准备 360p 预览..."}
                              </span>
                              <button
                                onClick={handleLoadCookiePreview}
                                className="rounded-md border border-amber-500/40 bg-amber-500/15 px-3 py-1 text-[11px] text-amber-200 hover:bg-amber-500/25"
                              >
                                重试 360p 预览
                              </button>
                            </>
                          )}
                        </div>
                      )}
                      <button
                        type="button"
                        onClick={() => setPreviewVideo(null)}
                        title="收起预览 (ESC)"
                        className="absolute right-2 top-2 z-10 flex h-6 w-6 items-center justify-center rounded-full bg-black/75 text-zinc-200 ring-1 ring-white/20 backdrop-blur transition hover:bg-black hover:text-white"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setPreviewVideo(v)}
                      title="点击在卡片内直接预览播放"
                      className="relative aspect-video w-full overflow-hidden bg-zinc-900 text-left"
                    >
                      {v.thumbnail_url ? (
                        <img
                          src={v.thumbnail_url}
                          alt={v.title}
                          loading="lazy"
                          className="h-full w-full object-cover transition duration-500 group-hover:scale-105"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-zinc-900 to-zinc-950">
                          <Play className="h-9 w-9 text-zinc-700" />
                        </div>
                      )}
                      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/80 via-black/10 to-transparent" />
                      {/* 居中悬停播放按钮 */}
                      <div className="pointer-events-none absolute inset-0 flex items-center justify-center opacity-0 transition duration-200 group-hover:opacity-100">
                        <span className="flex h-12 w-12 items-center justify-center rounded-full bg-amber-500/90 text-zinc-950 shadow-xl ring-4 ring-black/40">
                          <Play className="ml-0.5 h-5 w-5 fill-current" />
                        </span>
                      </div>
                      <span className={`absolute left-2.5 top-2.5 rounded-md px-2 py-0.5 text-[10px] font-semibold backdrop-blur-md ${pStyle.cls}`}>
                        {pStyle.label}
                      </span>
                      <span className="absolute bottom-2 right-2.5 flex items-center gap-1 rounded bg-black/75 px-1.5 py-0.5 font-mono text-[10px] text-zinc-200">
                        <Clock className="h-2.5 w-2.5 text-zinc-400" />
                        {fmtDuration(v.duration_sec)}
                      </span>
                      <div className="absolute bottom-2 left-2.5 flex items-center gap-1 rounded bg-black/75 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-400">
                        <Flame className="h-3 w-3 fill-amber-400/30" />
                        {v.heat_score}
                      </div>
                    </button>
                  )}

                  <div className="flex flex-1 flex-col justify-between p-3.5">
                    <div>
                      <h3 className="line-clamp-2 text-[13px] font-semibold leading-snug text-zinc-100 group-hover:text-amber-200">
                        {v.title}
                      </h3>
                      <div className="mt-2 flex items-center justify-between text-[11px] text-zinc-500">
                        <span className="truncate">{v.author || "海外创作者"}</span>
                        <span className="flex shrink-0 items-center gap-1 font-mono">
                          <Eye className="h-3 w-3" />
                          {v.view_count.toLocaleString()}
                        </span>
                      </div>
                    </div>

                    <div className="mt-3 flex items-center justify-between gap-2 border-t border-white/[0.06] pt-2.5">
                      <div className="flex items-center gap-2.5">
                        <a
                          href={v.url}
                          target="_blank"
                          rel="noreferrer"
                          className="flex items-center gap-1 text-[11px] text-zinc-400 transition hover:text-zinc-100"
                        >
                          原片 <ExternalLink className="h-3 w-3" />
                        </a>
                      </div>
                      <button
                        onClick={() => handleStartCreation(v.id)}
                        className="btn-primary flex items-center gap-1 rounded-lg px-3 py-1.5 text-[11px]"
                      >
                        <Sparkles className="h-3 w-3" />
                        一键 AI 二创
                      </button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
};
