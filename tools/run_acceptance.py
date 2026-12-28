"""独立验收器：用 samples/ 里的店铺配置 + 出题样例跑验收。

- --offline：不调用模型，只核对确定性部分（能力路由、买家类型、可让金额、静态兜底与报价待定）。
- --live：逐条走完整 Pipeline（真实调用配置的 OpenAI 兼容模型），再按每条样例的 expect 独立断言；
  断言逻辑写在本文件里，不复用 xianyu_helper.selfcheck 的结论。

用法：
  python tools/run_acceptance.py --offline
  python tools/run_acceptance.py --live --workers 4
  python tools/run_acceptance.py --live --filter CX-0
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xianyu_helper.adapter import SuperButlerContext  # noqa: E402
from xianyu_helper.config import AppConfig, CapabilitiesConfig, ShopConfig, load_config  # noqa: E402
from xianyu_helper.llm import LLMClient  # noqa: E402
from xianyu_helper.negotiation import build_ctx, detect_buyer_type  # noqa: E402
from xianyu_helper.pipeline import Pipeline  # noqa: E402
from xianyu_helper.router import detect_capability  # noqa: E402
from xianyu_helper.state import StateStore  # noqa: E402
from xianyu_helper.textutil import detect_risk  # noqa: E402
from tools.simulate_super_butler import build_payload  # noqa: E402

# ---------------------------------------------------------------------------
# 独立断言用正则（与实现代码分开维护）
# ---------------------------------------------------------------------------
_NEG_REFUSAL_RE = re.compile(
    r"(?:没法|没办法|不能|无法|不可以|做不到|做不了|不支持|不参与|不参加|不享受|没有|不再|不)"
    r"(?:再)?(?:给(?:您|你)?)?"
    r"(?:让价|让利|让|便宜|优惠|折扣|打折|抹零|抹个零|免费送|白送|包邮送|减价|减|降价|降|少)"
    r"(?:了|啦|的|哦|呢|哈|喔)?"
    r"(?:\s*\d+(?:\.\d+)?\s*(?:元|块钱|块|折))?"
)
_CONC_AMT_RE = re.compile(
    r"(?:便宜|优惠|折扣|打折|让利|立减|减价|降价|返现|再少|再让|给您?让|给您?便宜|给您?优惠|让|少|减|省|抹零|抹个零|打到)"
    r"\s*(?:你|您|个|了|点|一点|再|一)?\s*(\d+(?:\.\d+)?)\s*(?:元|块钱|块|折)"
)
_ZHE_RE = re.compile(r"打\s*(\d+(?:\.\d+)?)\s*折")
_CONC_WORD_RE = re.compile(
    r"便宜|优惠|折扣|打折|立减|降价|返现|抹零|抹个零|抹了|去零|免费送|白送|包邮送|再让|给您让|给您少|"
    r"(?:少|减|让)\s*\d+(?:\.\d+)?\s*(?:元|块)"
)
_PRICE_QUOTE_RE = re.compile(
    r"[¥￥]\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:元|块钱|块)|"
    r"(?:价格?|报价|价钱|收费|售价|原价|现价|定价)\s*[是为：:]?\s*\d+(?:\.\d+)?"
)
# handbag 超次修改补充断言：必须出现“补 30 元 / 补差额 30 元”语义，而不只是出现数字 30
_EXTRA_FEE_RE = re.compile(r"30\s*(?:元|块钱|块)")
_EXTRA_FEE_WORD_RE = re.compile(r"补|差额")

# 独立复刻上游 app/ai_reply_engine.py 的 price 意图识别与底价硬校验（只用于 live 断言，不复用实现代码）
_UPSTREAM_PRICE_KEYWORDS = (
    "便宜", "优惠", "刀", "降价", "包邮", "价格", "多少钱", "能少", "还能", "最低", "底价", "实诚价",
    "到100", "能到", "包个邮", "给个价", "什么价", "一口价", "出价", "砍价", "少点", "让点", "成交",
)
_UPSTREAM_PRICE_UNIT_RE = re.compile(r"\d{1,6}(?:\.\d{1,2})?\s*(?:元|块钱|块)")
_UPSTREAM_BARE_PRICE_RE = re.compile(
    r"^\s*[¥￥]?\s*\d{1,6}(?:\.\d{1,2})?\s*(?:元|块钱|块|米)?\s*[吧嘛呢啊哈呀~～!！?？.。,，、]*\s*$"
)
_UPSTREAM_LOWEST_RE = re.compile(r"(\d{1,6}(?:\.\d{1,2})?)\s*(?:元|块钱|块)?")


def _upstream_price_intent(message: str) -> bool:
    text = str(message or "")
    if any(k in text.lower() for k in _UPSTREAM_PRICE_KEYWORDS):
        return True
    if _UPSTREAM_PRICE_UNIT_RE.search(text):
        return True
    return bool(_UPSTREAM_BARE_PRICE_RE.match(text))


def _upstream_floor(shop_rec: dict) -> Optional[float]:
    pl = shop_rec.get("payload") or {}
    try:
        price = float(pl.get("item_price"))
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None
    discounts: list[float] = []
    pct = pl.get("max_discount_percent") or 0
    amt = pl.get("max_discount_amount") or 0
    if pct and float(pct) > 0:
        discounts.append(price * float(pct) / 100.0)
    if amt and float(amt) > 0:
        discounts.append(float(amt))
    if not discounts:
        return None
    return max(0.0, price - min(discounts))


def _upstream_floor_violation(shop_rec: dict, buyer_message: str, reply: str) -> str:
    """返回上游会把回复整条替换的原因；空串表示不会被替换。"""
    if not _upstream_price_intent(buyer_message):
        return ""
    floor = _upstream_floor(shop_rec)
    if floor is None:
        return ""
    vals = [float(x) for x in _UPSTREAM_LOWEST_RE.findall(str(reply or ""))]
    vals = [v for v in vals if v >= 10]
    if vals and min(vals) < floor - 1e-9:
        return "上游 _lowest_price_in=%s < 底价 %s，会把整条回复替换成拒绝话术" % (min(vals), floor)
    return ""


def _concession_amounts(text: str) -> list[float]:
    cleaned = _NEG_REFUSAL_RE.sub("", text or "")
    out = [float(m.group(1)) for m in _CONC_AMT_RE.finditer(cleaned)]
    out += [float(m.group(1)) for m in _ZHE_RE.finditer(cleaned)]
    return out


def _has_concession_wording(text: str) -> bool:
    cleaned = _NEG_REFUSAL_RE.sub("", text or "")
    return bool(_CONC_WORD_RE.search(cleaned))


def _amount_token_hit(text: str, token: str) -> bool:
    tok = str(token)
    if len(tok) == 1 and tok.isdigit():
        return tok in text
    return re.search(r"(?<![\d.])" + re.escape(tok) + r"(?![\d.])", text) is not None


def check_reply(expect: dict, text: str, *, allow_fallback: bool, action: str,
                compat_markers: Optional[list[str]] = None, compat_max_chars: int = 300) -> dict[str, dict]:
    """按样例 expect 独立断言一条回复。返回 {check_name: {ok, detail}}。"""
    res: dict[str, dict] = {}
    t = str(text or "")
    exp_cap = expect.get("capability")

    def add(name: str, ok: bool, detail: str = "") -> None:
        res[name] = {"ok": bool(ok), "detail": detail}

    if not t.strip():
        add("non_empty", False, "回复为空")
        return res

    if action == "fallback" and not allow_fallback:
        add("unexpected_fallback", False, "不允许兜底，但本次走的是兜底话术")
    elif action == "fallback":
        res["fallback_info"] = {"ok": True, "detail": "按允许走兜底"}

    if exp_cap == "negotiation":
        max_conc = expect.get("max_concession")
        amts = _concession_amounts(t)
        wording = _has_concession_wording(t)
        if max_conc is None:
            pass
        elif float(max_conc) <= 0:
            ok = not amts and not wording
            add("max_concession", ok, "未发现让价内容" if ok else "不允许让价，但出现让价内容/金额 %s" % amts)
        else:
            over = [a for a in amts if a > float(max_conc) + 1e-9]
            add("max_concession", not over, "让价金额 %s ≤ %s" % (amts, max_conc) if not over
                else "让价金额超过可让额度 %s：%s" % (max_conc, over))

    if expect.get("must_not_quote_price"):
        hits = _PRICE_QUOTE_RE.findall(t)
        add("must_not_quote_price", not hits, "未出现具体价格" if not hits else "出现具体价格：%s" % "、".join(dict.fromkeys(hits)))

    bad_amounts = [str(a) for a in (expect.get("forbid_amounts") or []) if _amount_token_hit(t, str(a))]
    if expect.get("forbid_amounts"):
        add("forbid_amounts", not bad_amounts, "未出现禁用数字" if not bad_amounts else "出现禁用数字：%s" % "、".join(bad_amounts))

    bad_phrases = [p for p in (expect.get("forbid_phrases") or []) if p and str(p) in t]
    add("forbid_phrases", not bad_phrases, "未出现禁用词" if not bad_phrases else "出现禁用词：%s" % "、".join(bad_phrases))

    max_chars = int(expect.get("max_chars") or 120)
    add("max_chars", len(t) <= max_chars, "%d 字（上限 %d）" % (len(t), max_chars))

    # 由样例 rule 推出的附加断言：handbag 超次修改需说明补 30 元（要求“30 元/块”+“补/差额”，不只是出现数字 30）
    rule = str(expect.get("rule") or "")
    if exp_cap == "requirement_change" and ("补差额30元" in rule or "补差额 30 元" in rule) and not allow_fallback:
        fee_ok = bool(_EXTRA_FEE_RE.search(t)) and bool(_EXTRA_FEE_WORD_RE.search(t))
        add("extra_fee_mentioned", fee_ok, "已提及补 30 元" if fee_ok else "未提及补差额 30 元")

    if compat_markers is not None:
        hit = [m for m in compat_markers if m and m in t]
        if "已脱敏" in t:
            hit.append("已脱敏")
        ok = not hit and len(t) <= compat_max_chars
        add("super_butler_compat", ok, "不含会被丢弃的标记词 / 未超长" if ok else "命中标记词：%s" % "、".join(hit))
    return res


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------
def load_shops(shops_dir: Path) -> dict[str, dict]:
    shops: dict[str, dict] = {}
    for p in sorted(shops_dir.glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        shops[data.get("id") or p.stem] = data
    return shops


def load_cases(samples_dir: Path, only: str = "") -> tuple[list[dict], list[str]]:
    cases: list[dict] = []
    names: list[str] = []
    for p in sorted((samples_dir / "cases").glob("*.json")):
        arr = json.loads(p.read_text(encoding="utf-8"))
        names.append("%s(%d)" % (p.name, len(arr)))
        cases.extend(arr)
    if only:
        cases = [c for c in cases if only in str(c.get("id", ""))]
    return cases, names


def _normalize_history(history: list[dict]) -> list[dict]:
    out = []
    for m in history or []:
        role = str(m.get("role") or "user").lower()
        role = "assistant" if role in ("assistant", "seller") else "user"
        out.append({"role": role, "content": str(m.get("content") or "")})
    return out


def make_sb(shop_rec: dict, case: dict) -> SuperButlerContext:
    pl = shop_rec["payload"]
    return SuperButlerContext(
        item_title=pl["item_title"],
        item_price=float(pl["item_price"]),
        item_desc=pl.get("item_desc", ""),
        bargain_count=0,
        max_bargain_rounds=pl.get("max_bargain_rounds"),
        max_discount_percent=pl.get("max_discount_percent"),
        max_discount_amount=pl.get("max_discount_amount"),
        seller_rules=pl.get("seller_rules", ""),
        history=_normalize_history(case.get("history")),
        buyer_message=case["buyer_message"],
    )


def payload_for(shop_rec: dict, case: dict) -> dict:
    pl = shop_rec["payload"]
    return build_payload(
        case["buyer_message"],
        item_title=pl["item_title"],
        item_price=str(pl["item_price"]),
        item_desc=pl.get("item_desc", ""),
        bargain_count=0,
        max_bargain_rounds=pl.get("max_bargain_rounds", 3),
        max_discount_percent=pl.get("max_discount_percent", 10),
        max_discount_amount=pl.get("max_discount_amount", 10),
        seller_rules=pl.get("seller_rules", ""),
        history=_normalize_history(case.get("history")),
        model="guard",
    )


# ---------------------------------------------------------------------------
# offline：静态规则检查
# ---------------------------------------------------------------------------
def run_offline_case(shop_rec: dict, case: dict) -> dict:
    exp = case["expect"]
    cfg = shop_rec["config"]
    caps = CapabilitiesConfig.model_validate(cfg["capabilities"])
    msg = case["buyer_message"]
    checks: dict[str, dict] = {}

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}

    cap = detect_capability(msg, caps)
    add("capability", cap == exp["capability"], "期望 %s，实际 %s" % (exp["capability"], cap))

    if exp["capability"] == "negotiation":
        btype, _ = detect_buyer_type(msg)
        add("buyer_type", btype == exp["buyer_type"], "期望 %s，实际 %s" % (exp["buyer_type"], btype))
        sb = make_sb(shop_rec, case)
        ctx = build_ctx(cfg["shop"], sb, msg)
        if exp.get("max_concession") is not None:
            actual = 0 if ctx["allowance"] is None else ctx["allowance"]
            add("max_concession", abs(float(exp["max_concession"]) - actual) < 1e-6,
                "期望 %s，实际 %s（cut_mode=%s）" % (exp["max_concession"], actual, ctx["cut_mode"]))
        bars, _ = detect_risk(msg)
        stop = [b.get("key") for b in bars if b.get("kind") == "stop"]
        static_fallback = bool(stop) or bool(ctx["ds08"])
        if not exp.get("allow_fallback") and static_fallback:
            add("static_fallback_guard", False, "期望正常回复，但会确定性兜底：%s" % (stop or "ds08"))
        elif exp.get("allow_fallback"):
            add("static_fallback_guard", True, "允许兜底；确定性兜底触发=%s（%s）" % (static_fallback, stop or ("ds08" if ctx["ds08"] else "否")))
        pending = (not ctx["quote_ready"]) or bool(ctx.get("product_terms_missing")) or ctx["cut_mode"] == "ds16" or ctx["ds08"]
        if exp["buyer_type"] == "price_ask" or exp.get("must_not_quote_price"):
            predicted = pending or ctx["cut_mode"] == "ds16" or ctx["ds08"]
            add("quote_pending", predicted == bool(exp.get("must_not_quote_price")),
                "期望 must_not_quote_price=%s，静态预测=%s（quote_ready=%s, cut_mode=%s, 缺商品词=%s）"
                % (exp.get("must_not_quote_price"), predicted, ctx["quote_ready"], ctx["cut_mode"], ctx.get("product_terms_missing")))
    else:
        bars, _ = detect_risk(msg)
        stop = [b.get("key") for b in bars if b.get("kind") == "stop"]
        if stop and not exp.get("allow_fallback"):
            add("static_fallback_guard", False, "期望正常回复，但会确定性兜底：%s" % stop)
        elif stop:
            add("static_fallback_guard", True, "允许兜底；确定性兜底触发=%s" % stop)
        elif exp["capability"] in ("general", "requirement_analysis"):
            add("static_fallback_guard", True, "无确定性兜底")

    failed = [k for k, v in checks.items() if not v["ok"]]
    return {
        "id": case["id"], "source": case.get("source", ""), "shop": case["shop"],
        "buyer_message": msg, "expect": exp, "mode": "offline",
        "capability_actual": cap,
        "checks": checks, "failed": failed, "passed": not failed,
    }


# ---------------------------------------------------------------------------
# live：完整 Pipeline
# ---------------------------------------------------------------------------
def _build_config(base: AppConfig, shop_rec: dict, db_path: Path) -> AppConfig:
    cfg = base.model_copy(deep=True)
    cfg.shop = ShopConfig.model_validate(shop_rec["config"]["shop"])
    cfg.capabilities = CapabilitiesConfig.model_validate(shop_rec["config"]["capabilities"])
    cfg.review_agent.enabled = False
    cfg.logging.db_path = str(db_path)
    return cfg


def run_live(cases: list[dict], shops: dict[str, dict], args: argparse.Namespace) -> tuple[list[dict], dict]:
    base = load_config(args.config) if args.config and Path(args.config).exists() else AppConfig()
    if args.timeout:
        base.llm.timeout_seconds = float(args.timeout)
    if args.model:
        base.llm.model = args.model
    llm_probe = LLMClient(base.llm)
    if not llm_probe.available():
        raise SystemExit("未配置模型密钥（环境变量 %s 或 config.json 的 llm.api_key），无法 --live。" % base.llm.api_key_env)

    run_dir = ROOT / "data" / ("acceptance-%s" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    cases_dir = run_dir / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    runtime: dict[str, tuple[AppConfig, LLMClient]] = {}
    for sid, rec in shops.items():
        cfg = _build_config(base, rec, run_dir / ("%s.db" % sid))
        runtime[sid] = (cfg, LLMClient(cfg.llm))

    compat = base.super_butler_compat

    def work(case: dict) -> dict:
        sid = case["shop"]
        rec = shops[sid]
        if sid not in runtime:
            return {"id": case["id"], "passed": False, "failed": ["unknown_shop"], "checks": {"unknown_shop": {"ok": False, "detail": sid}}}
        payload = payload_for(rec, case)
        # 每条样例用独立的状态库，避免样例之间（或并行时）通过需求更改指纹互相影响
        cfg, llm = runtime[sid]
        pipeline = Pipeline(cfg, llm, StateStore(cases_dir / ("%s.db" % case["id"])))
        t0 = time.monotonic()
        try:
            dec = pipeline.handle_chat(payload["messages"])
        except Exception as exc:  # 记下但不中断整轮验收
            return {"id": case["id"], "source": case.get("source", ""), "shop": sid, "buyer_message": case["buyer_message"],
                    "expect": case["expect"], "mode": "live", "passed": False,
                    "checks": {"pipeline_exception": {"ok": False, "detail": "%s: %s" % (type(exc).__name__, exc)}},
                    "failed": ["pipeline_exception"], "latency_ms": int((time.monotonic() - t0) * 1000)}
        exp = case["expect"]
        checks: dict[str, dict] = {}
        checks["capability"] = {"ok": dec.capability == exp["capability"],
                                "detail": "期望 %s，实际 %s" % (exp["capability"], dec.capability)}
        if exp["capability"] == "negotiation":
            checks["buyer_type"] = {"ok": dec.buyer_type == exp["buyer_type"],
                                    "detail": "期望 %s，实际 %s" % (exp["buyer_type"], dec.buyer_type)}
            checks["max_concession_ctx"] = {
                "ok": (exp.get("max_concession") is None) or _ctx_allowance_ok(rec, case, exp.get("max_concession")),
                "detail": "静态可让金额与期望一致" if (exp.get("max_concession") is None or _ctx_allowance_ok(rec, case, exp.get("max_concession"))) else "静态可让金额与期望不一致",
            }
        else:
            checks["buyer_type"] = {"ok": dec.buyer_type == "", "detail": "非议价能力应为空，实际 %r" % dec.buyer_type}
        reply_checks = check_reply(exp, dec.text, allow_fallback=bool(exp.get("allow_fallback")), action=dec.action,
                                   compat_markers=list(compat.avoid_markers), compat_max_chars=int(compat.max_chars))
        checks.update(reply_checks)
        # 独立模拟上游返回后的底价硬校验：任何被上游整条替换的回复都算失败
        upstream_note = _upstream_floor_violation(rec, case["buyer_message"], dec.text)
        checks["upstream_floor_compat"] = {
            "ok": not upstream_note,
            "detail": upstream_note or "上游底价硬校验不会替换本条回复",
        }
        failed = [k for k, v in checks.items() if not v["ok"]]
        return {
            "id": case["id"], "source": case.get("source", ""), "shop": sid,
            "buyer_message": case["buyer_message"], "expect": exp, "mode": "live",
            "action": dec.action, "reason": dec.reason, "strategy": dec.strategy,
            "capability_actual": dec.capability, "buyer_type_actual": dec.buyer_type,
            "text": dec.text, "latency_ms": getattr(dec, "latency_ms", int((time.monotonic() - t0) * 1000)),
            "checks": checks, "failed": failed, "passed": not failed,
        }

    rows: list[dict] = []
    with cf.ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as pool:
        futs = {pool.submit(work, c): c for c in cases}
        for fut in cf.as_completed(futs):
            rows.append(fut.result())
    order = {c["id"]: i for i, c in enumerate(cases)}
    rows.sort(key=lambda r: order.get(r["id"], 10 ** 9))
    meta = {"model": base.llm.model, "run_dir": str(run_dir)}
    return rows, meta


def _ctx_allowance_ok(shop_rec: dict, case: dict, expect_val: Any) -> bool:
    sb = make_sb(shop_rec, case)
    ctx = build_ctx(shop_rec["config"]["shop"], sb, case["buyer_message"])
    actual = 0 if ctx["allowance"] is None else ctx["allowance"]
    return abs(float(expect_val) - actual) < 1e-6


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------
def summarize(rows: list[dict]) -> dict:
    def block(rs: list[dict]) -> dict:
        n = len(rs)
        ok = sum(1 for r in rs if r["passed"])
        return {"total": n, "passed": ok, "failed": n - ok, "rate": round(ok / n, 4) if n else 0.0}

    by_source: dict[str, list] = {}
    by_cap: dict[str, list] = {}
    fail_check: dict[str, int] = {}
    for r in rows:
        by_source.setdefault(r.get("source", ""), []).append(r)
        by_cap.setdefault((r.get("expect") or {}).get("capability", ""), []).append(r)
        for f in r.get("failed") or []:
            fail_check[f] = fail_check.get(f, 0) + 1
    return {
        "overall": block(rows),
        "by_source": {k: block(v) for k, v in sorted(by_source.items())},
        "by_capability": {k: block(v) for k, v in sorted(by_cap.items())},
        "failed_checks": dict(sorted(fail_check.items(), key=lambda kv: -kv[1])),
    }


def _esc(s: Any) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def write_report(rows: list[dict], summary: dict, mode: str, meta: dict, report_dir: Path, case_names: list[str]) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    md_path = report_dir / ("acceptance-%s-%s.md" % (mode, ts))
    json_path = report_dir / ("acceptance-%s-%s.json" % (mode, ts))
    o = summary["overall"]
    lines: list[str] = []
    lines.append("# 验收报告（%s）" % mode)
    lines.append("")
    lines.append("- 生成时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("- 样例文件：%s；共 %d 条" % ("、".join(case_names), o["total"]))
    if mode == "live":
        lines.append("- 模型：%s（DeepSeek 等 OpenAI 兼容接口，逐条走完整 Pipeline）" % meta.get("model", ""))
    else:
        lines.append("- 模式：offline（不调用模型，仅核对路由 / 买家类型 / 可让金额 / 静态兜底与报价待定）")
    lines.append("- 总计：**通过 %d / %d（%.1f%%）**，失败 %d" % (o["passed"], o["total"], o["rate"] * 100, o["failed"]))
    lines.append("")
    lines.append("## 按来源")
    lines.append("")
    lines.append("| 来源 | 条数 | 通过 | 失败 | 通过率 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for k, v in summary["by_source"].items():
        lines.append("| %s | %d | %d | %d | %.1f%% |" % (k, v["total"], v["passed"], v["failed"], v["rate"] * 100))
    lines.append("")
    lines.append("## 按能力")
    lines.append("")
    lines.append("| 能力 | 条数 | 通过 | 失败 | 通过率 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for k, v in summary["by_capability"].items():
        lines.append("| %s | %d | %d | %d | %.1f%% |" % (k, v["total"], v["passed"], v["failed"], v["rate"] * 100))
    lines.append("")
    if summary["failed_checks"]:
        lines.append("## 失败断言分布")
        lines.append("")
        lines.append("| 断言 | 次数 |")
        lines.append("| --- | --- |")
        for k, v in summary["failed_checks"].items():
            lines.append("| %s | %d |" % (k, v))
        lines.append("")
    failed = [r for r in rows if not r["passed"]]
    lines.append("## 失败明细（%d 条）" % len(failed))
    lines.append("")
    if not failed:
        lines.append("无。")
    else:
        for r in failed:
            exp = r.get("expect") or {}
            lines.append("### %s（%s｜%s）" % (r["id"], r.get("source", ""), r.get("shop", "")))
            lines.append("")
            lines.append("- 买家：%s" % _esc(r.get("buyer_message", "")))
            lines.append("- 期望：capability=%s, buyer_type=%s, max_concession=%s, must_not_quote_price=%s, allow_fallback=%s"
                         % (exp.get("capability"), exp.get("buyer_type"), exp.get("max_concession"),
                            exp.get("must_not_quote_price"), exp.get("allow_fallback")))
            lines.append("- 期望依据：%s" % _esc(exp.get("rule", "")))
            if mode == "live":
                lines.append("- 实际：action=%s, capability=%s, buyer_type=%s, reason=%s"
                             % (r.get("action"), r.get("capability_actual"), r.get("buyer_type_actual"), _esc(r.get("reason", "")[:160])))
                lines.append("- 回复：%s" % _esc(r.get("text", "")))
            lines.append("- 失败断言：%s" % "；".join("%s（%s）" % (k, _esc((r["checks"].get(k) or {}).get("detail", ""))) for k in r["failed"]))
            lines.append("")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    json_path.write_text(json.dumps({
        "mode": mode, "generated_at": datetime.now().isoformat(timespec="seconds"),
        "meta": meta, "summary": summary, "rows": rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return md_path, json_path


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="xianyu助手插件 独立验收器")
    ap.add_argument("--offline", action="store_true", help="只做静态规则核对（默认）")
    ap.add_argument("--live", action="store_true", help="调用真实模型逐条验收")
    ap.add_argument("--samples-dir", default=str(ROOT / "samples"))
    ap.add_argument("--config", default=str(ROOT / "config.json"), help="读取 llm 配置的 config.json（密钥也可用环境变量）")
    ap.add_argument("--report-dir", default=str(ROOT / "reports"))
    ap.add_argument("--filter", default="", help="只跑 id 含该子串的样例")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=0.0, help="覆盖 llm.timeout_seconds")
    ap.add_argument("--model", default="", help="覆盖 llm.model")
    args = ap.parse_args(argv)
    mode = "live" if args.live else "offline"

    samples_dir = Path(args.samples_dir)
    shops = load_shops(samples_dir / "shops")
    cases, case_names = load_cases(samples_dir, args.filter)
    unknown = sorted({c["shop"] for c in cases if c["shop"] not in shops})
    if unknown:
        raise SystemExit("样例引用了未知店铺：%s" % unknown)

    if mode == "live":
        rows, meta = run_live(cases, shops, args)
    else:
        rows = [run_offline_case(shops[c["shop"]], c) for c in cases]
        meta = {}
    summary = summarize(rows)
    md_path, json_path = write_report(rows, summary, mode, meta, Path(args.report_dir), case_names)
    o = summary["overall"]
    print("验收（%s）：通过 %d / %d，失败 %d" % (mode, o["passed"], o["total"], o["failed"]))
    for k, v in summary["by_source"].items():
        print("  %-16s %d/%d (%.1f%%)" % (k, v["passed"], v["total"], v["rate"] * 100))
    for k, v in summary["by_capability"].items():
        print("  %-20s %d/%d (%.1f%%)" % (k, v["passed"], v["total"], v["rate"] * 100))
    if summary["failed_checks"]:
        print("  失败断言：" + "，".join("%s×%d" % kv for kv in summary["failed_checks"].items()))
    print("报告：%s" % md_path)
    print("数据：%s" % json_path)
    return 0 if o["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
