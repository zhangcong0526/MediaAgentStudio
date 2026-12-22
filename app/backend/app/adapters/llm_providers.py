from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from typing import Any

import httpx

from app.adapters.llm_base import LLMAdapter
from app.core.config import AppSettings

logger = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def extract_json_payload(raw_text: str) -> dict[str, Any]:
    """从 LLM 输出中稳健提取 JSON 对象，兼容 Markdown 代码块与前后解释文本。"""
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        return json.loads(fence.group(1))

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])

    raise ValueError(f"LLM 返回内容中未找到有效 JSON：{text[:200]}")


class GeminiCLIProvider:
    """复用本机已登录的 gemini CLI，零额外 API 费用。"""

    def __init__(self, model: str = "", proxy_url: str = "", timeout_sec: int = 30) -> None:
        self.model = model.strip()
        self.proxy_url = proxy_url.strip()
        self.timeout_sec = timeout_sec

    async def generate_text(self, system_prompt: str, user_prompt: str) -> str:
        exe = shutil.which("gemini")
        if not exe:
            raise RuntimeError("未在 PATH 中找到 gemini CLI，请在设置页切换为 DeepSeek 或检查本机安装")

        full_prompt = f"{system_prompt}\n\n---\n\n{user_prompt}"
        env = os.environ.copy()
        if self.proxy_url:
            env["HTTP_PROXY"] = self.proxy_url
            env["HTTPS_PROXY"] = self.proxy_url

        cmd = [exe, "--skip-trust"]
        # 通过 stdin 传递长 prompt，避免 Windows .CMD 参数长度限制与换行截断
        if self.model:
            cmd.extend(["-m", self.model])
        cmd.extend(["-p", "请严格按标准输入中的要求输出。"])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            creationflags=_NO_WINDOW,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(input=full_prompt.encode("utf-8")),
                timeout=self.timeout_sec,
            )
        except asyncio.TimeoutError:
            proc.kill()
            raise TimeoutError(f"gemini CLI 响应超时（{self.timeout_sec}s）")

        out = stdout.decode("utf-8", errors="replace").strip()
        err = stderr.decode("utf-8", errors="replace").strip()

        # 若显式模型名被 magpie 拦截(403)，自动去掉 -m 回退到 CLI 默认已授权模型重试一次
        if (proc.returncode != 0 or not out) and self.model and "not one of the models ticked" in err:
            retry_cmd = [exe, "--skip-trust", "-p", "请严格按标准输入中的要求输出。"]
            proc2 = await asyncio.create_subprocess_exec(
                *retry_cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                creationflags=_NO_WINDOW,
            )
            stdout, stderr = await asyncio.wait_for(
                proc2.communicate(input=full_prompt.encode("utf-8")),
                timeout=self.timeout_sec,
            )
            out = stdout.decode("utf-8", errors="replace").strip()
            err = stderr.decode("utf-8", errors="replace").strip()
            if proc2.returncode == 0 and out:
                return out

        if proc.returncode != 0 or not out:
            raise RuntimeError(f"gemini CLI 调用失败：{err[-400:] or '空输出'}")
        return out


class OpenAICompatProvider:
    """兼容 DeepSeek / OpenAI / 中转站 / 本地 Ollama OpenAI 接口。"""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com/v1",
        model: str = "deepseek-chat",
        timeout_sec: int = 90,
        proxy_url: str = "",
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_sec = timeout_sec
        self.proxy_url = proxy_url.strip()

    async def generate_text(self, system_prompt: str, user_prompt: str) -> str:
        if not self.api_key:
            raise ValueError("DeepSeek / OpenAI 兼容接口未配置 API Key，请在工作台设置页填写")

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": 0.7,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        # 3 次重试依次切换：直连 -> 显式代理 -> 系统环境，避免单一路线被 Windows/Clash 偶发阻断
        attempts: list[tuple[str, dict[str, Any]]] = [
            ("直连", {"trust_env": False}),
        ]
        if self.proxy_url:
            attempts.append((f"代理 {self.proxy_url}", {"proxy": self.proxy_url, "trust_env": False}))
        attempts.append(("系统环境", {"trust_env": True}))

        last_err: Exception | None = None
        for idx, (route_label, client_kwargs) in enumerate(attempts, start=1):
            if idx > 1:
                await asyncio.sleep(0.5)
            try:
                async with httpx.AsyncClient(timeout=self.timeout_sec, **client_kwargs) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code != 200:
                    raise RuntimeError(f"LLM API 返回 HTTP {resp.status_code}: {resp.text[:240]}")
                body = resp.json()
                return str(body["choices"][0]["message"]["content"]).strip()
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                last_err = exc
                logger.warning("LLM 接口 %s 经[%s]连接失败：%s", self.model, route_label, exc)
                if idx < len(attempts):
                    continue
                raise RuntimeError(
                    f"连接 {self.model} 接口连续 {len(attempts)} 条链路失败，请检查网络或代理设置：{exc}"
                ) from exc
        if last_err is not None:
            raise last_err
        raise RuntimeError(f"调用 {self.model} 接口失败")


class FallbackLLMProvider:
    """主 LLM 超时或调用失败时，自动无缝回退到备选引擎（如 DeepSeek）。"""

    def __init__(self, primary: LLMAdapter, fallback: LLMAdapter, fallback_name: str = "deepseek") -> None:
        self.primary = primary
        self.fallback = fallback
        self.fallback_name = fallback_name

    async def generate_text(self, system_prompt: str, user_prompt: str) -> str:
        try:
            return await self.primary.generate_text(system_prompt, user_prompt)
        except Exception as exc:
            logger.warning("主 LLM 调用失败或超时，自动回退至备选 %s：%s", self.fallback_name, exc)
            return await self.fallback.generate_text(system_prompt, user_prompt)


def build_llm_provider(settings: AppSettings) -> LLMAdapter:
    provider = (settings.llm_provider or "gemini_cli").lower()
    if provider == "gemini_cli":
        primary = GeminiCLIProvider(model=settings.gemini_model, proxy_url=settings.proxy_url)
        deepseek_key = settings.deepseek_api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        if deepseek_key.strip():
            fallback = OpenAICompatProvider(
                api_key=deepseek_key,
                base_url=settings.deepseek_base_url,
                model=settings.deepseek_model,
                proxy_url=settings.proxy_url,
            )
            return FallbackLLMProvider(primary=primary, fallback=fallback, fallback_name=settings.deepseek_model)
        return primary
    if provider in ("deepseek", "openai_compat"):
        api_key = settings.deepseek_api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        return OpenAICompatProvider(
            api_key=api_key,
            base_url=settings.deepseek_base_url,
            model=settings.deepseek_model,
            proxy_url=settings.proxy_url,
        )
    if provider == "gemini_api":
        api_key = settings.gemini_api_key or os.environ.get("GEMINI_API_KEY", "")
        return OpenAICompatProvider(
            api_key=api_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            model=settings.gemini_model.strip() or "gemini-2.5-flash",
            proxy_url=settings.proxy_url,
        )
    raise ValueError(f"不支持的 LLM 提供商：{settings.llm_provider}")
