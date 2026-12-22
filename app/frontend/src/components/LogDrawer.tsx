import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Eraser, Terminal } from "lucide-react";
import { api, LogEntry } from "../api/client";

export const LogDrawer: React.FC = () => {
  const [open, setOpen] = useState(false);
  const [onlyError, setOnlyError] = useState(false);
  const [connected, setConnected] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.recentLogs().then(setLogs).catch(() => {});

    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${window.location.host}/ws/logs`);
    ws.onopen = () => setConnected(true);
    ws.onclose = () => setConnected(false);
    ws.onmessage = (evt) => {
      try {
        const entry: LogEntry = JSON.parse(evt.data);
        setLogs((prev) => [...prev.slice(-199), entry]);
      } catch {
        // ignore
      }
    };
    return () => ws.close();
  }, []);

  useEffect(() => {
    if (open) {
      endRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [logs, open]);

  const filtered = onlyError ? logs.filter((l) => l.level === "ERROR") : logs;
  const latest = logs[logs.length - 1];

  return (
    <div className="z-20 border-t border-white/[0.07] bg-[#0A0A0D]/95 backdrop-blur-xl">
      <div className="flex items-center justify-between px-4 py-2">
        <button
          onClick={() => setOpen((o) => !o)}
          className="flex flex-1 items-center gap-3 text-left text-xs text-zinc-400 hover:text-zinc-200"
        >
          <span className="flex items-center gap-2 font-mono font-semibold text-zinc-200">
            <Terminal className="h-3.5 w-3.5 text-amber-400" />
            CONSOLE
          </span>
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              connected ? "bg-emerald-400 shadow-[0_0_6px_#10b981]" : "bg-zinc-600"
            }`}
          />
          <span className="rounded bg-white/[0.05] px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">
            {logs.length} events
          </span>
          {!open && latest && (
            <span className="hidden truncate font-mono text-[11px] text-zinc-500 md:inline">
              [{latest.stage}] {latest.message}
            </span>
          )}
        </button>

        <div className="flex items-center gap-2">
          {open && (
            <>
              <button
                onClick={() => setOnlyError((v) => !v)}
                className={`rounded px-2 py-0.5 font-mono text-[10px] transition ${
                  onlyError
                    ? "bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40"
                    : "text-zinc-500 hover:bg-white/[0.05] hover:text-zinc-300"
                }`}
              >
                ONLY ERRORS
              </button>
              <button
                onClick={() => setLogs([])}
                title="清空当前视图"
                className="rounded p-1 text-zinc-500 hover:bg-white/[0.05] hover:text-zinc-300"
              >
                <Eraser className="h-3.5 w-3.5" />
              </button>
            </>
          )}
          <button
            onClick={() => setOpen((o) => !o)}
            className="rounded p-1 text-zinc-400 hover:bg-white/[0.05] hover:text-white"
          >
            {open ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {open && (
        <div className="h-44 overflow-y-auto border-t border-white/[0.05] bg-black/50 px-4 py-2 font-mono text-[11px] leading-5">
          {filtered.length === 0 ? (
            <div className="py-6 text-center text-zinc-600">
              等待 Agent 事件流... 导入链接或点击巡检后将实时输出各阶段遥测日志
            </div>
          ) : (
            filtered.map((l, idx) => (
              <div key={l.id ?? idx} className="flex items-start gap-2.5 py-0.5 hover:bg-white/[0.02]">
                <span className="shrink-0 text-zinc-600">
                  {l.created_at ? new Date(l.created_at).toLocaleTimeString() : "--:--:--"}
                </span>
                <span
                  className={`shrink-0 rounded px-1.5 text-[10px] font-semibold ${
                    l.level === "ERROR"
                      ? "bg-rose-500/20 text-rose-300"
                      : l.level === "WARN"
                      ? "bg-amber-500/20 text-amber-300"
                      : "bg-white/[0.06] text-amber-200/90"
                  }`}
                >
                  {l.stage}
                </span>
                {l.task_id && <span className="shrink-0 text-amber-400">#{l.task_id}</span>}
                <span className={l.level === "ERROR" ? "text-rose-300" : "text-zinc-300"}>
                  {l.message}
                </span>
              </div>
            ))
          )}
          <div ref={endRef} />
        </div>
      )}
    </div>
  );
};
