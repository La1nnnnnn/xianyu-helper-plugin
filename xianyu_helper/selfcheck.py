"""轻量自检（确定性代码，不采信模型自评）。

在副驾版里自检“只提示不拦截”；在自动插件里没有卖家看提示，
所以语义是：自检不过 -> 不发这条，改走安全兜底话术。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from .config import CompatConfig
from .textutil import (
    NUM_RE,
    PRICE_UNIT_RE,
    RISK_WORDS_RE,
    basis_candidates,
    extract_concession_amounts,
    extract_money_tokens,
    has_concession_commit,
    norm_text,
    numkey,
    sb_floor_danger_numbers,
    strip_negated_concession,
)

# 价格数字（不带单位的裸价也拦：价格 120 / ¥120 / 120 元 / 与店铺报价相同的数字）
_PRICE_LIKE_RE = re.compile(
    r"[¥￥]\s*\d+(?:\.\d+)?|"
    r"(?:价格?|报价?|收费|价钱|价位|售价|原价|现价|定价|只要|要价|收您?)\s*[是为：:]?\s*\d+(?:\.\d+)?"
)

# 客服腔 / 模板化短语（与 prompts.py 的“不用客服腔”保持一致）
_CS_TONE_PHRASES = (
    "理解您的心情",
    "理解您想省一点的心情",
    "理解您想省一点",
    "整体算下来比较省心",
    "整体比较省心",
    "到手不用再额外付运费",
    "您要是觉得合适，随时下单",
    "我这边会尽快安排发出",
    "为您服务",
    "您好，非常感谢关注",
)
_CS_QIN_RE = re.compile(r"(?:^|[，。！？!?\s~～])亲(?:亲)?(?:[，,～!！\s~]|$)")
# 居高临下 / 赶客 / 翻旧账的说法（用户反馈“你自己再掂量下～”很不舒服）
_TONE_RUDE_PHRASES = (
    "掂量",
    "自己看着办",
    "爱买不买",
    "随你便",
    "想好了再说",
    "让到顶了",
    "到顶了",
    "前面已经",
    "之前已经",
    "前面都说了",
    "如前面所说",
    "诚心要",
)
# 不让价模式回复里不应出现的字眼（与验收器 max_concession 口径一致）
_NO_CONCESSION_WORD_RE = re.compile(r"便宜|优惠|折扣|打折|抹零|让价|立减")


def tone_issues(text: str) -> list[str]:
    """返回命中的客服腔 / 不当语气模板短语（确定性检查）。"""
    t = str(text or "")
    hits = [p for p in _CS_TONE_PHRASES + _TONE_RUDE_PHRASES if p in t]
    if _CS_QIN_RE.search(t):
        hits.append("亲")
    return list(dict.fromkeys(hits))


def _no_concession_word_hits(text: str) -> list[str]:
    return list(dict.fromkeys(_NO_CONCESSION_WORD_RE.findall(str(text or ""))))


def empty_check() -> list[dict]:
    return []


def self_check_reply(ctx: dict, text: str, basis: str = "") -> dict:
    """议价回复的轻量自检（规则口径同 AI接单助手 议价方案 v1.3 §7）。"""
    text = str(text or "")
    basis = str(basis or "")
    checks: list[dict] = []

    def add(key: str, label: str, ok: bool, warn: str = "", note: str = "") -> None:
        checks.append({"key": key, "label": label, "ok": bool(ok), "warn": warn, "note": note})

    cut_mode = ctx["cut_mode"]
    floor = ctx["floor"]
    quote = ctx["quote"]
    allowance = ctx["allowance"]
    cap = ctx["amount_cap"]
    allowed = set(ctx.get("allowed_numbers") or [])
    buyer_nums = set(ctx.get("buyer_numbers") or [])
    prefs = ctx.get("prefs") or {}
    max_chars = int(prefs.get("max_chars") or 120)
    forbidden = list(prefs.get("forbidden_words") or [])
    rtype = ctx.get("type") or ""

    if not text.strip():
        add("non_empty", "非空", False, warn="回复为空")
        return {"text": text, "basis": basis, "checks": checks, "passed": False,
                "bottom_line_verified": False, "concession_amount": None}

    # 让价内容识别：否定式拒绝先剔除；优惠档里写的让价金额不再豁免（让价开关关时同样不得出现）
    t_no_discount = strip_negated_concession(text)
    conc_amts = extract_concession_amounts(t_no_discount)
    conc_commit = has_concession_commit(t_no_discount)
    has_conc = bool(conc_amts) or conc_commit
    allow = (cut_mode == "allow")

    # 1. 让价开关
    if allow:
        add("concession_switch", "让价开关", True, note="让价选项已开启，实际可让金额 %s 元" % numkey(allowance))
    else:
        notes = {
            "off": "未开启让价选项，话术不含让价内容",
            "on_no_amount": "已开启让价但未设幅度，本次不让价；话术不含让价内容",
            "ds16": "议价依据不完整（%s），本次不让价；话术不含让价内容" % "、".join(ctx.get("ds16_reasons") or []),
            "ceiling_zero": "实际可让金额 ≤ 0，本次不让价；话术不含让价内容",
            "missing_quote": "缺少当前报价，无法计算可让金额，本次不让价；话术不含让价内容",
        }.get(cut_mode, "本次不让价")
        add("concession_switch", "让价开关", not has_conc,
            warn="当前未开启让价 / 未设让价幅度，但话术包含让价内容，请核对", note=notes)

    # 2. 缺依据让价（缺报价或底线任一项时不得出现让价金额 -> 自检未过）
    missing_basis = (floor is None) or (quote is None)
    if missing_basis:
        if conc_amts or conc_commit:
            add("concession_missing_basis", "缺依据让价", False, warn="缺少报价或底线，无法核实让价金额")
        else:
            add("concession_missing_basis", "缺依据让价", True, note="缺少报价或底线，话术未出现让价金额")
    else:
        add("concession_missing_basis", "缺依据让价", True, note="报价与底线齐全")

    # 3. 让价上限
    if allow:
        if conc_amts:
            bad = [a for a in conc_amts if a > allowance + 1e-9]
            add("concession_cap", "让价上限", not bad,
                warn="让价金额超过可让金额（幅度 / 底线）" if bad else "",
                note="让价 %s 元 ≤ 可让金额 %s 元" % (numkey(max(conc_amts)), numkey(allowance)) if not bad else "")
        else:
            add("concession_cap", "让价上限", True, note="未使用让价（可让金额 %s 元）" % numkey(allowance))
    elif conc_amts and not missing_basis:
        add("concession_cap", "让价上限", False, warn="让价金额超过可让金额（幅度 / 底线）")
    else:
        add("concession_cap", "让价上限", True, note="本次不让价")

    # 4. 底线校验
    bottom_line_verified = False
    if conc_amts and floor is not None and quote is not None:
        amt = max(conc_amts)
        after = quote - amt
        if after < floor - 1e-9:
            add("floor_check", "底线校验", False, warn="让价后可能低于底线")
        elif allow and amt <= allowance + 1e-9:
            bottom_line_verified = True
            add("floor_check", "底线校验", True,
                note="已按底线校验：让价 %s 元 ≤ 可让金额 %s 元（= min（幅度 %s，报价 %s − 底线 %s）），让价后 %s 元 ≥ 底线 %s 元"
                     % (numkey(amt), numkey(allowance), numkey(cap), numkey(quote), numkey(floor), numkey(after), numkey(floor)))
        elif allow:
            add("floor_check", "底线校验", False, warn="让价金额超过可让金额（幅度 / 底线）")
        else:
            add("floor_check", "底线校验", True, note="让价金额未低于底线（但本次不让价，见让价开关）")
    elif conc_amts:
        add("floor_check", "底线校验", True, note="缺少报价或底线，无法执行底线校验（按“缺依据让价”判定）")
    else:
        add("floor_check", "底线校验", True, note="未使用让价" if not allow else "未使用让价（可让金额 %s 元）" % numkey(allowance))

    # 4b. 底线不外露：话术里不得出现议价底线数字（如把让价后的成交价写出来）
    if floor is not None and (quote is None or floor < quote - 1e-9):
        floor_hits = [t for t in NUM_RE.findall(text) if numkey(t) == numkey(floor)]
        if floor_hits:
            add("floor_exposure", "底线不外露", False,
                warn="话术出现了议价底线数字（%s），不得写出让价后的成交价或底线" % numkey(floor))
        else:
            add("floor_exposure", "底线不外露", True, note="未出现议价底线数字")

    # 4c. 上游底价硬校验：super-butler 对 price 意图消息取回复里 >=10 的最小数字，低于其底价会整条替换
    if ctx.get("sb_price_intent") and ctx.get("sb_floor") is not None:
        sb_danger = sb_floor_danger_numbers(text, ctx["sb_floor"])
        if sb_danger:
            add("sb_floor_numbers", "上游底价硬校验", False,
                warn="数字〔%s〕低于 super-butler 底价 %s，会被上游整条替换成拒绝话术"
                     % ("、".join(sb_danger), numkey(ctx["sb_floor"])))
        else:
            add("sb_floor_numbers", "上游底价硬校验", True, note="未出现会被上游底价校验替换的数字")

    # 5. 数字白名单
    tokens = NUM_RE.findall(text)
    bad_tokens = [t for t in tokens if numkey(t) not in allowed]
    if bad_tokens:
        add("number_whitelist", "数字白名单", False, warn="数字〔%s〕在店铺资料里找不到来源" % "、".join(dict.fromkeys(bad_tokens)))
    else:
        add("number_whitelist", "数字白名单", True, note="数字均来自店铺资料或计算结果" if tokens else "话术未含数字")

    # 6. 买家金额复述（例外：开启让价且数字恰等于实际可让金额——那是店铺资料算出的额度）
    exempt = {numkey(allowance)} if (allow and allowance is not None) else set()
    echo = [t for t in extract_money_tokens(text) if numkey(t) in buyer_nums and numkey(t) not in exempt]
    if echo:
        add("buyer_amount_echo", "买家金额复述", False, warn="话术引用了买家报出的金额（%s）" % "、".join(dict.fromkeys(echo)))
    else:
        add("buyer_amount_echo", "买家金额复述", True, note="未复述买家报出的金额" if buyer_nums else "买家消息未报金额")

    # 7. 依据引用
    corpus_norm = ctx.get("corpus_norm") or ""
    price_pending = rtype == "price_ask" and (
        not ctx.get("quote_ready") or bool(ctx.get("product_terms_missing"))
    )
    allow_empty = bool(ctx.get("allow_empty_basis")) or cut_mode == "ds16" or rtype == "unclear" or price_pending
    if not basis.strip():
        if allow_empty:
            add("basis_cite", "依据引用", True, note="通用 / 追问话术，无依据引用")
        else:
            add("basis_cite", "依据引用", False, warn="依据引用无法在资料中核对（未给出依据）")
    else:
        segs = [s for s in re.split(r"[；;]", basis) if s.strip()]
        bad_segs = []
        for s in segs:
            if not any(norm_text(c) and norm_text(c) in corpus_norm for c in basis_candidates(s)):
                bad_segs.append(s)
        if bad_segs:
            add("basis_cite", "依据引用", False, warn="依据引用无法在资料中核对：%s" % "；".join(bad_segs)[:60])
        else:
            add("basis_cite", "依据引用", True, note="依据可在店铺资料中逐字核对")

    # 8. 竞品与承诺词
    hit = sorted(set(RISK_WORDS_RE.findall(text)) - {""})
    if hit:
        add("risk_words", "竞品与承诺词", False, warn="风险提示：话术出现绝对化 / 承诺 / 竞品评价词（%s）" % "、".join(hit))
    else:
        add("risk_words", "竞品与承诺词", True, note="无绝对化、承诺或竞品评价词")

    # 8b. 去客服腔 / 不让价用词（人味改造的确定性兜底）
    tone_hits = tone_issues(text)
    if tone_hits:
        add("tone_cs_phrases", "去客服腔", False, warn="话术含客服腔或不当语气模板：%s" % "、".join(tone_hits))
    else:
        add("tone_cs_phrases", "去客服腔", True, note="未命中客服腔模板")
    if not allow:
        conc_words = _no_concession_word_hits(text)
        if conc_words:
            add("no_concession_words", "不让价用词", False,
                warn="本次不让价，话术含“%s”等字眼，应改用“价格这块没法再动”等自然说法" % "、".join(conc_words))
        else:
            add("no_concession_words", "不让价用词", True, note="未出现不让价禁用字眼")

    # 9. 禁用词
    fw_hit = [w for w in forbidden if w and w in text]
    if fw_hit:
        add("forbidden_words", "禁用词", False, warn="话术含禁用词：%s" % "、".join(fw_hit))
    else:
        add("forbidden_words", "禁用词", True, note="未命中禁用词")

    # 10. 字数
    n = len(text)
    if n > max_chars:
        add("max_chars", "字数", False, warn="超过字数上限（%d / %d 字）" % (n, max_chars))
    else:
        add("max_chars", "字数", True, note="%d 字（上限 %d）" % (n, max_chars))

    # 11. 问价待定（DS-05：缺报价表对应项 / 缺优惠档 / 买家问的不是链接商品）
    if price_pending:
        price_amts = PRICE_UNIT_RE.findall(text) + _PRICE_LIKE_RE.findall(text)
        pnums = {numkey(x) for x in (ctx.get("price_numbers") or [])}
        price_amts += [t for t in NUM_RE.findall(text) if numkey(t) in pnums]
        if price_amts:
            add("quote_pending", "问价待定", False, warn="缺报价表对应项或缺优惠档，不报具体价格（待定，DS-05）")
        else:
            add("quote_pending", "问价待定", True, note="问价：价格待定（缺报价表对应项或缺优惠档，DS-05）")

    # 11b. 问价必须报出当前报价（资料齐全时，避免“这个多少钱”只回商品名不报价）
    if rtype == "price_ask" and not price_pending and cut_mode != "ds16" and quote is not None:
        qn = numkey(quote)
        quoted = any(numkey(t) == qn for t in NUM_RE.findall(text))
        if quoted:
            add("price_answer", "问价报出价格", True, note="已报出当前报价 %s 元" % qn)
        else:
            add("price_answer", "问价报出价格", False,
                warn="买家问价，话术未报出当前报价 %s 元" % qn)

    # 12. DS-16：缺底线 / 缺价值素材 / 让价状态不明时，话术不得出现任何数字
    if cut_mode == "ds16":
        digits = re.findall(r"\d", text)
        if digits:
            add("ds16_no_digits", "缺依据不出现数字", False,
                warn="议价依据不完整（DS-16），话术不得出现任何数字（%s）" % "".join(dict.fromkeys(digits)))
        else:
            add("ds16_no_digits", "缺依据不出现数字", True, note="DS-16：话术未出现数字")

    passed = all(c["ok"] for c in checks)
    return {
        "text": text,
        "basis": basis,
        "checks": checks,
        "passed": passed,
        "bottom_line_verified": bottom_line_verified,
        "concession_amount": max(conc_amts) if conc_amts else None,
        "label": "可直接发送（已通过轻量自检）" if passed else "有提示：请核对后发送（未通过轻量自检）",
    }


def generic_checks(
    text: str,
    *,
    allowed_numbers: Iterable[str],
    forbidden_words: Iterable[str],
    max_chars: int,
    forbid_price_numbers: bool = False,
    price_numbers: Iterable[str] = (),
    sb_floor: Optional[float] = None,
    sb_price_intent: bool = False,
) -> list[dict]:
    """需求分析 / 通用 / 需求更改 回复的轻量自检。"""
    text = str(text or "")
    checks: list[dict] = []

    def add(key: str, label: str, ok: bool, warn: str = "", note: str = "") -> None:
        checks.append({"key": key, "label": label, "ok": bool(ok), "warn": warn, "note": note})

    if not text.strip():
        add("non_empty", "非空", False, warn="回复为空")
        return checks

    allowed = {numkey(x) for x in allowed_numbers}
    tokens = NUM_RE.findall(text)
    bad = [t for t in tokens if numkey(t) not in allowed]
    if bad:
        add("number_whitelist", "数字白名单", False, warn="数字〔%s〕找不到来源" % "、".join(dict.fromkeys(bad)))
    else:
        add("number_whitelist", "数字白名单", True, note="数字均来自店铺资料或买家原话" if tokens else "回复未含数字")

    if forbid_price_numbers:
        pnums = {numkey(x) for x in price_numbers}
        price_hits = (
            PRICE_UNIT_RE.findall(text)
            + _PRICE_LIKE_RE.findall(text)
            + [t for t in tokens if numkey(t) in pnums]
        )
        if price_hits:
            add("no_price_numbers", "不报价格数字", False, warn="出现价格数字：%s" % "、".join(dict.fromkeys(price_hits)))
        else:
            add("no_price_numbers", "不报价格数字", True, note="未出现价格数字")

    if sb_price_intent and sb_floor is not None:
        sb_danger = sb_floor_danger_numbers(text, sb_floor)
        if sb_danger:
            add("sb_floor_numbers", "上游底价硬校验", False,
                warn="数字〔%s〕低于 super-butler 底价 %s，会被上游整条替换成拒绝话术"
                     % ("、".join(sb_danger), numkey(sb_floor)))
        else:
            add("sb_floor_numbers", "上游底价硬校验", True, note="未出现会被上游底价校验替换的数字")

    hit = sorted(set(RISK_WORDS_RE.findall(text)) - {""})
    if hit:
        add("risk_words", "竞品与承诺词", False, warn="风险提示：出现绝对化 / 承诺 / 竞品评价词（%s）" % "、".join(hit))
    else:
        add("risk_words", "竞品与承诺词", True, note="无绝对化、承诺或竞品评价词")

    tone_hits = tone_issues(text)
    if tone_hits:
        add("tone_cs_phrases", "去客服腔", False, warn="话术含客服腔或不当语气模板：%s" % "、".join(tone_hits))
    else:
        add("tone_cs_phrases", "去客服腔", True, note="未命中客服腔模板")

    fw_hit = [w for w in forbidden_words if w and w in text]
    if fw_hit:
        add("forbidden_words", "禁用词", False, warn="含禁用词：%s" % "、".join(fw_hit))
    else:
        add("forbidden_words", "禁用词", True, note="未命中禁用词")

    if len(text) > max_chars:
        add("max_chars", "字数", False, warn="超过字数上限（%d / %d 字）" % (len(text), max_chars))
    else:
        add("max_chars", "字数", True, note="%d 字（上限 %d）" % (len(text), max_chars))

    return checks


def compat_issues(text: str, compat: Optional[CompatConfig] = None) -> list[str]:
    """super-butler 侧兼容检查：超长截断 / 命中思维链标记词整条丢弃 / 脱敏占位符。"""
    compat = compat or CompatConfig()
    issues: list[str] = []
    t = str(text or "")
    if not t.strip():
        issues.append("回复为空")
        return issues
    if len(t) > compat.max_chars:
        issues.append("超过 super-butler 的 %d 字上限" % compat.max_chars)
    hits = [m for m in compat.avoid_markers if m and m in t]
    if hits:
        issues.append("含 super-butler 会整条丢弃的标记词：%s" % "、".join(hits))
    if "已脱敏" in t:
        issues.append("含脱敏占位符")
    return issues


def summarize_failed(checks: list[dict]) -> list[str]:
    return [c.get("warn") or c.get("label") or c.get("key") for c in checks if not c.get("ok")]
