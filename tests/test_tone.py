"""人味改造回归：提示词表达层、默认温度、客服腔/不让价用词自检与兜底路径。"""

from __future__ import annotations

from pathlib import Path

from tools.simulate_super_butler import build_payload
from xianyu_helper.adapter import parse_request
from xianyu_helper.config import AppConfig, load_config
from xianyu_helper.negotiation import build_ctx, detect_buyer_type, precheck_text, render_prompt
from xianyu_helper.prompts import DEFAULT_BARGAIN_PROMPT, GENERAL_PROMPT, REQUIREMENT_ANALYSIS_PROMPT
from xianyu_helper.selfcheck import generic_checks, self_check_reply

ROOT = Path(__file__).resolve().parent.parent
GOOD_TEXT = "这个价没法再动，含 2 次修改，先看细节～"


def _cfg():
    return load_config(ROOT / "config.example.json")


def _neg_ctx(shop: dict | None = None, message: str = "能便宜点吗") -> dict:
    cfg = _cfg()
    shop = shop or cfg.shop.model_dump()
    sb = parse_request(build_payload(message)["messages"])
    ctx = build_ctx(shop, sb, message)
    ctx["type"] = detect_buyer_type(message)[0]
    return ctx


def _by_key(res: dict, key: str) -> dict:
    return next(c for c in res["checks"] if c["key"] == key)


def test_bargain_prompt_has_human_tone_rules_without_losing_constraints():
    cfg = _cfg()
    text = render_prompt(DEFAULT_BARGAIN_PROMPT, cfg.shop.model_dump())
    assert "像闲鱼个人卖家" in text
    assert "15–55 字" in text
    assert "不用客服腔" in text
    assert "可以用“你”，也可以按语气用“您”，不强制" in text
    assert "不要“你/您”混用" in text
    assert "先接住买家情绪，再讲价值" not in text
    assert "高情商回复" not in text
    # 硬规则仍在
    assert "议价底线只用于校验" in text
    assert "不引用买家报出的金额数字" in text
    assert "不要改写成“一百二”" in text
    assert "{{" not in text


def test_analysis_and_general_prompts_have_human_tone_rules():
    assert "像卖家本人随口回" in REQUIREMENT_ANALYSIS_PROMPT
    assert "像卖家本人随口回" in GENERAL_PROMPT
    assert "15–55 字" in REQUIREMENT_ANALYSIS_PROMPT
    assert "10–45 字" in GENERAL_PROMPT
    assert "称呼自然" in REQUIREMENT_ANALYSIS_PROMPT and "不混用" in REQUIREMENT_ANALYSIS_PROMPT
    assert "称呼自然" in GENERAL_PROMPT and "不混用" in GENERAL_PROMPT


def test_precheck_encourages_short_reply_and_keeps_hints():
    cfg = _cfg()
    text = precheck_text(_neg_ctx())
    assert "不超过 120 字" in text
    assert "1–3 句、15–55 字" in text
    # 上游底价硬校验提醒仍然附带
    assert "super-butler 底价硬校验" in text

    price_ctx = _neg_ctx(message="这个多少钱呀")
    price_text = precheck_text(price_ctx)
    assert "必须明确写出当前订单报价 120 元" in price_text

    shop = cfg.shop.model_dump()
    shop["bargain_floor"] = None
    shop["price_list"][0]["floor"] = None
    ds16_text = precheck_text(_neg_ctx(shop))
    assert "特别要求" in ds16_text and "不得出现任何阿拉伯数字" in ds16_text


def test_default_temperature_is_bumped_for_variety():
    assert AppConfig().llm.temperature == 0.9
    assert _cfg().llm.temperature == 0.9


def test_customer_service_tone_phrases_fail_both_checks():
    bad = "您好，非常感谢关注，理解您的心情，这个价含 2 次修改～"
    res = self_check_reply(_neg_ctx(), bad, "含 2 次修改")
    chk = _by_key(res, "tone_cs_phrases")
    assert chk["ok"] is False and "理解您的心情" in chk["warn"]
    assert res["passed"] is False

    checks = generic_checks(bad, allowed_numbers=set(), forbidden_words=[], max_chars=120)
    tone = next(c for c in checks if c["key"] == "tone_cs_phrases")
    assert tone["ok"] is False
    assert not all(c["ok"] for c in checks)

    qin = generic_checks("亲～这款是手工绘制的哦", allowed_numbers=set(), forbidden_words=[], max_chars=120)
    assert next(c for c in qin if c["key"] == "tone_cs_phrases")["ok"] is False


def test_rude_tone_phrases_fail_both_checks():
    bad = "之前已经让到顶了，价上实在没法再动，最多让 6 元。这个价包邮发，能走验货宝，你自己再掂量下～"
    shop = _cfg().shop.model_dump()
    shop["bargain_floor"] = 114
    shop["price_list"][0]["floor"] = 114
    shop["concession"] = {"option": "on", "amount": 6}
    sb = parse_request(build_payload("太贵了，我再考虑考虑")["messages"])
    ctx = build_ctx(shop, sb, "太贵了，我再考虑考虑")
    ctx["type"] = detect_buyer_type("太贵了，我再考虑考虑")[0]
    assert ctx["cut_mode"] == "allow" and ctx["allowance"] == 6
    res = self_check_reply(ctx, bad, "让价幅度 6 元")
    chk = _by_key(res, "tone_cs_phrases")
    assert chk["ok"] is False and "掂量" in chk["warn"]
    assert res["passed"] is False

    checks = generic_checks(bad, allowed_numbers={"6"}, forbidden_words=[], max_chars=120)
    tone = next(c for c in checks if c["key"] == "tone_cs_phrases")
    assert tone["ok"] is False and "掂量" in tone["warn"]

    good = "这个价确实没法再动了，最多让 6 元，包邮发出，也可以走验货宝，你可以再对比看看～"
    res2 = self_check_reply(ctx, good, "让价幅度 6 元")
    assert _by_key(res2, "tone_cs_phrases")["ok"] is True
    assert res2["passed"] is True


def test_off_mode_rejects_concession_words_even_in_refusal():
    res = self_check_reply(_neg_ctx(), "这个价真不便宜，给不了折扣～", "")
    chk = _by_key(res, "no_concession_words")
    assert chk["ok"] is False and "便宜" in chk["warn"] and "折扣" in chk["warn"]
    assert res["passed"] is False


def test_pipeline_retries_on_cs_tone_then_replies(cfg, make_fake_llm, make_pipeline):
    bad = {"type": "direct_bargain", "strategy": "s",
           "text": "您好，非常感谢关注，理解您的心情，含 2 次修改～",
           "basis": "含 2 次修改", "missing": []}
    good = {"type": "direct_bargain", "strategy": "s", "text": GOOD_TEXT,
            "basis": "含 2 次修改", "missing": []}
    llm = make_fake_llm([bad, good])
    dec = make_pipeline(llm).handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "reply" and dec.text == GOOD_TEXT
    assert len(llm.calls) == 2
    assert "未通过自检" in llm.calls[1]["user"] and "客服腔" in llm.calls[1]["user"]


def test_pipeline_repeated_cs_tone_falls_back(cfg, make_fake_llm, make_pipeline):
    bad = {"type": "direct_bargain", "strategy": "s",
           "text": "您好，非常感谢关注，理解您的心情，含 2 次修改～",
           "basis": "含 2 次修改", "missing": []}
    llm = make_fake_llm(bad)
    dec = make_pipeline(llm).handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert dec.reason.startswith("self_check_failed") and "客服腔" in dec.reason


def test_pipeline_renders_analysis_and_general_prompts_without_placeholders(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm({"summary": "蓝底头像", "missing": ["风格"], "text": "收到，蓝底头像想要什么风格？"})
    dec = make_pipeline(llm).handle_chat(build_payload("想定制一个蓝底头像")["messages"])
    assert dec.capability == "requirement_analysis" and dec.action == "reply"
    assert "{{" not in llm.calls[0]["system"] and "像卖家本人随口回" in llm.calls[0]["system"]

    llm2 = make_fake_llm({"text": "手工画的，先出草稿再上色～"})
    dec2 = make_pipeline(llm2).handle_chat(build_payload("这个是怎么画的")["messages"])
    assert dec2.capability == "general" and dec2.action == "reply"
    assert "{{" not in llm2.calls[0]["system"] and "像卖家本人随口回" in llm2.calls[0]["system"]
