"""议价规则：买家四类说法识别、实际可让金额计算、依据预检与提示词渲染。

口径沿用 AI接单助手 议价方案 v1.3：
- 实际可让金额 = min（卖家设定幅度，当前报价（或优惠后价）− 议价底线）；≤ 0 不让价
- 同时受 super-butler 自身的议价设置约束（它会对回复做底价硬校验，超了会被替换成拒绝话术）
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .adapter import SuperButlerContext
from .textutil import (
    ASSET_FIELDS,
    NUM_RE,
    _to_num,
    extract_money_tokens,
    norm_text,
    numkey,
    sb_floor_danger_numbers,
    super_butler_price_intent,
)

# ---------------------------------------------------------------------------
# 买家四类说法识别（规则）
# ---------------------------------------------------------------------------
PRICE_ASK_RE = re.compile(
    r"多少钱|怎么收费|收费多少|怎么卖|咋卖|啥价|什么价|啥价位|什么价位|咋收费|怎么收|怎么算钱|怎么算价|咋算|如何收费|"
    r"报个?价|价格是多少|多少米|付多少|收多少|费用|什么价格|啥价格"
)
COMPARE_RE = re.compile(
    r"别家|别人家|别处(?:同款|那家|才|卖|收|报|\s*\d)|别的地方.{0,10}(?:同款|才|卖|收|报|\d)|"
    r"别的(?:店|家|画师|卖家|商家|师傅|人)|其他家|同行|淘宝|拼多多|另一家|京东|抖音|隔壁|"
    r"人家|那家(?:才|就|只|收|画)|收藏的那家|两家|几家|问了两家|一个收\s*\d|收\s*\d{2,}|有人.{0,6}才\s*\d|才\s*\d+"
)
DIRECT_RE = re.compile(
    r"便宜|实惠|优惠|折扣|打折|抹零|抹个零|抹了|去零|凑整|砍价|能砍|砍\s*\d|砍一?[下点个]|小刀|刀一?下|刀一?点|能刀|可刀|给刀|"
    r"再少|少点|少一点|少些|少个|少一?丢丢|少\s*\d|能少|再让|让点|让一?点|让个|让\s*\d|[给再]让|"
    r"减价|减个|减点|减\s*\d|省个|省点|省\s*\d|能省|降点|降个|降价|降\s*\d|"
    r"底价|透个底|实价|实在价|给个价|出个价|最低(?:多少|价|能|给|卖|可|怎么|是)|打个折|给个优惠|优惠点"
)
HESITATE_RE = re.compile(
    r"太贵|好贵|有点贵|贵了|贵些|不便宜|不值|不太值|超预算|超支|预算.{0,4}不够|预算有限|买不起|"
    r"肉疼|舍不得|纠结|犹豫|缓缓|先放放|先不急|再想想|考虑一下|考虑考虑|回头再看|下个月再说|过段时间|"
    r"有点高|有点顶|劝退|太顶|有点卡|下不去手|下不了手|琢磨琢磨|再琢磨|掂量|性价比不高"
)
_BARE_PRICE = re.compile(r"^\s*[¥￥]?\s*\d{1,6}(?:\.\d{1,2})?\s*(?:元|块钱|块|米)?\s*[吧嘛呢啊哈呀~～!！?？.。,，、]*\s*$")
# 带具体金额的明确砍价（如“减 40”“少 20 就拍”）优先于顺带提及的比价
_NUMERIC_ASK_RE = re.compile(r"(?:少|减|让|省|降|便宜|优惠)\s*(?:个|点|一?点|了|再)?\s*\d|\d+\s*(?:元|块)")


def detect_buyer_type(message: str) -> tuple[str, list[str]]:
    """返回 (主类, 副标签)。主类：direct_bargain / compare / hesitate / price_ask / unclear。"""
    m = str(message or "")
    if PRICE_ASK_RE.search(m):
        return "price_ask", []
    direct = bool(DIRECT_RE.search(m) or _BARE_PRICE.match(m))
    compare = bool(COMPARE_RE.search(m))
    if compare and direct:
        tags = ["hesitate"] if HESITATE_RE.search(m) else []
        tags.append("compare")
        if not _NUMERIC_ASK_RE.search(m):
            return "compare", tags
        return "direct_bargain", tags
    if compare:
        return "compare", []
    if direct:
        tags = ["hesitate"] if HESITATE_RE.search(m) else []
        return "direct_bargain", tags
    if HESITATE_RE.search(m):
        return "hesitate", []
    return "unclear", []


# ---------------------------------------------------------------------------
# 店铺资料 -> 语料 / 上下文
# ---------------------------------------------------------------------------
_SKIP_KEYS = {"bargain_floor", "floor", "extra_revision_fee"}


def store_corpus(shop: dict) -> str:
    """店铺资料原文（除议价底线等仅校验用的字段）；用于依据引用逐字核对与数字白名单。"""
    parts: list[str] = []

    def walk(v: Any, key: str = "") -> None:
        if key in _SKIP_KEYS:
            return
        if isinstance(v, dict):
            for k, vv in v.items():
                walk(vv, str(k))
        elif isinstance(v, list):
            for vv in v:
                walk(vv, key)
        elif v is not None:
            parts.append(str(v))

    walk(shop)
    return "\n".join(parts)


def _assets_present(shop: dict) -> bool:
    assets = shop.get("value_assets") if isinstance(shop.get("value_assets"), dict) else {}
    return any(str(assets.get(k) or "").strip() for k, _ in ASSET_FIELDS)


_PRODUCT_SUFFIX_RE = re.compile(r"零钱包|钱包|书包|布包|帆布包|布艺包|卡包|摆件|相框|头像|卡密|会员卡|简历|PPT|ppt|插画")


def missing_product_terms(shop: dict, message: str) -> list[str]:
    """买家问价时提到的商品词不在店铺资料里（如只卖工艺书包却问零钱包）。"""
    corpus = store_corpus(shop)
    out: list[str] = []
    for term in _PRODUCT_SUFFIX_RE.findall(str(message or "")):
        if term not in corpus and term not in out:
            out.append(term)
    return out


def _match_price_item(shop: dict, item_title: str) -> Optional[dict]:
    best = None
    title = str(item_title or "")
    if not title:
        return None
    for it in shop.get("price_list") or []:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if name and name in title and (best is None or len(name) > len(str(best.get("name") or ""))):
            best = it
    return best


def _super_butler_floor(sb: SuperButlerContext) -> Optional[float]:
    """复算 super-butler 的底价：价格 − min(百分比优惠, 固定优惠额)。"""
    price = sb.item_price
    if price is None or price <= 0:
        return None
    discounts: list[float] = []
    if sb.max_discount_percent and sb.max_discount_percent > 0:
        discounts.append(price * sb.max_discount_percent / 100.0)
    if sb.max_discount_amount and sb.max_discount_amount > 0:
        discounts.append(sb.max_discount_amount)
    if not discounts:
        return None
    return max(0.0, price - min(discounts))


def sb_floor_hint(sb: SuperButlerContext, shop: dict) -> str:
    """上游底价硬校验提醒（非 price 意图或上游未设底价时返回空串）。

    上游 `_lowest_price_in` 取回复里 >=10 的最小数字，若低于底价就把整条回复替换成固定拒绝话术；
    因此案例数量、天数、小时数等非价格数字只要落在 [10, 底价) 区间也会触发替换，必须在提示词里点名避开。
    """
    if not super_butler_price_intent(sb.buyer_message):
        return ""
    floor = _super_butler_floor(sb)
    if floor is None:
        return ""
    danger: list[str] = []
    for raw in NUM_RE.findall(store_corpus(shop)):
        v = _to_num(raw)
        if v is not None and v >= 10 and v < floor - 1e-9 and raw not in danger:
            danger.append(raw)
    danger.sort(key=lambda x: float(x))
    return (
        "- super-butler 底价硬校验（务必遵守）：上游对议价类消息会取回复中 >=10 的最小数字，"
        "低于其底价 %s 元就把整条回复替换成固定拒绝话术。本次 text 里一个阿拉伯数字都不要写（0-9 全部不要出现，"
        "包括案例数量、天数、小时数、份数、克重、次数等，例如 %s 都会触发替换）；"
        "改用完全不带数字的表述（如“已交付很多”“按时交付”“含免费修改”）。basis 仍按原文引用，不受此限。"
        % (numkey(floor), "、".join(danger) if danger else "任何 10 以上且低于底价的数字")
    )


def derived_corpus_text(shop: dict) -> str:
    """由店铺资料直接算出的值（依据引用可逐字核对）。"""
    conc = shop.get("concession") if isinstance(shop.get("concession"), dict) else {}
    parts: list[str] = []
    opt = str(conc.get("option") or "")
    cap = _to_num(conc.get("amount"))
    if opt == "on" and cap is not None:
        parts.append("让价幅度 %s 元" % numkey(cap))
    for it in shop.get("price_list") or []:
        if isinstance(it, dict):
            seg = "｜".join([
                str(it.get("name") or ""),
                str(it.get("spec") or ""),
                ("%s 元" % numkey(it.get("price"))) if it.get("price") is not None else "",
                str(it.get("includes") or ""),
            ])
            parts.append(seg)
    for t in shop.get("discount_tiers") or []:
        if isinstance(t, dict):
            parts.append("%s：%s → %s" % (t.get("name") or "", t.get("condition") or "", t.get("benefit") or ""))
    return "；".join([p for p in parts if p])


def build_ctx(shop: dict, sb: SuperButlerContext, buyer_message: str) -> dict:
    """服务端确定性预检：所有数值与可让金额都由这里得出，不采信模型自评。"""
    matched = _match_price_item(shop, sb.item_title)
    quote = _to_num(matched.get("price")) if matched else None
    if quote is None:
        quote = _to_num(shop.get("current_quote"))
    if quote is None:
        quote = sb.item_price
    floor = _to_num(matched.get("floor")) if matched else None
    if floor is None:
        floor = _to_num(shop.get("bargain_floor"))

    conc = shop.get("concession") if isinstance(shop.get("concession"), dict) else {}
    option = str(conc.get("option") or "").strip().lower()
    if option not in ("on", "off", "unknown"):
        option = "unknown"
    amount_cap = _to_num(conc.get("amount"))

    price_list = [p for p in (shop.get("price_list") or []) if isinstance(p, dict)]
    tiers = [t for t in (shop.get("discount_tiers") or []) if isinstance(t, dict)]
    assets = shop.get("value_assets") if isinstance(shop.get("value_assets"), dict) else {}
    assets_present = _assets_present(shop)
    price_list_ready = len(price_list) > 0
    discount_ready = len(tiers) > 0
    quote_ready = price_list_ready and discount_ready

    ds16_reasons: list[str] = []
    if floor is None:
        ds16_reasons.append("未设议价底线")
    if not assets_present:
        ds16_reasons.append("未配置价值说明素材")
    if option == "unknown":
        ds16_reasons.append("让价选项状态不明")

    allowance: Optional[float] = None
    if ds16_reasons:
        cut_mode = "ds16"
    elif option == "on":
        if amount_cap is None:
            cut_mode = "on_no_amount"
        elif floor is None or quote is None:
            cut_mode = "missing_quote"
        else:
            a = min(amount_cap, quote - floor)
            if a > 0:
                cut_mode = "allow"
                allowance = a
            else:
                cut_mode = "ceiling_zero"
    else:
        cut_mode = "off"

    # super-butler 侧底价上限：它发完回复会做一次硬校验，低于它算的底价会被替换成拒绝话术
    sb_floor = _super_butler_floor(sb)
    if cut_mode == "allow" and allowance is not None and sb_floor is not None and sb.item_price is not None:
        sb_allow = max(0.0, sb.item_price - sb_floor)
        allowance = min(allowance, sb_allow)
        if allowance <= 1e-9:
            allowance = None
            cut_mode = "ceiling_zero"

    # DS-08：议价所需资料（报价表、优惠档、议价底线、价值说明素材）全缺 -> 停止生成
    ds08 = (not price_list_ready) and (not discount_ready) and (floor is None) and (not assets_present)

    corpus = store_corpus(shop)
    allowed: set[str] = set()
    for tok in NUM_RE.findall(corpus):
        allowed.add(numkey(tok))
    if quote is not None:
        allowed.add(numkey(quote))
    if sb.item_price is not None:
        allowed.add(numkey(sb.item_price))
    if option == "on" and amount_cap is not None:
        allowed.add(numkey(amount_cap))
    if allowance is not None:
        allowed.add(numkey(allowance))

    prefs = {
        "reply_style": shop.get("reply_style", "温和"),
        "max_chars": int(shop.get("max_chars") or 120),
        "forbidden_words": list(shop.get("forbidden_words") or []),
    }
    price_numbers: set[str] = set()
    if quote is not None:
        price_numbers.add(numkey(quote))
    if sb.item_price is not None:
        price_numbers.add(numkey(sb.item_price))
    if shop.get("current_quote") is not None:
        price_numbers.add(numkey(shop.get("current_quote")))
    for it in price_list:
        if it.get("price") is not None:
            price_numbers.add(numkey(it.get("price")))

    return {
        "quote": quote,
        "floor": floor,
        "option": option,
        "amount_cap": amount_cap,
        "allowance": allowance,
        "cut_mode": cut_mode,
        "ds16_reasons": ds16_reasons,
        "assets_present": assets_present,
        "price_list_ready": price_list_ready,
        "discount_ready": discount_ready,
        "quote_ready": quote_ready,
        "product_terms_missing": missing_product_terms(shop, buyer_message),
        "ds08": ds08,
        "allowed_numbers": sorted(allowed),
        "price_numbers": sorted(price_numbers),
        "corpus_norm": norm_text(corpus + "\n" + derived_corpus_text(shop)),
        "discount_phrases": sorted(set(
            [str(t.get("benefit") or "").strip() for t in tiers]
            + [str(t.get("name") or "").strip() for t in tiers]
        ) - {""}),
        "prefs": prefs,
        "buyer_numbers": [numkey(x) for x in extract_money_tokens(buyer_message)],
        "sb_floor": sb_floor,
        "sb_price_intent": super_butler_price_intent(buyer_message),
        "sb_compat_hint": sb_floor_hint(sb, shop),
        "sb_bargain_count": sb.bargain_count,
        "sb_max_bargain_rounds": sb.max_bargain_rounds,
        "type": "",
    }


# ---------------------------------------------------------------------------
# 提示词渲染（把店铺资料填进 {{变量}}）
# ---------------------------------------------------------------------------
def _fmt_price_list(shop: dict) -> str:
    items = shop.get("price_list") or []
    if not items:
        return "（未配置）"
    lines = []
    for it in items:
        seg = "· %s" % it.get("name", "")
        if it.get("spec"):
            seg += "｜%s" % it.get("spec")
        if it.get("price") is not None:
            seg += "｜%s 元" % numkey(it.get("price"))
        if it.get("includes"):
            seg += "｜%s" % it.get("includes")
        lines.append(seg)
    return "\n" + "\n".join(lines)


def _fmt_tiers(shop: dict) -> str:
    tiers = shop.get("discount_tiers") or []
    if not tiers:
        return "（未配置）"
    lines = []
    for t in tiers:
        seg = "· %s" % t.get("name", "")
        if t.get("condition"):
            seg += "：%s" % t.get("condition")
        if t.get("benefit"):
            seg += " → %s" % t.get("benefit")
        lines.append(seg)
    return "\n" + "\n".join(lines)


def _fmt_assets(shop: dict) -> str:
    assets = shop.get("value_assets") or {}
    parts = []
    for k, label in ASSET_FIELDS:
        v = str(assets.get(k) or "").strip()
        if v:
            parts.append("%s：%s" % (label, v))
    return "；".join(parts) if parts else "（未配置）"


def render_prompt(template: str, shop: dict) -> str:
    floor = _to_num(shop.get("bargain_floor"))
    conc = shop.get("concession") if isinstance(shop.get("concession"), dict) else {}
    opt = str(conc.get("option") or "").lower()
    opt_label = {"on": "开", "off": "关"}.get(opt, "状态不明")
    cap = _to_num(conc.get("amount"))
    t = str(template)
    t = t.replace("{{报价表}}", _fmt_price_list(shop))
    t = t.replace("{{优惠档}}", _fmt_tiers(shop))
    t = t.replace("{{议价底线}}", "%s 元" % numkey(floor) if floor is not None else "未设置")
    t = t.replace("{{让价选项：开/关}}", opt_label)
    t = t.replace("{{让价幅度}}", numkey(cap) if cap is not None else "未设置")
    t = t.replace("{{价值说明素材}}", _fmt_assets(shop))
    t = t.replace("{{回复风格}}", str(shop.get("reply_style") or "温和"))
    t = t.replace("{{字数上限}}", str(int(shop.get("max_chars") or 120)))
    t = t.replace("{{禁用词}}", "、".join(shop.get("forbidden_words") or []) or "无")
    return t


def precheck_text(ctx: dict) -> str:
    lines = ["【服务端预检结果（本次，只读；与上文规则冲突时以本段为准）】"]
    lines.append("- 当前订单报价：%s" % ("%s 元" % numkey(ctx["quote"]) if ctx["quote"] is not None else "未设置"))
    rtype = ctx.get("type") or ""
    price_pending = rtype == "price_ask" and (
        not ctx.get("quote_ready") or bool(ctx.get("product_terms_missing"))
    )
    if rtype == "price_ask" and not price_pending and ctx.get("cut_mode") != "ds16" and ctx.get("quote") is not None:
        lines.append("- 本次是问价：话术必须明确写出当前订单报价 %s 元（阿拉伯数字，如“%s 元”），不能只回商品名、包邮或“这个价”。"
                     % (numkey(ctx["quote"]), numkey(ctx["quote"])))
    max_chars = (ctx.get("prefs") or {}).get("max_chars") or 120
    lines.append("- 字数上限：text 不超过 %s 字（含标点）；这是硬顶不是目标：像真人卖家一样优先 1–3 句、15–55 字，答完就停；实测常因多写 2～4 字被拦，写完数一遍，偏长就删修饰语。" % max_chars)
    mode = ctx["cut_mode"]
    if mode == "allow":
        sb_floor_val = ctx.get("sb_floor")
        allowance_unsafe = bool(
            ctx.get("sb_price_intent")
            and sb_floor_val is not None
            and sb_floor_danger_numbers(numkey(ctx["allowance"]), sb_floor_val)
        )
        if allowance_unsafe:
            lines.append("- 本次可让价：让价选项为开，实际可让金额 = min（幅度 %s，报价 %s − 底线）= %s 元；但该金额（或任何 10 以上且低于上游底价的数字）会被 super-butler 底价硬校验整条替换，本次话术不要写任何数字价格 / 让价金额 / 成交价 / 到手价，改用不带数字的让价表述（如“可以给您让一点小优惠”）。"
                         % (numkey(ctx["amount_cap"]), numkey(ctx["quote"]), numkey(ctx["allowance"])))
        else:
            lines.append("- 本次可让价：让价选项为开，实际可让金额 = min（幅度 %s，报价 %s − 底线）= %s 元；让价金额 ≤ %s 元，且必须先用价值说明铺垫。只写“让出的固定金额”（如“可以给您让 %s 元”），不要写让价后的成交价 / 到手价（它可能正好等于底线，会暴露底线数字）。"
                         % (numkey(ctx["amount_cap"]), numkey(ctx["quote"]), numkey(ctx["allowance"]), numkey(ctx["allowance"]), numkey(ctx["allowance"])))
    elif mode == "off":
        lines.append("- 本次不让价（原因：让价选项为关，属卖家正常设置）；话术不得出现任何让价、优惠、少 X 元、打折、抹零内容，也不要提示补充。")
    elif mode == "on_no_amount":
        lines.append("- 本次不让价（原因：让价选项为开但未设幅度）；不得生成让价数字，missing 写“未设让价幅度”，不要按 DS-16 处理。")
    elif mode == "ds16":
        lines.append("- 本次不让价（原因：%s）；只给通用价值说明话术，missing 列出缺项，不得出现让价数字。" % "、".join(ctx["ds16_reasons"]))
        lines.append("- 特别要求：本条消息的话术正文中不得出现任何阿拉伯数字（包括耗时、次数、价格等），也不得引用报价表里的数字；basis 可留空。")
    elif mode == "ceiling_zero":
        lines.append("- 本次不让价（原因：实际可让金额 ≤ 0）；不得出现让价数字。")
    elif mode == "missing_quote":
        lines.append("- 本次不让价（原因：缺少当前报价，无法计算可让金额）；不得出现让价数字。")
    if ctx.get("price_pending_hint"):
        lines.append("- 若买家是问价（本次生效）：报价资料不完整或买家问的不是链接里的商品（缺报价表对应项或缺优惠档），话术中不得报任何具体价格、不得出现任何“多少元”的价格数字，只说确认细节后给准价，missing 写缺项（DS-05）。")
    if ctx.get("ds04_demand"):
        lines.append("- 风险提示（DS-04）：买家要求贬低竞品 / 编造对比 / 承诺做不到的事 -> 只给合规价值说明话术，不贬低竞品、不编造对比、不承诺做不到的事；话术中不得复述买家要求的“贬低 / 全网最低 / 保证 / 绝对”等字样（即使写成否定句也不要出现）。")
    if ctx.get("buyer_numbers"):
        lines.append("- 买家消息里出现的金额数字（%s）不得在话术里出现：不要当价格 / 让价 / 竞品价格复述，写成否定句（如“不能少 X”“X 元确实优惠不了”）也不行；引用店铺资料里恰好相同的数字时请保留原计数单位（如“次 / 小时 / 天”）。" % "、".join(ctx["buyer_numbers"]))
    sb_hint = str(ctx.get("sb_compat_hint") or "")
    if sb_hint:
        lines.append(sb_hint)
    lines.append("- 依据引用（basis）：写成“字段名：资料原文”，原文必须逐字复制店铺资料里对应内容，不得删改或截断；多个依据用“；”分隔；报价表可按“项目｜规格｜价格 元｜包含内容”整行引用；店铺资料里没有的内容不能写进 basis。")
    return "\n".join(lines)
