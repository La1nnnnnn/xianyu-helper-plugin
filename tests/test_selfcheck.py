from __future__ import annotations

from pathlib import Path

import pytest

from tools.simulate_super_butler import build_payload
from xianyu_helper.adapter import parse_request
from xianyu_helper.config import CompatConfig, load_config
from xianyu_helper.negotiation import build_ctx, detect_buyer_type
from xianyu_helper.selfcheck import compat_issues, generic_checks, self_check_reply

ROOT = Path(__file__).resolve().parent.parent


def shop_dict() -> dict:
    return load_config(ROOT / "config.example.json").shop.model_dump()


def make_ctx(message: str = "能便宜点吗", shop: dict | None = None, item_price: str = "120") -> dict:
    shop = shop or shop_dict()
    sb_ctx = parse_request(build_payload(message, item_price=item_price)["messages"])
    ctx = build_ctx(shop, sb_ctx, message)
    ctx["type"], _ = detect_buyer_type(message)
    return ctx


def by_key(res: dict, key: str) -> dict:
    return next(c for c in res["checks"] if c["key"] == key)


def test_off_mode_value_reply_passes():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "这个价格已经是最实在的啦，包含 2 次修改，您可以先看看细节～", "含 2 次修改")
    assert res["passed"] is True


def test_off_mode_concession_fails():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "最多可以给你少 10 元，这是我能给到的最大空间了。", "")
    assert res["passed"] is False
    assert by_key(res, "concession_switch")["ok"] is False


def test_on_mode_within_allowance_passes_and_verifies_floor():
    # 让价金额用 6（<10）：上游 _lowest_price_in 只看 >=10 的数字，所以“少 6 元”不会被上游底价校验替换；
    # >=10 且低于上游底价的数字由 sb_floor_numbers 单独拦截（见下面 test_sb_floor_number_below_floor_fails）。
    shop = shop_dict()
    shop["concession"] = {"option": "on", "amount": 6}
    ctx = make_ctx("能便宜点吗", shop=shop)
    res = self_check_reply(ctx, "最多可以给你少 6 元，这是我能给到的最大空间了。", "实际可让金额 6 元")
    assert res["passed"] is True
    assert res["bottom_line_verified"] is True
    assert res["concession_amount"] == 6


def test_on_mode_over_allowance_fails():
    shop = shop_dict()
    shop["concession"] = {"option": "on", "amount": 10}
    ctx = make_ctx("能便宜点吗", shop=shop)
    res = self_check_reply(ctx, "最多可以给你少 20 元，这是我能给到的最大空间了。", "实际可让金额 10 元")
    assert res["passed"] is False
    assert by_key(res, "concession_cap")["ok"] is False


def test_on_mode_respects_super_butler_cap():
    shop = shop_dict()
    shop["concession"] = {"option": "on", "amount": 50}  # 自己算 20，但 super-butler 上限 10 -> 实际 10
    ctx = make_ctx("能便宜点吗", shop=shop)
    assert ctx["allowance"] == 10.0
    res = self_check_reply(ctx, "最多可以给你少 20 元，这是我能给到的最大空间了。", "实际可让金额 10 元")
    assert res["passed"] is False
    assert by_key(res, "concession_cap")["ok"] is False


def test_buyer_amount_echo_fails():
    ctx = make_ctx("便宜 30 吧")
    res = self_check_reply(ctx, "最多可以给你少 30 元，这是我能给到的最大空间了。", "")
    assert res["passed"] is False
    assert by_key(res, "buyer_amount_echo")["ok"] is False


def test_risk_words_fail():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "我保证您满意，包含 2 次修改。", "含 2 次修改")
    assert res["passed"] is False
    assert by_key(res, "risk_words")["ok"] is False


def test_forbidden_words_fail():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "可以加我微信聊，包含 2 次修改。", "含 2 次修改")
    assert res["passed"] is False
    assert by_key(res, "forbidden_words")["ok"] is False


def test_max_chars_fail():
    ctx = make_ctx("能便宜点吗")
    long_text = "您可以先看看细节，" * 18 + "包含 2 次修改"
    assert len(long_text) > 120
    res = self_check_reply(ctx, long_text, "含 2 次修改")
    assert res["passed"] is False
    assert by_key(res, "max_chars")["ok"] is False


def test_number_whitelist_fail():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "单张耗时 9 小时，包含 2 次修改。", "含 2 次修改")
    assert res["passed"] is False
    assert by_key(res, "number_whitelist")["ok"] is False


def test_basis_not_in_corpus_fails():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "这个价格已经是最实在的啦，包含 2 次修改，您可以先看看细节～", "工艺：纯金打造")
    assert res["passed"] is False
    assert by_key(res, "basis_cite")["ok"] is False


def test_price_ask_must_include_quote_price():
    ctx = make_ctx("这个多少钱呀")
    assert ctx["type"] == "price_ask"
    assert ctx["quote"] == 120
    bad = self_check_reply(ctx, "头像定制，包邮发出", "含 2 次修改")
    assert bad["passed"] is False
    assert by_key(bad, "price_answer")["ok"] is False
    good = self_check_reply(ctx, "头像定制 120 元，含 2 次修改。", "含 2 次修改")
    assert by_key(good, "price_answer")["ok"] is True
    assert good["passed"] is True


def test_price_ask_pending_without_price_list():
    shop = shop_dict()
    shop["price_list"] = []
    ctx = make_ctx("做一张头像大概多少钱", shop=shop)
    assert ctx["type"] == "price_ask"
    assert ctx["quote_ready"] is False
    res = self_check_reply(ctx, "头像定制 120 元，包含 2 次修改。", "")
    assert res["passed"] is False
    assert by_key(res, "quote_pending")["ok"] is False


def test_ds16_generic_reply_without_digits_passes():
    shop = shop_dict()
    shop["bargain_floor"] = None
    shop["price_list"][0]["floor"] = None
    ctx = make_ctx("能便宜点吗", shop=shop)
    assert ctx["cut_mode"] == "ds16"
    res = self_check_reply(ctx, "定制的价格和工艺、耗时、修改次数都有关系，我确认细节后给您报准价。", "")
    assert res["passed"] is True


def test_empty_text_fails():
    ctx = make_ctx("能便宜点吗")
    res = self_check_reply(ctx, "   ", "")
    assert res["passed"] is False


def test_generic_checks():
    checks = generic_checks(
        "参考编号 999，保证满意，加我微信",
        allowed_numbers={"120"},
        forbidden_words=["微信"],
        max_chars=10,
    )
    failed = {c["key"] for c in checks if not c["ok"]}
    assert {"number_whitelist", "risk_words", "forbidden_words", "max_chars"} <= failed


def test_generic_checks_pass():
    checks = generic_checks("好的～您想要的是蓝色系头像对吗？", allowed_numbers=set(), forbidden_words=["微信"], max_chars=120)
    assert all(c["ok"] for c in checks)


def test_compat_issues():
    compat = CompatConfig()
    assert compat_issues("好的，稍等～", compat) == []
    assert compat_issues("", compat)
    assert any("上限" in x for x in compat_issues("啊" * 301, compat))
    assert any("标记词" in x for x in compat_issues("按议价设置来", compat))
    assert any("脱敏" in x for x in compat_issues("联系 [已脱敏:手机号]", compat))


def test_basis_with_group_label_passes():
    ctx = make_ctx("能便宜点吗")
    for basis in [
        "价值说明素材：工艺：手工绘制，防水不掉色",
        "〔价值说明素材：工艺：手工绘制，防水不掉色〕",
        "手工绘制，防水不掉色",
    ]:
        res = self_check_reply(ctx, "这个价格已经是最实在的啦，包含 2 次修改，您可以先看看细节～", basis)
        assert res["passed"] is True, (basis, [c for c in res["checks"] if not c["ok"]])


def test_buyer_echo_exempt_when_equals_allowance():
    shop = shop_dict()
    shop["concession"] = {"option": "on", "amount": 6}
    ctx = make_ctx("能便宜 6 吗", shop=shop)
    assert "6" in ctx["buyer_numbers"]
    res = self_check_reply(ctx, "最多可以给你少 6 元，这是我能给到的最大空间了。", "实际可让金额 6 元")
    assert res["passed"] is True
    assert res["bottom_line_verified"] is True
