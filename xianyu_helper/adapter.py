"""适配 super-butler 发来的 OpenAI 协议请求。

super-butler（app/ai_reply_engine.py:generate_reply）发来的 messages 结构：
  system: 它选的默认/自定义提示词 + 卖家补充规则 + "商品与业务事实" + "议价设置" + "安全边界"
  user / assistant ...: 对话上下文（来自 ai_conversations 表）
  user: 买家最新消息

这里做容错解析：解析得到就用，解析不到就留空，由调用方退回本地配置。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

_TITLE_RE = re.compile(r"商品标题\s*[:：]\s*([^\n]*)")
_PRICE_RE = re.compile(r"商品价格\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)")
_DESC_RE = re.compile(r"商品描述\s*[:：]\s*(.*?)(?:\n\s*\n|\n\s*议价设置|\n\s*安全边界|$)", re.S)
_RULES_RE = re.compile(r"卖家补充规则\s*[:：]\s*(.*?)(?=\n\s*商品与业务事实|\n\s*商品标题\s*[:：]|$)", re.S)
_BARGAIN_COUNT_RE = re.compile(r"当前议价次数\s*[:：]\s*(-?\d+)")
_MAX_ROUNDS_RE = re.compile(r"最大议价轮数\s*[:：]\s*(\d+)")
_MAX_PERCENT_RE = re.compile(r"最大优惠百分比\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)")
_MAX_AMOUNT_RE = re.compile(r"最大优惠金额\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)")


def content_to_text(content: Any) -> str:
    """OpenAI 消息 content 可能是字符串，也可能是分段列表；统一取出文本。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif item.get("type") == "text" and isinstance(item.get("content"), str):
                    parts.append(item["content"])
        return "\n".join(parts)
    return str(content)


def _to_float(raw: str) -> Optional[float]:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _to_int(raw: str) -> Optional[int]:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


@dataclass
class SuperButlerContext:
    item_title: str = ""
    item_price: Optional[float] = None
    item_desc: str = ""
    bargain_count: Optional[int] = None
    max_bargain_rounds: Optional[int] = None
    max_discount_percent: Optional[float] = None
    max_discount_amount: Optional[float] = None
    seller_rules: str = ""
    system_prompt: str = ""
    history: list[dict] = field(default_factory=list)  # [{"role": "user"|"assistant", "content": str}]
    buyer_message: str = ""

    @property
    def first_user_message(self) -> str:
        for msg in self.history:
            if msg.get("role") == "user" and str(msg.get("content") or "").strip():
                return str(msg["content"])
        return self.buyer_message


def _last_search(pattern: re.Pattern, text: str):
    """同一字段出现多次时取最后一次（真实商品/议价区在 system 末尾，卖家补充规则在前）。"""
    last = None
    for m in pattern.finditer(text or ""):
        last = m
    return last


def _section(text: str, start_marker: str, end_markers: list[str]) -> str:
    """截取以 start_marker 最后一次出现开头、到最近 end_marker 为止的段落；没有标记就返回原文。"""
    idx = (text or "").rfind(start_marker)
    if idx < 0:
        return text or ""
    sub = text[idx + len(start_marker):]
    ends = [sub.find(m) for m in end_markers if sub.find(m) >= 0]
    if ends:
        sub = sub[: min(ends)]
    return sub


def parse_request(messages: list[dict]) -> SuperButlerContext:
    """从 OpenAI 风格 messages 中解析出 super-butler 上下文与买家最新消息。"""
    ctx = SuperButlerContext()
    system_parts: list[str] = []
    dialog: list[dict] = []

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "").strip().lower()
        text = content_to_text(msg.get("content"))
        if role == "system":
            if text.strip():
                system_parts.append(text)
        elif role in ("user", "assistant"):
            dialog.append({"role": role, "content": text})

    ctx.system_prompt = "\n\n".join(system_parts)
    sys_text = ctx.system_prompt

    if sys_text:
        # 只从“商品与业务事实 / 议价设置”段落里取值，避免卖家补充规则里的同名字段抢先命中
        facts = _section(sys_text, "商品与业务事实", ["议价设置", "安全边界"])
        deal = _section(sys_text, "议价设置", ["安全边界"])
        m = _last_search(_TITLE_RE, facts)
        if m:
            ctx.item_title = m.group(1).strip()
        m = _last_search(_PRICE_RE, facts)
        if m:
            ctx.item_price = _to_float(m.group(1))
        m = _last_search(_DESC_RE, facts)
        if m:
            ctx.item_desc = m.group(1).strip()
        m = _last_search(_RULES_RE, sys_text)
        if m:
            ctx.seller_rules = m.group(1).strip()
        m = _last_search(_BARGAIN_COUNT_RE, deal)
        if m:
            ctx.bargain_count = _to_int(m.group(1))
        m = _last_search(_MAX_ROUNDS_RE, deal)
        if m:
            ctx.max_bargain_rounds = _to_int(m.group(1))
        m = _last_search(_MAX_PERCENT_RE, deal)
        if m:
            ctx.max_discount_percent = _to_float(m.group(1))
        m = _last_search(_MAX_AMOUNT_RE, deal)
        if m:
            ctx.max_discount_amount = _to_float(m.group(1))

    # 最后一条 user 消息 = 买家最新消息；之前的都是历史上下文
    last_user_idx = -1
    for i, msg in enumerate(dialog):
        if msg["role"] == "user":
            last_user_idx = i
    if last_user_idx >= 0:
        ctx.buyer_message = dialog[last_user_idx]["content"]
        ctx.history = dialog[:last_user_idx]
    else:
        ctx.history = dialog

    return ctx
