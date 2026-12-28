from __future__ import annotations

from pathlib import Path

import pytest

from tools.simulate_super_butler import build_payload
from xianyu_helper.adapter import parse_request
from xianyu_helper.config import load_config
from xianyu_helper.negotiation import build_ctx, detect_buyer_type, precheck_text, render_prompt
from xianyu_helper.prompts import DEFAULT_BARGAIN_PROMPT

ROOT = Path(__file__).resolve().parent.parent


def shop_dict() -> dict:
    return load_config(ROOT / "config.example.json").shop.model_dump()


def sb(msg: str = "能便宜点吗", **kw):
    return parse_request(build_payload(msg, **kw)["messages"])


def test_ctx_default_off():
    ctx = build_ctx(shop_dict(), sb(), "能便宜点吗")
    assert ctx["quote"] == 120 and ctx["floor"] == 100
    assert ctx["cut_mode"] == "off" and ctx["allowance"] is None
    assert ctx["quote_ready"] is True and ctx["ds08"] is False


def test_allowance_capped_by_super_butler_setting():
    shop = shop_dict()
    shop["concession"] = {"option": "on", "amount": 50}
    ctx = build_ctx(shop, sb(), "能便宜点吗")
    # 自己算 min(50, 120-100)=20；super-butler 侧最大优惠金额 10 元 -> 实际只能 10
    assert ctx["cut_mode"] == "allow"
    assert ctx["allowance"] == 10.0
    assert ctx["sb_floor"] == 110.0


def test_allowance_quote_minus_floor():
    shop = shop_dict()
    shop["price_list"][0]["price"] = 100
    shop["price_list"][0]["floor"] = 95
    shop["concession"] = {"option": "on", "amount": 10}
    ctx = build_ctx(shop, sb(item_price="100"), "能便宜 10 吗")
    assert ctx["cut_mode"] == "allow"
    assert ctx["allowance"] == 5.0


def test_off_with_amount_is_normal_off():
    shop = shop_dict()
    shop["concession"] = {"option": "off", "amount": 10}
    ctx = build_ctx(shop, sb(), "能便宜点吗")
    assert ctx["cut_mode"] == "off"
    assert ctx["ds16_reasons"] == []


def test_on_without_amount():
    shop = shop_dict()
    shop["concession"] = {"option": "on", "amount": None}
    ctx = build_ctx(shop, sb(), "能便宜点吗")
    assert ctx["cut_mode"] == "on_no_amount"


def test_missing_floor_is_ds16():
    shop = shop_dict()
    shop["bargain_floor"] = None
    shop["price_list"][0]["floor"] = None
    ctx = build_ctx(shop, sb(), "能便宜点吗")
    assert ctx["cut_mode"] == "ds16"
    assert "未设议价底线" in ctx["ds16_reasons"]


def test_unknown_option_is_ds16():
    shop = shop_dict()
    shop["concession"] = {"option": "unknown", "amount": None}
    ctx = build_ctx(shop, sb(), "能便宜点吗")
    assert ctx["cut_mode"] == "ds16"
    assert "让价选项状态不明" in ctx["ds16_reasons"]


def test_ds08_all_missing():
    shop = shop_dict()
    shop["price_list"] = []
    shop["discount_tiers"] = []
    shop["bargain_floor"] = None
    shop["value_assets"] = {k: "" for k in shop["value_assets"]}
    ctx = build_ctx(shop, sb(), "能便宜点吗")
    assert ctx["ds08"] is True
    assert ctx["cut_mode"] == "ds16"


def test_sb_rounds_in_precheck_text():
    ctx = build_ctx(shop_dict(), sb(bargain_count=1, max_bargain_rounds=3), "能便宜点吗")
    text = precheck_text(ctx)
    assert "本次不让价" in text
    assert "不超过 120 字" in text


def test_render_prompt_fills_vars():
    shop = shop_dict()
    text = render_prompt(DEFAULT_BARGAIN_PROMPT, shop)
    assert "{{" not in text
    assert "头像定制｜基础款｜120 元｜含 2 次修改" in text
    assert "手工绘制，防水不掉色" in text
    assert "议价底线：100 元" in text


@pytest.mark.parametrize("msg,expected,sub", [
    ("能便宜点吗", "direct_bargain", []),
    ("便宜 30 吧，不然就算了", "direct_bargain", []),
    ("有点贵，能便宜点吗", "direct_bargain", ["hesitate"]),
    ("120", "direct_bargain", []),
    ("别家才 60，你这怎么 120", "compare", []),
    ("太贵了，我再想想", "hesitate", []),
    ("做一张头像大概多少钱", "price_ask", []),
    ("？", "unclear", []),
])
def test_detect_buyer_type(msg, expected, sub):
    rtype, tags = detect_buyer_type(msg)
    assert rtype == expected
    assert tags == sub
