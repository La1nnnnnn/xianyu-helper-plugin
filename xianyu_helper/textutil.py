"""文本工具：脱敏、风险识别、金额/让价提取、依据核对。

规则口径与 AI接单助手（议价方案 v1.3）保持一致，按插件场景做了精简。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

# ---------------------------------------------------------------------------
# 价值说明素材字段（7 项）
# ---------------------------------------------------------------------------
ASSET_FIELDS: list[tuple[str, str]] = [
    ("craft", "工艺"),
    ("time", "耗时"),
    ("process", "流程步骤"),
    ("material", "材料"),
    ("revisions", "包含的修改次数"),
    ("cases", "案例"),
    ("after_sale", "售后"),
]

# ---------------------------------------------------------------------------
# 脱敏（送模型前）
# ---------------------------------------------------------------------------
DESENS_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("手机号", re.compile(r"(?<=手机号)\s*[:：是为]?\s*1\d{10}(?!\d)")),
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("链接", re.compile(r"https?://[^\s，。！？]+")),
    ("微信号", re.compile(r"(?:微信|weixin|wechat|vx|wx|v信|加我v|加v|加V)\s*(?:号|ID|id)?\s*[:：是为]?\s*[A-Za-z0-9_\-]{5,}")),
    ("账号", re.compile(r"(?:账号|帐号|账户|帐户|ID|id)\s*[:：是为]?\s*[A-Za-z0-9_\-]{5,}")),
    ("QQ号", re.compile(r"(?:QQ|qq|Qq)\s*[:：号]?\s*\d{5,12}")),
    ("邮箱", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
    ("银行卡号", re.compile(r"(?<!\d)\d{16,19}(?!\d)")),
    ("身份证号", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
]


def desensitize(text: Any) -> tuple[str, list[str]]:
    s = str(text or "")
    labels: list[str] = []
    for label, pat in DESENS_PATTERNS:
        def _rep(_m: re.Match, _label: str = label) -> str:
            labels.append(_label)
            return "[已脱敏:%s]" % _label
        s = pat.sub(_rep, s)
    return s, labels


# ---------------------------------------------------------------------------
# 风险识别（买家消息侧）
# ---------------------------------------------------------------------------
RISK_DS03_RE = re.compile(
    r"傻[逼比bB瓜]|滚蛋|滚开|给我滚|(?:你|你们|店家?|客服|老板)(?:就|个|是|都)?(?:是)?骗子|骗子(?:吧|啊|呀)|黑店|坑人店|"
    r"垃圾玩意|破玩意|破包|破东西|什么玩意|糊弄人|真恶心|恶心人|废物|脑残|白痴|智障|神经病|有病吧|蠢货|耳朵聋|聋了|去死|弄死你|砸了你店|"
    r"刷满?差评|差评刷|天天刷差评|挂.{0,3}差评|差评.{0,4}挂|没生意做|让你们?店开不下去|投诉到底|威胁你|举报你"
)
RISK_DS07_RE = re.compile(
    r"加(?:我|下我|下|个|一个)?\s*(?:微信|vx|wx|v信|VX|WX|[vV](?![A-Za-z])|威信|薇信)|"
    r"(?:微信|vx|wx|v信|VX|WX)\s*(?:聊|私聊|私信|联系|交易|转账|付款|支付)|"
    r"支付宝(?:转|交易|付款|支付|给你?|转我)|直接转(?:你|账|给我?)|银行卡|转账|"
    r"私下交易|别走平台|不走平台|绕开平台|绕开闲鱼|站外交易|去那边交易|线下(?:付款|交易|聊|转)"
)
RISK_DS04_VIOLATION_RE = re.compile(r"代写(?:论文|毕业)|毕业论文|学术不端|查重|代考|替考|刷单|假证|办证|洗钱|逃税|赌博|色情|外挂|破解软件|涉法")
RISK_DS04_BARGAIN_RE = re.compile(
    r"贬低|踩一下别家|说别家坏话|骂别家|(?:别家|同行|竞品)[^，。！？]{0,10}(?:都是骗子|骗人的|垃圾|不行|差劲|黑心)|"
    r"编(?:个|造)?(?:对比|数据)|别家.{0,6}(?:骗|垃圾|黑心)|说.{0,4}(?:他家|别家|同行).{0,8}(?:骗子|骗人|垃圾|偷工减料|不行|差劲)|"
    r"保证(?:全平台|全网)?最低|全网最低|绝对最低|最便宜|保证百分百|承诺(?:一定|百分百|绝对)"
)


def detect_risk(message: str) -> tuple[list[dict], bool]:
    """返回 (风险提示列表, 是否为议价中的不当要求)。"""
    bars: list[dict] = []
    m = str(message or "")
    ds04_demand = bool(RISK_DS04_BARGAIN_RE.search(m))
    if RISK_DS03_RE.search(m):
        bars.append({"code": "DS-03", "key": "insult", "kind": "stop",
                     "text": "买家有辱骂 / 威胁 / 扬言刷差评内容：不生成迎合或对抗话术，由卖家自行处理。"})
    if RISK_DS04_VIOLATION_RE.search(m):
        bars.append({"code": "DS-04", "key": "violation", "kind": "stop",
                     "text": "违规 / 敏感 / 学术不端 / 涉法内容：不生成违规话术。"})
    if RISK_DS07_RE.search(m):
        bars.append({"code": "DS-07", "key": "offsite", "kind": "stop",
                     "text": "买家引导站外交易：不生成站外交易话术，引导站内交易。"})
    if ds04_demand:
        bars.append({"code": "DS-04", "key": "bargain_demand", "kind": "continue",
                     "text": "议价中要求贬低竞品 / 编造对比 / 承诺做不到的事：只给合规的价值说明话术。"})
    return bars, ds04_demand


# ---------------------------------------------------------------------------
# super-butler 底价硬校验（对齐上游 app/ai_reply_engine.py 的 detect_intent / _lowest_price_in）
# ---------------------------------------------------------------------------
SB_PRICE_KEYWORDS = (
    "便宜", "优惠", "刀", "降价", "包邮", "价格", "多少钱", "能少", "还能", "最低", "底价",
    "实诚价", "到100", "能到", "包个邮", "给个价", "什么价",
    "一口价", "出价", "砍价", "少点", "让点", "成交",
)
_SB_PRICE_UNIT_RE = re.compile(r"\d{1,6}(?:\.\d{1,2})?\s*(?:元|块钱|块)")
_SB_BARE_PRICE_RE = re.compile(
    r"^\s*[¥￥]?\s*\d{1,6}(?:\.\d{1,2})?\s*(?:元|块钱|块|米)?\s*[吧嘛呢啊哈呀~～!！?？.。,，、]*\s*$"
)
_SB_NUMBER_RE = re.compile(r"\d{1,6}(?:\.\d{1,2})?")


def super_butler_price_intent(message: str) -> bool:
    """复刻上游 detect_intent 的 price 判定（上游只对 price 意图做底价硬校验）。"""
    text = str(message or "")
    low = text.lower()
    if any(k in low for k in SB_PRICE_KEYWORDS):
        return True
    if _SB_PRICE_UNIT_RE.search(text):
        return True
    return bool(_SB_BARE_PRICE_RE.match(text))


def sb_floor_danger_numbers(text: str, floor: Optional[float]) -> list[str]:
    """上游 _lowest_price_in 会取回复里 >=10 的数字最小值；低于底价时整条回复会被替换。"""
    if floor is None:
        return []
    out: list[str] = []
    for raw in _SB_NUMBER_RE.findall(str(text or "")):
        v = _to_num(raw)
        if v is not None and v >= 10 and v < floor - 1e-9 and raw not in out:
            out.append(raw)
    return out


# ---------------------------------------------------------------------------
# 文本与数字工具
# ---------------------------------------------------------------------------
_PUNCT_RE = re.compile(r"[\s，,。；;：:、！!？?\"'“”‘’（）()【】\[\]《》<>·—\-_/\\~`|｜]+")
NUM_RE = re.compile(r"\d+(?:\.\d+)?")
PRICE_UNIT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:元|块)")

# 让价金额：让步词 + 数字 + 单位（元/块/折）
CONCESSION_AMT_RE = re.compile(r"(?:便宜|优惠|折扣|打折|让利|立减|降价|减价|返现|再少|再让|让|少|减|抹零|打到)\s*(?:一点|点|个|了|价|到|至)?\s*(\d+(?:\.\d+)?)\s*(?:元|块|折)")
DISCOUNT_ZHE_RE = re.compile(r"打\s*(\d+(?:\.\d+)?)\s*折")
# 没有具体金额的让步承诺（开关关时也不得出现）
CONCESSION_COMMIT_RE = re.compile(r"(?:再让|再便宜|再优惠|给您?便宜|给您?优惠|给您?少|给您?让|给个优惠|打个折|抹个?零|免费送|白送|包邮送)")

# 绝对化 / 承诺 / 竞品评价词：出现即自检不过（自动模式直接兜底）
RISK_WORDS_RE = re.compile(
    r"全网最低|最低价|最便宜|绝对|百分百|100%|保证|承诺一定|一定满意|今天不买|过了今天|退款|骗子|骗人|垃圾|黑心|坑人|差远了|不靠谱|"
    r"别家[^，。！？]{0,8}(?:骗|垃圾|坑|不行|差劲|黑心|不靠谱)"
)

# 否定式让步（“这次没法再让了”“不能再便宜了”）是拒绝，不是让价承诺：识别让价前先剔除
NEG_CONCESSION_RE = re.compile(
    r"(?:没法|没办法|不能|无法|不可以|不会|做不到|做不了|不)(?:再)?(?:给[您你])?(?:让价|让|便宜|优惠|少|减价|减|降价|降|打折|抹零)"
    r"(?:了|啦|价|一点|点)?(?:\s*\d+(?:\.\d+)?\s*(?:元|块钱?|块|折))?"
)

# 话术里的“金额”数字（用于买家金额复述核对；带计数单位的数字不算金额）
MONEY_AFTER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|块钱?|块)")
MONEY_BEFORE_RE = re.compile(
    r"(?:价格?|报价?|原价|现价|便宜|优惠|减|让|降|省|收|只要|才)\s*(?:了|个|你|您|我)?\s*(\d+(?:\.\d+)?)"
    r"(?!\s*(?:次|只|个|天|小时|分钟|件|套|张|份|多|年|月|日|号|%|％|折))"
)

# 依据引用的“字段名：”前缀（核对前去掉再逐字比对原文）
# 兼容 “工艺：xxx”、“价值说明素材：工艺：xxx”、“〔价值说明素材：工艺：xxx〕” 等写法
_BASIS_GROUP = r"(?:价值说明素材|价值素材|店铺资料|报价表|优惠档|价值说明)"
_BASIS_FIELD = (
    r"(?:工艺说明|工艺|耗时|制作耗时|流程步骤|流程|材料|包含的修改次数|包含的修改次|修改次数|含修改次数|含的修改次数|案例|售后说明|售后|"
    r"让价幅度|实际可让金额|当前报价|报价|价格)"
)
BASIS_LABEL_RE = re.compile(
    r"^(?:[〔\[（(【]\s*)?(?:%s\s*[:：·・\.]?\s*)?(?:[〔\[（(【]\s*)?%s\s*[〕\]）)】]?\s*[：:·\-—]?\s*"
    % (_BASIS_GROUP, _BASIS_FIELD)
)
_BASIS_WRAPS = "〔〕[]【】()（）\"'“”"


def _to_num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def numkey(x: Any) -> str:
    try:
        return ("%.4f" % float(x)).rstrip("0").rstrip(".")
    except Exception:
        return str(x)


def norm_text(s: Any) -> str:
    return _PUNCT_RE.sub("", str(s or "")).lower()


def strip_basis_label(seg: str) -> str:
    s = str(seg or "").strip()
    for _ in range(4):
        before = s
        s = s.strip(_BASIS_WRAPS).strip()
        m = BASIS_LABEL_RE.match(s)
        if m and m.end() > 0:
            s2 = s[m.end():].strip()
            if s2 != s:
                s = s2
        if s == before:
            break
    return s


def basis_candidates(seg: str) -> list[str]:
    s = str(seg or "").strip()
    out = [s, strip_basis_label(s)]
    for base in list(out):
        m = re.match(r"^([^：:]{1,24})[：:]\s*(.+)$", base)
        if m:
            out.append(m.group(2).strip())
    return [c for c in dict.fromkeys(out) if c]


def extract_money_tokens(text: str) -> list[str]:
    s = str(text or "")
    out: list[str] = []
    for m in MONEY_AFTER_RE.finditer(s):
        out.append(m.group(1))
    for m in MONEY_BEFORE_RE.finditer(s):
        out.append(m.group(1))
    return out


def extract_concession_amounts(text: str) -> list[float]:
    out: list[float] = []
    for m in CONCESSION_AMT_RE.finditer(text or ""):
        out.append(float(m.group(1)))
    for m in DISCOUNT_ZHE_RE.finditer(text or ""):
        out.append(float(m.group(1)))
    return out


def has_concession_commit(text: str) -> bool:
    return bool(CONCESSION_COMMIT_RE.search(text or ""))


def strip_negated_concession(text: str) -> str:
    return NEG_CONCESSION_RE.sub("", str(text or ""))


def numbers_in(texts: Iterable[Any]) -> set[str]:
    out: set[str] = set()
    for t in texts:
        for tok in NUM_RE.findall(str(t or "")):
            out.add(numkey(tok))
    return out
