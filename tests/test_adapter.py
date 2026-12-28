from __future__ import annotations

from tools.simulate_super_butler import build_payload
from xianyu_helper.adapter import content_to_text, parse_request


def test_parse_super_butler_payload():
    payload = build_payload(
        "能便宜点吗",
        bargain_count=1,
        history=[{"role": "user", "content": "在吗"}, {"role": "assistant", "content": "在的～"}],
    )
    ctx = parse_request(payload["messages"])
    assert ctx.item_title == "头像定制 基础款"
    assert ctx.item_price == 120.0
    assert ctx.item_desc == "手绘头像定制，先出草稿确认再上色成稿。"
    assert ctx.bargain_count == 1
    assert ctx.max_bargain_rounds == 3
    assert ctx.max_discount_percent == 10.0
    assert ctx.max_discount_amount == 10.0
    assert ctx.buyer_message == "能便宜点吗"
    assert [m["content"] for m in ctx.history] == ["在吗", "在的～"]
    assert ctx.first_user_message == "在吗"


def test_parse_seller_rules():
    payload = build_payload("改一下颜色", seller_rules="只讲工艺，不说价格")
    ctx = parse_request(payload["messages"])
    assert ctx.seller_rules == "只讲工艺，不说价格"
    assert "卖家补充规则" in ctx.system_prompt


def test_parse_missing_system_and_no_history():
    ctx = parse_request([{"role": "user", "content": "你好"}])
    assert ctx.item_title == ""
    assert ctx.item_price is None
    assert ctx.buyer_message == "你好"
    assert ctx.first_user_message == "你好"
    assert ctx.history == []


def test_parse_takes_last_user_message_as_buyer():
    ctx = parse_request([
        {"role": "system", "content": "商品标题: X\n商品价格: 99元\n商品描述: y"},
        {"role": "user", "content": "第一句"},
        {"role": "assistant", "content": "回一句"},
        {"role": "user", "content": "最新一句"},
    ])
    assert ctx.buyer_message == "最新一句"
    assert len(ctx.history) == 2
    assert ctx.first_user_message == "第一句"


def test_content_to_text_parts():
    assert content_to_text([{"type": "text", "text": "hi"}, "there"]) == "hi\nthere"
    assert content_to_text(None) == ""
    assert content_to_text("abc") == "abc"
