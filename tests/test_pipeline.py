from __future__ import annotations

from tools.simulate_super_butler import build_payload
from xianyu_helper.llm import LLMError

GOOD_REPLY = "这个价格已经是最实在的啦，包含 2 次修改，您可以先看看细节～"
GOOD_BASIS = "含 2 次修改"


def _neg_dict(**kw):
    d = {"type": "direct_bargain", "strategy": "价值锚定 + 柔软拒绝", "text": GOOD_REPLY,
         "basis": GOOD_BASIS, "missing": []}
    d.update(kw)
    return d


def test_negotiation_reply_ok(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm(_neg_dict())
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "reply"
    assert dec.capability == "negotiation"
    assert dec.buyer_type == "direct_bargain"
    assert dec.text == GOOD_REPLY
    assert dec.model == "deepseek-chat"
    assert llm.calls and "服务端预检结果" in llm.calls[0]["user"]
    assert "议价底线：100 元" in llm.calls[0]["system"]
    recs = pipe.state.recent_decisions()
    assert len(recs) == 1 and recs[0]["action"] == "reply"
    # 默认不存原文
    assert recs[0]["masked_message"] == "" and recs[0]["reply_text"] == ""


def test_negotiation_self_check_fail_falls_back(cfg, make_fake_llm, make_pipeline):
    bad = _neg_dict(text="最多可以给你少 10 元，这是我能给到的最大空间了。", basis="")
    pipe = make_pipeline(make_fake_llm(bad))
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert dec.text == cfg.fallback.negotiation
    assert dec.reason.startswith("self_check_failed")


def test_negotiation_llm_error_falls_back(cfg, make_fake_llm, make_pipeline):
    pipe = make_pipeline(make_fake_llm(error=LLMError("模型调用失败: timeout")))
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert dec.reason.startswith("llm_error")


def test_negotiation_llm_unavailable_falls_back(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm(available=False)
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert dec.reason == "llm_unavailable"
    assert llm.calls == []


def test_ds08_all_materials_missing_stops(cfg, make_fake_llm, make_pipeline):
    cfg.shop.price_list = []
    cfg.shop.discount_tiers = []
    cfg.shop.bargain_floor = None
    cfg.shop.value_assets.craft = ""
    cfg.shop.value_assets.time = ""
    cfg.shop.value_assets.process = ""
    cfg.shop.value_assets.material = ""
    cfg.shop.value_assets.revisions = ""
    cfg.shop.value_assets.cases = ""
    cfg.shop.value_assets.after_sale = ""
    llm = make_fake_llm(_neg_dict())
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert dec.reason == "ds08_all_materials_missing"
    assert llm.calls == []


def test_risk_stop_message(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm(_neg_dict())
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗，傻逼")["messages"])
    assert dec.action == "fallback"
    assert dec.reason.startswith("risk_stop")
    assert llm.calls == []


def test_review_agent_rejects_and_falls_back(cfg, make_fake_llm, make_pipeline):
    cfg.review_agent.enabled = True
    llm = make_fake_llm([
        _neg_dict(),
        {"conclusion": "有问题", "passed": False, "issues": ["语气太硬"], "revised_text": "", "note": ""},
    ])
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert "review_failed" in dec.reason
    assert len(llm.calls) == 2 and "审核 Agent" in llm.calls[1]["system"]


def test_review_agent_revised_text_used(cfg, make_fake_llm, make_pipeline):
    cfg.review_agent.enabled = True
    revised = "这个价格已经是最实在的啦，包含 2 次修改，您可以先看看细节～"
    llm = make_fake_llm([
        _neg_dict(),
        {"conclusion": "有问题", "passed": False, "issues": ["措辞"], "revised_text": revised, "note": ""},
    ])
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "reply"
    assert dec.reason == "review_revised"
    assert dec.text == revised


def test_review_agent_passes(cfg, make_fake_llm, make_pipeline):
    cfg.review_agent.enabled = True
    llm = make_fake_llm([
        _neg_dict(),
        {"conclusion": "可用", "passed": True, "issues": [], "revised_text": "", "note": "ok"},
    ])
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "reply"
    assert dec.review and dec.review["performed"] and dec.review["passed"] is True


def test_review_agent_error_does_not_block(cfg, make_fake_llm, make_pipeline):
    cfg.review_agent.enabled = True

    def responder(system, user):
        if "审核 Agent" in system:
            raise LLMError("复核超时")
        return _neg_dict()

    pipe = make_pipeline(make_fake_llm(responder))
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "reply"
    assert dec.review and dec.review["performed"] is False


def test_buyer_message_is_masked_before_model(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm(_neg_dict())
    pipe = make_pipeline(llm)
    pipe.handle_chat(build_payload("我手机号 13800138000，能便宜点吗")["messages"])
    sent = llm.calls[0]["user"]
    assert "[已脱敏:手机号]" in sent
    assert "13800138000" not in sent


def test_store_text_when_enabled(cfg, make_fake_llm, make_pipeline):
    cfg.logging.store_text = True
    pipe = make_pipeline(make_fake_llm(_neg_dict()))
    dec = pipe.handle_chat(build_payload("我手机号 13800138000，能便宜点吗")["messages"])
    rec = pipe.state.recent_decisions()[0]
    assert "[已脱敏:手机号]" in rec["masked_message"]
    assert "13800138000" not in rec["masked_message"]
    assert rec["reply_text"] == dec.text


def test_requirement_analysis_reply(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm({
        "summary": "蓝色系头像定制",
        "missing": ["尺寸", "用途"],
        "text": "好的～您想要的是蓝色系头像对吗？方便说一下尺寸和用途吗？",
    })
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("我想定制一个头像，要蓝色系的")["messages"])
    assert dec.capability == "requirement_analysis"
    assert dec.action == "reply"
    assert dec.strategy == "蓝色系头像定制"
    assert dec.missing == ["尺寸", "用途"]


def test_requirement_analysis_check_fail_falls_back(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm({"summary": "x", "missing": [], "text": "这个头像 150 元，保证满意"})
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("我想定制一个头像，要蓝色系的")["messages"])
    assert dec.action == "fallback"
    assert dec.capability == "requirement_analysis"
    assert dec.text == cfg.fallback.requirement_analysis


def test_general_reply(cfg, make_fake_llm, make_pipeline):
    llm = make_fake_llm({"text": "在的～请问有什么可以帮您？"})
    pipe = make_pipeline(llm)
    dec = pipe.handle_chat(build_payload("在吗")["messages"])
    assert dec.capability == "general"
    assert dec.action == "reply"
    assert dec.text == "在的～请问有什么可以帮您？"


def test_requirement_change_enabled_flow(cfg, make_fake_llm, make_pipeline):
    cfg.capabilities.requirement_change = True
    cfg.shop.revision_rules.enabled = True
    cfg.shop.revision_rules.included_revisions = 1
    cfg.shop.revision_rules.extra_revision_fee = 20
    pipe = make_pipeline(make_fake_llm(available=False))
    payload = build_payload(
        "可以把颜色改成蓝色吗",
        history=[{"role": "user", "content": "我想定制一个头像"},
                 {"role": "assistant", "content": "好的～"}],
    )
    dec1 = pipe.handle_chat(payload["messages"])
    assert dec1.capability == "requirement_change"
    assert dec1.action == "reply" and dec1.strategy == "revision_included"
    dec2 = pipe.handle_chat(payload["messages"])
    assert dec2.strategy == "revision_extra_fee" and "20" in dec2.text
    dec3 = pipe.handle_chat(payload["messages"])
    assert dec3.strategy == "revision_extra_fee"


def test_requirement_change_without_fee(cfg, make_fake_llm, make_pipeline):
    cfg.capabilities.requirement_change = True
    cfg.shop.revision_rules.enabled = True
    cfg.shop.revision_rules.included_revisions = 0
    cfg.shop.revision_rules.extra_revision_fee = None
    pipe = make_pipeline(make_fake_llm(available=False))
    dec = pipe.handle_chat(build_payload("可以把颜色改成蓝色吗")["messages"])
    assert dec.capability == "requirement_change"
    assert dec.action == "reply" and dec.strategy == "revision_exhausted"
    assert "确认一下修改范围" in dec.text


def test_all_capabilities_disabled(cfg, make_fake_llm, make_pipeline):
    cfg.capabilities.negotiation = False
    cfg.capabilities.requirement_analysis = False
    cfg.capabilities.requirement_change = False
    cfg.capabilities.general = False
    pipe = make_pipeline(make_fake_llm(available=False))
    dec = pipe.handle_chat(build_payload("能便宜点吗")["messages"])
    assert dec.action == "fallback"
    assert dec.reason == "all_capabilities_disabled"
    assert dec.text == cfg.fallback.general
