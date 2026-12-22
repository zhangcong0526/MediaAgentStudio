import React, { useEffect, useState } from "react";
import { CheckCircle2, HardDrive, Save, Trash2, Upload, Wifi } from "lucide-react";
import { api, AppSettingsData } from "../api/client";

export const SettingsPage: React.FC = () => {
  const [cfg, setCfg] = useState<AppSettingsData | null>(null);
  const [msg, setMsg] = useState<{ text: string; ok?: boolean } | null>(null);

  useEffect(() => {
    api.getSettings().then(setCfg).catch(() => {});
  }, []);

  if (!cfg) {
    return <div className="py-10 text-center text-sm text-zinc-500">正在读取导演台配置...</div>;
  }

  const save = async () => {
    const updated = await api.updateSettings({
      proxy_url: cfg.proxy_url,
      ytdlp_cookies_browser: cfg.ytdlp_cookies_browser,
      ytdlp_cookies_file: cfg.ytdlp_cookies_file,
      llm_provider: cfg.llm_provider,
      gemini_model: cfg.gemini_model,
      gemini_api_key: cfg.gemini_api_key,
      deepseek_api_key: cfg.deepseek_api_key,
      deepseek_base_url: cfg.deepseek_base_url,
      deepseek_model: cfg.deepseek_model,
      tts_provider: cfg.tts_provider,
      tts_voice: cfg.tts_voice,
      doubao_tts_api_key: cfg.doubao_tts_api_key,
      doubao_tts_resource_id: cfg.doubao_tts_resource_id,
      doubao_tts_voice: cfg.doubao_tts_voice,
      whisper_model: cfg.whisper_model,
      auto_approve_publish: cfg.auto_approve_publish,
      default_publish_mode: cfg.default_publish_mode,
      enable_critic_loop: cfg.enable_critic_loop,
      critic_min_score: cfg.critic_min_score,
      critic_max_rounds: cfg.critic_max_rounds,
      pause_after_script: cfg.pause_after_script,
      pause_before_render: cfg.pause_before_render,
      render_max_duration_sec: cfg.render_max_duration_sec,
      render_clip_mode: cfg.render_clip_mode,
      feishu_webhook_url: cfg.feishu_webhook_url,
    });
    setCfg(updated);
    setMsg({ text: "配置已保存至 D:\\MediaAgentStudio\\data\\db\\media_agent.db", ok: true });
  };

  const testProxy = async () => {
    setMsg({ text: "正在通过 Clash Verge 测试连通 YouTube..." });
    const res = await api.testProxy();
    setMsg({ text: res.message, ok: res.ok });
  };

  const cleanRaw = async () => {
    const res = await api.cleanupRaw();
    setMsg({ text: `已清理 ${res.removed_items} 个海外原片缓存文件`, ok: true });
    api.getSettings().then(setCfg);
  };

  const handleUploadCookies = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const res = await api.uploadCookies(file);
      setCfg({ ...cfg, ytdlp_cookies_file: res.path });
      setMsg({ text: `已导入 YouTube Cookies 文件（${res.size} 字节）并自动启用，请回「二创产线」点断点重跑！`, ok: true });
    } catch (err: any) {
      setMsg({ text: `上传失败：${err.message}`, ok: false });
    } finally {
      e.target.value = "";
    }
  };

  const totalMb = Math.max(
    0.1,
    cfg.storage_mb.raw + cfg.storage_mb.work + cfg.storage_mb.output + cfg.storage_mb.cache
  );
  const segs = [
    { key: "raw", label: "原片 raw", val: cfg.storage_mb.raw, color: "bg-amber-500" },
    { key: "work", label: "中间产物 work", val: cfg.storage_mb.work, color: "bg-cyan-500" },
    { key: "output", label: "成片 output", val: cfg.storage_mb.output, color: "bg-emerald-500" },
    { key: "cache", label: "模型/依赖 cache", val: cfg.storage_mb.cache, color: "bg-violet-500" },
  ];

  return (
    <div className="max-w-4xl space-y-6">
      <section className="studio-panel rounded-2xl p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="mb-1 inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-widest text-amber-400 ring-1 ring-amber-500/25">
              ENGINE CONFIG
            </div>
            <h1 className="text-lg font-bold text-white">代理、AI 引擎与配音设置</h1>
          </div>
          <button onClick={save} className="btn-primary flex items-center gap-1.5 rounded-xl px-5 py-2 text-xs">
            <Save className="h-3.5 w-3.5" /> 保存全部配置
          </button>
        </div>

        {msg && (
          <div
            className={`rounded-xl border px-3.5 py-2.5 text-xs ${
              msg.ok === false
                ? "border-rose-500/30 bg-rose-500/10 text-rose-300"
                : "border-emerald-500/25 bg-emerald-500/10 text-emerald-300"
            }`}
          >
            {msg.text}
          </div>
        )}

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">Clash Verge 本地代理地址</label>
            <div className="flex gap-2">
              <input
                value={cfg.proxy_url}
                onChange={(e) => setCfg({ ...cfg, proxy_url: e.target.value })}
                className="flex-1 rounded-xl border border-white/10 bg-black/60 px-3 py-2 font-mono text-xs text-white focus:border-amber-500/50 focus:outline-none"
              />
              <button
                onClick={testProxy}
                className="flex items-center gap-1 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20"
              >
                <Wifi className="h-3.5 w-3.5" /> 测通
              </button>
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">主力二创 LLM 引擎</label>
            <select
              value={cfg.llm_provider}
              onChange={(e) => setCfg({ ...cfg, llm_provider: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white focus:border-amber-500/50 focus:outline-none"
            >
              <option value="gemini_cli">Gemini CLI（优先免额外付费 · 复用本机登录）</option>
              <option value="deepseek">DeepSeek API（付费主力 · 高性价比）</option>
              <option value="gemini_api">Gemini Official API</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">Gemini 模型名</label>
            <input
              value={cfg.gemini_model}
              onChange={(e) => setCfg({ ...cfg, gemini_model: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 font-mono text-xs text-white focus:border-amber-500/50 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">DeepSeek API Key（本地加密落库，可留空读环境变量）</label>
            <input
              type="password"
              value={cfg.deepseek_api_key}
              onChange={(e) => setCfg({ ...cfg, deepseek_api_key: e.target.value })}
              placeholder="sk-..."
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 font-mono text-xs text-white focus:border-amber-500/50 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">主力 TTS 配音引擎（失败自动回退备用引擎）</label>
            <select
              value={cfg.tts_provider || "edge_tts"}
              onChange={(e) => setCfg({ ...cfg, tts_provider: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white focus:border-amber-500/50 focus:outline-none"
            >
              <option value="edge_tts">Edge-TTS 免费主力（豆包语音 2.0 自动备用）</option>
              <option value="doubao">豆包语音 2.0 主力（Edge-TTS 自动备用）</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">豆包语音 2.0 API Key（备用/主力 · 本地落库）</label>
            <input
              type="password"
              value={cfg.doubao_tts_api_key || ""}
              onChange={(e) => setCfg({ ...cfg, doubao_tts_api_key: e.target.value })}
              placeholder="留空则仅使用 Edge-TTS + Windows 离线 SAPI"
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 font-mono text-xs text-white focus:border-amber-500/50 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">豆包语音 2.0 音色（Resource: {cfg.doubao_tts_resource_id || "seed-tts-2.0"}）</label>
            <select
              value={cfg.doubao_tts_voice || "zh_female_vv_uranus_bigtts"}
              onChange={(e) => setCfg({ ...cfg, doubao_tts_voice: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white focus:border-amber-500/50 focus:outline-none"
            >
              <option value="zh_female_vv_uranus_bigtts">Vivi（女声 · 通用自然 2.0）</option>
              <option value="zh_male_m191_uranus_bigtts">云舟（男声 · 沉稳解说 2.0）</option>
              <option value="zh_male_taocheng_uranus_bigtts">小天（男声 · 阳光短视频 2.0）</option>
              <option value="zh_female_xiaohe_uranus_bigtts">小何（女声 · 亲和口播 2.0）</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">Edge-TTS 中文配音音色</label>
            <select
              value={cfg.tts_voice}
              onChange={(e) => setCfg({ ...cfg, tts_voice: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white focus:border-amber-500/50 focus:outline-none"
            >
              <option value="zh-CN-YunxiNeural">云希（男声 · 科技/解说爆款）</option>
              <option value="zh-CN-YunjianNeural">云健（男声 · 沉稳纪录片）</option>
              <option value="zh-CN-XiaoxiaoNeural">晓晓（女声 · 亲和叙事）</option>
              <option value="zh-CN-XiaoyiNeural">晓伊（女声 · 活泼短视频）</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">Whisper 语音模型（RTX 4050 6GB 推荐 small）</label>
            <select
              value={cfg.whisper_model}
              onChange={(e) => setCfg({ ...cfg, whisper_model: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white focus:border-amber-500/50 focus:outline-none"
            >
              <option value="tiny">tiny（极速预览）</option>
              <option value="small">small（速度与精度平衡 · 推荐）</option>
              <option value="medium">medium（高精度）</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">YouTube 浏览器 Cookies（可选，解决 not a bot 拦截）</label>
            <select
              value={cfg.ytdlp_cookies_browser}
              onChange={(e) => setCfg({ ...cfg, ytdlp_cookies_browser: e.target.value })}
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 text-xs text-white focus:border-amber-500/50 focus:outline-none"
            >
              <option value="">不使用浏览器 Cookies（默认）</option>
              <option value="chrome">Chrome</option>
              <option value="edge">Edge</option>
              <option value="firefox">Firefox</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">或上传 YouTube cookies.txt（推荐，最稳）</label>
            <div className="flex items-center gap-2">
              <label className="flex cursor-pointer items-center gap-1.5 rounded-xl border border-amber-500/30 bg-amber-500/12 px-3 py-2 text-xs text-amber-200 hover:bg-amber-500/20">
                <Upload className="h-3.5 w-3.5" />
                上传 cookies.txt
                <input type="file" accept=".txt" className="hidden" onChange={handleUploadCookies} />
              </label>
              <span className="truncate font-mono text-[10px] text-zinc-500">
                {cfg.ytdlp_cookies_file ? "已配置" : "未上传"}
              </span>
            </div>
          </div>

          <div className="md:col-span-2 rounded-xl border border-white/[0.08] bg-black/35 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-amber-300">LangGraph 多 Agent 审稿循环与人工闸门</span>
              <span className="font-mono text-[10px] text-zinc-500">STATE GRAPH</span>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-300">
                <input
                  type="checkbox"
                  checked={cfg.enable_critic_loop}
                  onChange={(e) => setCfg({ ...cfg, enable_critic_loop: e.target.checked })}
                  className="accent-amber-500"
                />
                开启 Critic 自动审稿打回重写循环
              </label>
              <div className="flex items-center gap-2 text-xs text-zinc-400">
                <span>及格线</span>
                <input
                  type="number"
                  min={50}
                  max={95}
                  value={cfg.critic_min_score}
                  onChange={(e) => setCfg({ ...cfg, critic_min_score: Number(e.target.value) })}
                  className="w-16 rounded-lg border border-white/10 bg-black/60 px-2 py-1 font-mono text-xs text-white"
                />
                <span>最多重写</span>
                <input
                  type="number"
                  min={1}
                  max={4}
                  value={cfg.critic_max_rounds}
                  onChange={(e) => setCfg({ ...cfg, critic_max_rounds: Number(e.target.value) })}
                  className="w-12 rounded-lg border border-white/10 bg-black/60 px-2 py-1 font-mono text-xs text-white"
                />
                <span>轮</span>
              </div>
              <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-300">
                <input
                  type="checkbox"
                  checked={cfg.pause_after_script}
                  onChange={(e) => setCfg({ ...cfg, pause_after_script: e.target.checked })}
                  className="accent-amber-500"
                />
                STEP 03 编导后暂停，等待人工确认脚本
              </label>
              <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-300">
                <input
                  type="checkbox"
                  checked={cfg.pause_before_render}
                  onChange={(e) => setCfg({ ...cfg, pause_before_render: e.target.checked })}
                  className="accent-amber-500"
                />
                STEP 05 精剪前暂停，等待人工确认策略
              </label>
              <div className="sm:col-span-2 flex flex-wrap items-center gap-2 pt-1 text-xs text-zinc-400">
                <span>9:16 精剪默认时长上限</span>
                <select
                  value={cfg.render_max_duration_sec ?? 60}
                  onChange={(e) => setCfg({ ...cfg, render_max_duration_sec: Number(e.target.value) })}
                  className="rounded-lg border border-white/10 bg-black/60 px-2.5 py-1 text-xs text-white focus:border-amber-500/50 focus:outline-none"
                >
                  <option value={30}>30 秒（极速短片）</option>
                  <option value={60}>60 秒（1 分钟 · 默认推荐）</option>
                  <option value={90}>90 秒（1.5 分钟）</option>
                  <option value={180}>180 秒（3 分钟）</option>
                  <option value={0}>完整原片（不截断）</option>
                </select>
                <span>剪辑风格</span>
                <select
                  value={cfg.render_clip_mode || "single_highlight"}
                  onChange={(e) => setCfg({ ...cfg, render_clip_mode: e.target.value })}
                  className="rounded-lg border border-white/10 bg-black/60 px-2.5 py-1 text-xs text-white focus:border-amber-500/50 focus:outline-none"
                >
                  <option value="single_highlight">智能单段高光（默认 · 完整叙事段）</option>
                  <option value="multi_highlight">多段精华拼剪（起因+冲突+结局）</option>
                  <option value="opening_complete">开头章节（仅适合新闻/分点教程）</option>
                  <option value="full">完整原片（不裁切）</option>
                </select>
                <span className="text-[11px] text-zinc-500">单条任务可在「二创产线 → STEP 05」临时覆盖</span>
              </div>
            </div>
          </div>

          <div className="md:col-span-2">
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">飞书群机器人 Webhook（可选 · 成片就绪与扫码过期提醒）</label>
            <input
              value={cfg.feishu_webhook_url}
              onChange={(e) => setCfg({ ...cfg, feishu_webhook_url: e.target.value })}
              placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."
              className="w-full rounded-xl border border-white/10 bg-black/60 px-3 py-2 font-mono text-xs text-white focus:border-amber-500/50 focus:outline-none"
            />
          </div>
        </div>
      </section>

      {/* D 盘全托管存储看板 */}
      <section className="studio-panel rounded-2xl p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
            <HardDrive className="h-4 w-4 text-amber-400" />
            D 盘全托管存储与缓存重定向（{cfg.root_dir}）
          </h2>
          <button
            onClick={cleanRaw}
            className="flex items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-500/20"
          >
            <Trash2 className="h-3.5 w-3.5" /> 一键清理原片缓存
          </button>
        </div>

        {/* 多段堆叠容量条 */}
        <div className="mb-4 flex h-2.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
          {segs.map((s) => (
            <div
              key={s.key}
              className={`${s.color} transition-all`}
              style={{ width: `${Math.max(s.val > 0 ? 3 : 0, (s.val / totalMb) * 100)}%` }}
            />
          ))}
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {segs.map((s) => (
            <div key={s.key} className="rounded-xl border border-white/[0.06] bg-black/45 p-3">
              <div className="flex items-center gap-1.5 text-[11px] text-zinc-400">
                <span className={`h-2 w-2 rounded-full ${s.color}`} />
                {s.label}
              </div>
              <div className="mt-1.5 font-mono text-base font-bold text-white">{s.val} MB</div>
            </div>
          ))}
        </div>

        <div className="mt-4 space-y-1.5 rounded-xl border border-white/[0.06] bg-black/50 p-3.5 font-mono text-[11px]">
          {Object.entries(cfg.env_redirects).map(([k, v]) => (
            <div key={k} className="flex items-center gap-2 text-zinc-400">
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
              <span className="text-amber-400">{k}</span>
              <span className="truncate text-zinc-300">= {v}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
};
