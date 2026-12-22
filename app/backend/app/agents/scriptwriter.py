from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.adapters.llm_base import LLMAdapter
from app.adapters.llm_providers import extract_json_payload
from app.adapters.transcriber import TranscriptResult

SYSTEM_PROMPT = """你是一名顶级中文短视频二创编导，专门将海外热点视频重构为适合微信视频号与抖音的高完播口播短视频。
请严格遵守以下创作法则：
1. 黄金前 3 秒钩子（hook_line）：禁止“大家好”“今天我们来聊聊”等废话，第一句必须直接抛反常识冲突、结果冲击或强悬念。
2. 深度信息重构（防搬运）：不要逐句直译原视频！提炼核心事实与亮点，用中文短视频叙事节奏重写，每句控制在 12~26 个汉字，短句高频推进，口语化，杜绝“综上所述”“赋能”“值得注意的是”等 AI 味表达。
3. 总口播时长控制在 45~75 秒（约 180~300 字），分成 6~12 句短句放入 narration_segments。
4. 输出 3 套不同角度的爆款标题（titles），4~6 个精准话题标签（tags，不带#号），以及 1 句适合竖屏封面的 6~10 字大字文案（cover_text）。

必须严格只输出一个合法 JSON 对象，字段如下：
{
  "hook_line": "string",
  "narration_segments": ["句1", "句2"],
  "titles": ["标题1", "标题2", "标题3"],
  "tags": ["标签1", "标签2"],
  "cover_text": "6-10字封面大字"
}"""


@dataclass
class ScriptResult:
    hook_line: str
    narration_segments: list[str]
    titles: list[str]
    tags: list[str]
    cover_text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ScriptwriterAgent:
    """二创编导 Agent：将海外转写稿重构为高完播中文短视频脚本。"""

    def __init__(self, llm: LLMAdapter) -> None:
        self.llm = llm

    async def generate(
        self,
        transcript: TranscriptResult,
        meta: dict[str, Any],
        feedback: str = "",
    ) -> ScriptResult:
        feedback_block = (
            f"\n\n【上一版评审打回意见，请针对性优化】：\n{feedback}\n"
            if feedback.strip()
            else ""
        )
        user_prompt = (
            f"原视频标题：{meta.get('title', '')}\n"
            f"原作者：{meta.get('author', '')}\n"
            f"原视频语言：{transcript.language}\n"
            f"原视频转写文本：\n{transcript.full_text[:6000]}"
            f"{feedback_block}\n\n"
            "请按 JSON 格式输出二创口播脚本、3 套标题、话题标签与封面大字。"
        )
        raw = await self.llm.generate_text(SYSTEM_PROMPT, user_prompt)
        data = extract_json_payload(raw)

        segments = [str(s).strip() for s in data.get("narration_segments", []) if str(s).strip()]
        titles = [str(t).strip() for t in data.get("titles", []) if str(t).strip()]
        tags = [str(t).strip().lstrip("#") for t in data.get("tags", []) if str(t).strip()]
        hook = str(data.get("hook_line") or (segments[0] if segments else "")).strip()
        cover_text = str(data.get("cover_text") or (titles[0][:10] if titles else "热点速看")).strip()

        if not segments or not titles:
            raise ValueError("二创脚本缺少必要字段（narration_segments 或 titles 为空）")

        return ScriptResult(
            hook_line=hook,
            narration_segments=segments,
            titles=titles[:3],
            tags=tags[:6],
            cover_text=cover_text[:18],
        )
