"""审核 Agent（可选，默认关闭）：第二次模型复核，超时/出错不阻塞，由流水线走兜底。"""

from __future__ import annotations

from typing import Any, Optional

from .llm import LLMClient, LLMError
from .prompts import REVIEW_PROMPT


def run_review(
    llm: Optional[LLMClient],
    *,
    candidate: str,
    context_text: str,
    timeout_seconds: float = 5.0,
    deadline: Optional[float] = None,
) -> dict[str, Any]:
    """返回 {"performed": bool, "passed": bool|None, "issues": [...], "revised_text": str, "note": str}。"""
    if llm is None or not getattr(llm, "available", lambda: False)():
        return {"performed": False, "passed": None, "issues": ["复核未完成：模型不可用"], "revised_text": "", "note": ""}
    user = (
        "【待复核回复】\n%s\n\n【本次上下文与店铺资料】\n%s\n\n请按要求只输出 JSON。"
        % (candidate, context_text)
    )
    try:
        data = llm.chat_json(
            REVIEW_PROMPT, user, timeout=timeout_seconds, temperature=0.0, max_tokens=500, deadline=deadline
        )
    except LLMError as exc:
        return {"performed": False, "passed": None, "issues": ["复核未完成：%s" % exc], "revised_text": "", "note": ""}

    passed = data.get("passed")
    if isinstance(passed, str):
        passed = passed.strip().lower() in ("true", "1", "yes", "是")
    passed = bool(passed)
    issues = data.get("issues") if isinstance(data.get("issues"), list) else []
    return {
        "performed": True,
        "passed": passed,
        "issues": [str(x) for x in issues],
        "revised_text": str(data.get("revised_text") or "").strip(),
        "note": str(data.get("note") or ""),
    }
