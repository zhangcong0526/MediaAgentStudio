from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.adapters.llm_base import LLMAdapter
from app.adapters.llm_providers import extract_json_payload
from app.agents.scriptwriter import ScriptResult

CRITIC_SYSTEM_PROMPT = """你是一名严苛的抖音/微信视频号爆款内容评审官。
请从以下 4 个维度对二创脚本进行 0~100 综合打分：
1. 黄金前 3 秒钩子是否有冲突/悬念/情绪冲击力（30分）
2. 是否口语化、短句节奏紧凑、无“综上所述/值得注意的是/赋能”等 AI 味（30分）
3. 信息密度与情绪价值是否适合竖屏短视频完播（20分）
4. 3 套备选标题与封面大字是否抓人眼球（20分）

必须严格只输出一个合法 JSON 对象：
{
  "score": 85,
  "feedback": "简短具体的修改建议（1~2句，直击扣分点）"
}"""


@dataclass
class CriticResult:
    score: int
    passed: bool
    feedback: str


class CriticAgent:
    """爆款评审 Agent：给二创脚本量化打分并给出可执行的打回重写意见。"""

    def __init__(self, llm: LLMAdapter, min_score: int = 80) -> None:
        self.llm = llm
        self.min_score = min_score

    async def review(self, script: ScriptResult, meta: dict[str, Any]) -> CriticResult:
        user_prompt = (
            f"原视频标题：{meta.get('title', '')}\n"
            f"主标题候选：{script.titles}\n"
            f"封面大字：{script.cover_text}\n"
            f"黄金开头：{script.hook_line}\n"
            f"口播正文：\n" + "\n".join(script.narration_segments)
        )
        try:
            raw = await self.llm.generate_text(CRITIC_SYSTEM_PROMPT, user_prompt)
            data = extract_json_payload(raw)
            score = max(0, min(100, int(data.get("score", 80))))
            feedback = str(data.get("feedback") or "").strip()[:300]
            return CriticResult(
                score=score,
                passed=score >= self.min_score,
                feedback=feedback or ("质量达标" if score >= self.min_score else "建议加强前 3 秒钩子与口语节奏"),
            )
        except Exception as exc:
            # 评审异常时不卡死主流水线，温和放行并记录提示
            return CriticResult(score=self.min_score, passed=True, feedback=f"评审跳过（{exc}）")
