import React, { useEffect, useState } from "react";
import {
  CheckSquare,
  Cpu,
  HardDrive,
  Radar,
  Radio,
  Settings,
  UserCheck,
  Workflow,
} from "lucide-react";
import { api, HealthResponse } from "./api/client";
import { LogDrawer } from "./components/LogDrawer";
import { AccountsPage } from "./pages/AccountsPage";
import { PipelinePage } from "./pages/PipelinePage";
import { RadarPage } from "./pages/RadarPage";
import { ReviewPage } from "./pages/ReviewPage";
import { SettingsPage } from "./pages/SettingsPage";

type TabKey = "radar" | "pipeline" | "review" | "accounts" | "settings";

const NAV: { key: TabKey; label: string; sub: string; icon: React.ReactNode }[] = [
  { key: "radar", label: "选题雷达", sub: "Radar", icon: <Radar className="h-4 w-4" /> },
  { key: "pipeline", label: "二创产线", sub: "Pipeline", icon: <Workflow className="h-4 w-4" /> },
  { key: "review", label: "审核发布", sub: "Studio", icon: <CheckSquare className="h-4 w-4" /> },
  { key: "accounts", label: "账号矩阵", sub: "Accounts", icon: <UserCheck className="h-4 w-4" /> },
  { key: "settings", label: "导演台设置", sub: "Config", icon: <Settings className="h-4 w-4" /> },
];

export default function App() {
  const [tab, setTab] = useState<TabKey>("radar");
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    const fetchHealth = () => api.health().then(setHealth).catch(() => {});
    fetchHealth();
    const timer = setInterval(fetchHealth, 6000);
    return () => clearInterval(timer);
  }, []);

  const readyTools = health ? Object.values(health.tools).filter(Boolean).length : 0;
  const totalTools = health ? Object.keys(health.tools).length : 8;

  return (
    <div className="flex h-screen flex-col overflow-hidden text-zinc-100">
      {/* 顶部广播级毛玻璃状态栏 */}
      <header className="z-20 flex h-14 shrink-0 items-center justify-between border-b border-white/[0.07] bg-[#0B0B0D]/80 px-5 backdrop-blur-xl">
        <div className="flex items-center gap-3">
          <div className="relative flex h-8 w-8 items-center justify-center rounded-xl bg-gradient-to-br from-amber-400 via-orange-500 to-rose-600 shadow-lg shadow-amber-500/20">
            <Radio className="h-4 w-4 text-zinc-950 stroke-[2.5]" />
            <span className="absolute -right-0.5 -top-0.5 flex h-2.5 w-2.5">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
              <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-emerald-400 ring-2 ring-[#0B0B0D]" />
            </span>
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-bold tracking-wide text-white">MEDIAAGENT</span>
              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold tracking-wider text-amber-400 ring-1 ring-amber-500/30">
                STUDIO
              </span>
            </div>
            <p className="text-[10px] tracking-wide text-zinc-500">
              OVERSEAS RE-CREATION · 微信视频号全自动导演台
            </p>
          </div>
        </div>

        {/* 右侧硬件与存储遥测胶囊 */}
        <div className="flex items-center gap-2.5 text-xs">
          <div className="flex items-center gap-2 rounded-full border border-white/[0.08] bg-zinc-900/80 px-3 py-1.5">
            <Cpu
              className={`h-3.5 w-3.5 ${
                health?.locks.gpu_busy ? "animate-pulse text-amber-400" : "text-emerald-400"
              }`}
            />
            <span className="font-mono text-[11px] text-zinc-300">
              RTX 4050 · {health?.locks.gpu_busy ? "RENDERING" : "IDLE"}
            </span>
          </div>

          <div className="hidden items-center gap-2 rounded-full border border-white/[0.08] bg-zinc-900/80 px-3 py-1.5 md:flex">
            <HardDrive className="h-3.5 w-3.5 text-amber-400" />
            <span className="font-mono text-[11px] text-zinc-400">
              {health?.root_dir || "D:\\MediaAgentStudio"}
            </span>
          </div>

          <div className="hidden items-center gap-1.5 rounded-full border border-emerald-500/20 bg-emerald-500/10 px-2.5 py-1.5 font-mono text-[11px] text-emerald-300 sm:flex">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            CLI {readyTools}/{totalTools}
          </div>
        </div>
      </header>

      {/* 主工作区 */}
      <div className="flex flex-1 overflow-hidden">
        {/* 左侧导演台导航栏 */}
        <aside className="flex w-56 shrink-0 flex-col justify-between border-r border-white/[0.06] bg-[#0F0F13]/90 p-3.5">
          <div className="space-y-1.5">
            <div className="px-2.5 pb-1.5 text-[10px] font-semibold uppercase tracking-widest text-zinc-500">
              Workflow
            </div>
            {NAV.map((item) => {
              const active = tab === item.key;
              return (
                <button
                  key={item.key}
                  onClick={() => setTab(item.key)}
                  className={`group relative flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left transition-all ${
                    active
                      ? "bg-gradient-to-r from-amber-500/18 to-orange-500/5 text-amber-300 ring-1 ring-amber-500/30"
                      : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100"
                  }`}
                >
                  {active && (
                    <span className="absolute left-0 top-2 bottom-2 w-1 rounded-r-full bg-amber-400 shadow-[0_0_12px_#f59e0b]" />
                  )}
                  <span className="flex items-center gap-2.5 text-xs font-medium">
                    <span className={active ? "text-amber-400" : "text-zinc-500 group-hover:text-zinc-300"}>
                      {item.icon}
                    </span>
                    {item.label}
                  </span>
                  <span className="font-mono text-[10px] text-zinc-600 group-hover:text-zinc-400">
                    {item.sub}
                  </span>
                </button>
              );
            })}
          </div>

          {/* 底部工具链状态卡片 */}
          <div className="rounded-xl border border-white/[0.06] bg-black/40 p-3">
            <div className="mb-2 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
              <span>Local Engine</span>
              <span className="font-mono text-emerald-400">ONLINE</span>
            </div>
            <div className="grid grid-cols-2 gap-x-2 gap-y-1.5">
              {health &&
                Object.entries(health.tools).map(([k, ok]) => (
                  <div key={k} className="flex items-center gap-1.5 font-mono text-[10px] text-zinc-400">
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                        ok ? "bg-emerald-400 shadow-[0_0_6px_#10b981]" : "bg-rose-500"
                      }`}
                    />
                    <span className="truncate">{k}</span>
                  </div>
                ))}
            </div>
          </div>
        </aside>

        {/* 右侧滚动内容舞台 */}
        <main className="flex-1 overflow-y-auto px-7 py-6">
          <div className="mx-auto max-w-7xl animate-fade-up" key={tab}>
            {tab === "radar" && <RadarPage onTaskCreated={() => setTab("pipeline")} />}
            {tab === "pipeline" && <PipelinePage onGoReview={() => setTab("review")} />}
            {tab === "review" && <ReviewPage />}
            {tab === "accounts" && <AccountsPage />}
            {tab === "settings" && <SettingsPage />}
          </div>
        </main>
      </div>

      {/* 底部广播级实时日志终端 */}
      <LogDrawer />
    </div>
  );
}
