"""模型客户端：用 openai 官方 SDK 调 DeepSeek（OpenAI 兼容），要求返回 JSON 对象。"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Optional

from .config import LLMConfig


class LLMError(RuntimeError):
    """模型不可用 / 调用失败 / 输出不是合法 JSON。"""


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I | re.S)


def parse_json_object(content: Any) -> dict:
    if not isinstance(content, str) or not content.strip():
        raise LLMError("模型返回空内容")
    text = _FENCE_RE.sub("", content.strip()).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j <= i:
            raise LLMError("模型输出不是 JSON 对象")
        try:
            data = json.loads(text[i:j + 1])
        except json.JSONDecodeError as exc:
            raise LLMError("模型输出不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise LLMError("模型输出不是 JSON 对象")
    return data


class LLMClient:
    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg
        self.api_key = cfg.resolve_api_key()

    def available(self) -> bool:
        return bool(self.api_key)

    def chat_json(
        self,
        system: str,
        user: str,
        *,
        timeout: Optional[float] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        deadline: Optional[float] = None,
    ) -> dict:
        if not self.api_key:
            raise LLMError("未配置模型密钥（环境变量 %s 或 llm.api_key）" % self.cfg.api_key_env)

        from openai import OpenAI

        base_timeout = timeout if timeout is not None else self.cfg.timeout_seconds
        client = OpenAI(
            api_key=self.api_key,
            base_url=self.cfg.base_url,
            timeout=base_timeout,
            max_retries=0,  # 重试由本方法按总时限自行控制，避免 SDK 内部重试叠加超时
        )
        kwargs: dict[str, Any] = dict(
            model=self.cfg.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=self.cfg.temperature if temperature is None else temperature,
            max_tokens=max_tokens if max_tokens is not None else self.cfg.max_tokens,
        )
        start = time.monotonic()
        budget = float(getattr(self.cfg, "request_budget_seconds", 0) or 0)
        # deadline 由流水线传入（time.monotonic 绝对时刻），把整个请求（含重试 / 审核）压在同一时限内；
        # 单独调用时退回按 request_budget_seconds 计算。
        if deadline is None and budget > 0:
            deadline = start + budget
        budget_label = budget if budget > 0 else (max(0.0, deadline - start) if deadline is not None else 0.0)

        def _next_timeout() -> float:
            if deadline is None:
                return base_timeout
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                raise LLMError("超出单次请求总时限（%.0f 秒）" % budget_label)
            return max(1.0, min(base_timeout, remaining - 0.2))

        def _create():
            req_timeout = _next_timeout()
            try:
                return client.chat.completions.create(
                    **kwargs, timeout=req_timeout, response_format={"type": "json_object"}
                )
            except Exception as exc:  # 兼容不支持 response_format 的中转
                if "response_format" in str(exc).lower():
                    req_timeout2 = _next_timeout()
                    try:
                        return client.chat.completions.create(**kwargs, timeout=req_timeout2)
                    except Exception as exc2:
                        raise LLMError("模型调用失败: %s: %s" % (type(exc2).__name__, exc2)) from exc2
                raise LLMError("模型调用失败: %s: %s" % (type(exc).__name__, exc)) from exc

        # 模型偶尔输出不是合法 JSON：在总时限内重试一次再放弃
        for attempt in range(2):
            resp = _create()
            choices = getattr(resp, "choices", None) or []
            if not choices:
                raise LLMError("模型返回为空（choices 为空）")
            message = getattr(choices[0], "message", None)
            content = getattr(message, "content", None) if message else None
            try:
                return parse_json_object(content)
            except LLMError:
                if attempt == 1:
                    raise
        raise LLMError("模型输出不是合法 JSON")
