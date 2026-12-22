import React, { useEffect, useState } from "react";
import {
  Check,
  Clapperboard,
  Copy,
  Globe,
  LogIn,
  Music2,
  Play,
  Plus,
  QrCode,
  ShieldCheck,
  Trash2,
  Upload,
  UserCheck,
} from "lucide-react";
import { api, PublishAccount, SourceAuthChannel } from "../api/client";

function formatLocalTime(iso: string | null): string {
  if (!iso) return "未同步";
  const normalized = iso.endsWith("Z") || /[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

const SOURCE_ICON: Record<string, { icon: React.ReactNode; badgeCls: string }> = {
  youtube: {
    icon: <Play className="h-3.5 w-3.5 fill-current" />,
    badgeCls: "bg-rose-500/15 text-rose-300 ring-1 ring-rose-500/30",
  },
  tiktok: {
    icon: <Music2 className="h-3.5 w-3.5" />,
    badgeCls: "bg-cyan-500/15 text-cyan-300 ring-1 ring-cyan-500/30",
  },
  x: {
    icon: <Globe className="h-3.5 w-3.5" />,
    badgeCls: "bg-zinc-500/20 text-zinc-200 ring-1 ring-white/15",
  },
};

export const AccountsPage: React.FC = () => {
  const [accounts, setAccounts] = useState<PublishAccount[]>([]);
  const [sourceAuths, setSourceAuths] = useState<SourceAuthChannel[]>([]);
  const [name, setName] = useState("");
  const [platform, setPlatform] = useState("weixin_channels");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [copiedId, setCopiedId] = useState<number | null>(null);

  const load = async () => {
    const [a, s] = await Promise.all([api.listAccounts(), api.listSourceAuth()]);
    setAccounts(a);
    setSourceAuths(s);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const handleAdd = async () => {
    if (!name.trim()) {
      setMsg("请先填写账号备注名（例如：AI科技主号），再点击新增账号。");
      return;
    }
    setBusy(true);
    try {
      await api.addAccount({ platform, name: name.trim() });
      setName("");
      setMsg("已添加发布账号，点击右侧「登录」即可绑定。");
      await load();
    } catch (e: any) {
      setMsg(`添加失败：${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleLogin = async (id: number) => {
    const res = await api.loginAccount(id);
    setMsg(res.message);
  };

  const handleCheck = async (id: number) => {
    setMsg("正在后台检测发布账号登录态...");
    try {
      const res = await api.checkAccount(id);
      setMsg(`检测完成：${res.status === "ACTIVE" ? "登录有效" : res.status}`);
      await load();
    } catch (e: any) {
      setMsg(`检测失败：${e.message}`);
    }
  };

  const handleSourceLogin = async (plat: string) => {
    try {
      const res = await api.loginSourceAuth(plat);
      setMsg(res.message);
      setTimeout(() => load().catch(() => {}), 8000);
    } catch (e: any) {
      setMsg(`启动登录窗口失败：${e.message}`);
    }
  };

  const handleSourceCheck = async (plat: string, label: string) => {
    setMsg(`正在复用本地 Profile 静默检测并刷新 ${label} Cookie...`);
    try {
      const res = await api.checkSourceAuth(plat);
      setMsg(
        res.ok
          ? `${label} 登录态有效，已同步 ${res.cookie_count} 条 Cookie（后续爬取免二次登录）`
          : `${label} 未检测到有效登录态，请点「登录」`
      );
      await load();
    } catch (e: any) {
      setMsg(`检测失败：${e.message}`);
    }
  };

  const handleSourceUpload = async (plat: string, label: string, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      await api.uploadSourceCookies(plat, file);
      setMsg(`已手动导入 ${label} cookies.txt，后续爬取将自动挂载！`);
      await load();
    } catch (err: any) {
      setMsg(`导入失败：${err.message}`);
    } finally {
      e.target.value = "";
    }
  };

  const handleCopyPath = async (acc: PublishAccount) => {
    try {
      await navigator.clipboard.writeText(acc.profile_dir);
      setCopiedId(acc.id);
      setMsg(`已复制 Profile 路径：${acc.profile_dir}`);
      setTimeout(() => setCopiedId(null), 1600);
    } catch {
      // ignore
    }
  };

  return (
    <div className="max-w-4xl space-y-6">
      {msg && (
        <div className="rounded-xl border border-amber-500/25 bg-amber-500/10 px-4 py-2 text-xs text-amber-200">
          {msg}
        </div>
      )}

      {/* 分区一：海外采集渠道登录态 */}
      <section className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 px-1">
          <div>
            <h2 className="text-sm font-bold text-white">海外采集渠道登录态</h2>
            <p className="text-[11px] text-zinc-400">
              登录一次后自动导出并持久化 Cookie（D:\MediaAgentStudio\data\cookies），后续爬取直接复用、免二次登录
            </p>
          </div>
          <span className="font-mono text-[10px] text-zinc-500">AUTO-ATTACH TO YT-DLP</span>
        </div>

        <div className="studio-panel divide-y divide-white/[0.06] overflow-hidden rounded-2xl">
          {sourceAuths.map((s) => {
            const meta = SOURCE_ICON[s.platform] || SOURCE_ICON.youtube;
            return (
              <div
                key={s.platform}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 transition hover:bg-white/[0.025]"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${meta.badgeCls}`}>
                    {meta.icon}
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold text-white">{s.label}</span>
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px] font-medium ${
                          s.logged_in
                            ? "bg-emerald-500/12 text-emerald-300"
                            : "bg-white/[0.06] text-zinc-400"
                        }`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${
                            s.logged_in ? "bg-emerald-400" : "bg-zinc-500"
                          }`}
                        />
                        {s.logged_in ? `已登录 · ${s.cookie_count}条` : "未登录"}
                      </span>
                    </div>
                    <div className="mt-0.5 font-mono text-[11px] text-zinc-500">
                      {s.updated_at ? `Cookie 更新于 ${formatLocalTime(s.updated_at)}` : "点击右侧登录，自动走 7897 代理保存"}
                    </div>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  <label
                    title="手动导入 Netscape cookies.txt"
                    className="cursor-pointer rounded-lg p-1.5 text-zinc-500 transition hover:bg-white/[0.06] hover:text-zinc-200"
                  >
                    <Upload className="h-3.5 w-3.5" />
                    <input
                      type="file"
                      accept=".txt"
                      className="hidden"
                      onChange={(e) => handleSourceUpload(s.platform, s.label, e)}
                    />
                  </label>
                  <button
                    onClick={() => handleSourceCheck(s.platform, s.label)}
                    className="flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-xs text-zinc-200 transition hover:border-cyan-500/35 hover:text-cyan-200"
                  >
                    <ShieldCheck className="h-3.5 w-3.5 text-cyan-400" />
                    同步
                  </button>
                  <button
                    onClick={() => handleSourceLogin(s.platform)}
                    className="flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/12 px-2.5 py-1.5 text-xs text-amber-200 transition hover:bg-amber-500/22"
                  >
                    <LogIn className="h-3.5 w-3.5 text-amber-400" />
                    {s.logged_in ? "重登" : "登录"}
                  </button>
                  {s.logged_in && (
                    <button
                      onClick={() => api.clearSourceAuth(s.platform).then(load)}
                      title="清除已导出 Cookie"
                      className="rounded-lg p-1.5 text-zinc-500 transition hover:bg-rose-500/10 hover:text-rose-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* 分区二：国内发布账号 */}
      <section className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 px-1">
          <div>
            <h2 className="text-sm font-bold text-white">国内发布账号</h2>
            <p className="text-[11px] text-zinc-400">
              独立 Chrome Profile 持久化登录态（D:\MediaAgentStudio\data\profiles），优先支持微信视频号
            </p>
          </div>
          <span className="font-mono text-[10px] text-zinc-500">{accounts.length} 个账号</span>
        </div>

        <div className="studio-panel flex flex-wrap gap-2 rounded-2xl p-3.5">
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value)}
            className="rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-zinc-100 focus:border-amber-500/50 focus:outline-none"
          >
            <option value="weixin_channels">微信视频号</option>
            <option value="douyin">抖音创作者平台</option>
          </select>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleAdd()}
            placeholder="输入账号备注名（如：AI前沿主号）"
            className="min-w-[200px] flex-1 rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white placeholder:text-zinc-500 focus:border-amber-500/50 focus:outline-none"
          />
          <button
            onClick={handleAdd}
            disabled={busy}
            className="btn-primary flex items-center gap-1 rounded-xl px-4 py-2 text-xs"
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.5]" /> 新增账号
          </button>
        </div>

        {accounts.length === 0 ? (
          <div className="studio-panel flex flex-col items-center justify-center rounded-2xl border-dashed py-10 text-center">
            <UserCheck className="mb-2 h-6 w-6 text-zinc-600" />
            <p className="text-xs font-medium text-zinc-300">尚未绑定发布账号</p>
          </div>
        ) : (
          <div className="studio-panel divide-y divide-white/[0.06] overflow-hidden rounded-2xl">
            {accounts.map((a) => {
              const isWeixin = a.platform === "weixin_channels";
              const isActive = a.status === "ACTIVE";
              const isExpired = a.status === "EXPIRED";
              const initial = (a.name || "A").slice(0, 1).toUpperCase();

              return (
                <div
                  key={a.id}
                  className="group flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 transition hover:bg-white/[0.025]"
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="relative shrink-0">
                      <div
                        className={`flex h-9 w-9 items-center justify-center rounded-xl text-sm font-bold ${
                          isWeixin
                            ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30"
                            : "bg-zinc-800 text-zinc-200 ring-1 ring-white/10"
                        }`}
                      >
                        {initial}
                      </div>
                      <span
                        className={`absolute -bottom-0.5 -right-0.5 flex h-4 w-4 items-center justify-center rounded-full ring-2 ring-[#121216] ${
                          isWeixin ? "bg-emerald-500 text-zinc-950" : "bg-zinc-200 text-zinc-950"
                        }`}
                      >
                        {isWeixin ? (
                          <Clapperboard className="h-2 w-2 stroke-[2.5]" />
                        ) : (
                          <Music2 className="h-2 w-2 stroke-[2.5]" />
                        )}
                      </span>
                    </div>

                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-sm font-semibold text-white">{a.name}</span>
                        <span
                          className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px] font-medium ${
                            isActive
                              ? "bg-emerald-500/12 text-emerald-300"
                              : isExpired
                              ? "bg-rose-500/12 text-rose-300"
                              : "bg-white/[0.06] text-zinc-400"
                          }`}
                        >
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${
                              isActive ? "bg-emerald-400" : isExpired ? "bg-rose-400" : "bg-zinc-500"
                            }`}
                          />
                          {isActive ? "已登录" : isExpired ? "已过期" : "待登录"}
                        </span>
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 text-[11px] text-zinc-500">
                        <span>{isWeixin ? "微信视频号" : "抖音"}</span>
                        <span className="text-zinc-700">·</span>
                        <span className="font-mono">体检 {formatLocalTime(a.last_checked_at)}</span>
                      </div>
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    <button
                      onClick={() => handleCopyPath(a)}
                      title={`复制 Profile 路径：\n${a.profile_dir}`}
                      className="rounded-lg p-1.5 text-zinc-500 transition hover:bg-white/[0.06] hover:text-zinc-200"
                    >
                      {copiedId === a.id ? (
                        <Check className="h-3.5 w-3.5 text-emerald-400" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </button>
                    <button
                      onClick={() => handleCheck(a.id)}
                      className="flex items-center gap-1 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-xs text-zinc-200 transition hover:border-cyan-500/35 hover:text-cyan-200"
                    >
                      <ShieldCheck className="h-3.5 w-3.5 text-cyan-400" />
                      检测
                    </button>
                    <button
                      onClick={() => handleLogin(a.id)}
                      className="flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/12 px-2.5 py-1.5 text-xs text-amber-200 transition hover:bg-amber-500/22"
                    >
                      <QrCode className="h-3.5 w-3.5 text-amber-400" />
                      {isActive ? "重扫" : "登录"}
                    </button>
                    <button
                      onClick={() => api.deleteAccount(a.id).then(load)}
                      title="移除账号"
                      className="rounded-lg p-1.5 text-zinc-500 transition hover:bg-rose-500/10 hover:text-rose-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
};
