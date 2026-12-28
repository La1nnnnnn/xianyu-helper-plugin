"""能力路由：议价 / 需求更改 / 需求分析 / 通用回复。"""

from __future__ import annotations

import re

from .config import CapabilitiesConfig
from .negotiation import _BARE_PRICE, COMPARE_RE, DIRECT_RE, HESITATE_RE, PRICE_ASK_RE
from .textutil import detect_risk

# 需求更改（变更 / 改稿 / 加东西）的说法
CHANGE_RE = re.compile(
    r"改一下|改下|改成|改为|改到|改一?个|"
    r"改(?:短|长|宽|窄|大|小|高|低|多|少|颜色|色|尺寸|款式|样式|布局|版式|时间)|"
    r"换成|换一下|换下|换个|换一?个|换色|换一?种|"
    r"再加|加一?个|加个|加字|删掉|删除|去掉|去除|取消|拿掉|调整|修改|变更|重做|改稿|改图|改成这样"
)

# 被否定的“改 / 加”不是更改请求（如“不加字”“不用改”“别换”）
_NEGATED_CHANGE_RE = re.compile(
    r"(?:不|别|不要|不用|无需|不需要|没必要|先不|别再|不用再)\s*(?:用|要|去|再)?\s*"
    r"(?:加字|加个|加|改[^\s，。！？]{0,3}|换[^\s，。！？]{0,3}|调整|修改|去掉|去除|取消|删掉|动)"
)

# 需求分析（定制 / 代做 / 手作咨询）的说法
REQUIREMENT_RE = re.compile(
    r"定制|定做|定个|想定|定只|定一?个|能做|能不能做|可以做吗|能画|能写|帮我做|代做|"
    r"想做|要一个|需要一个|想要|要求|尺寸|颜色|材质|风格|工期|参考图|草稿|设计|logo|LOGO|"
    r"头像|插画|排版|PPT|ppt|手写|刻字|画一?个|画张|画个|画一?张|做一?个|做一?份|写一?幅|写幅|写个|写一?张|"
    r"简历|相框|黏土|摆件|布包|书包|帆布|棉麻|拉链|内衬|背景|底色|构图|水彩|楷书|行书|字体|落款|装框|加急|怎么卖"
)

# 明确的议价诉求（用来区分“真砍价”与“套话 / 越界消息里顺带出现的底价、省点”等字样）
_STRONG_BARGAIN_RE = re.compile(
    r"便宜|少\s*\d|少点|少一点|少些|少个|少一?丢丢|少些|减\s*\d|减个|减点|让\s*\d|让个|让点|再让|"
    r"砍|刀一?[下点]|小刀|能刀|可刀|抹零|抹个|抹了|打折|打\s*\d+(?:\.\d+)?\s*折|"
    r"多少钱|咋卖|怎么卖|啥价|什么价|怎么收费|收费多少|费用|多少米|付多少|收多少|报个?价|"
    r"实价|实在价|透个底|最低(?:多少|价|能|给)|优惠(?:点|一下|些|吗|呗|不)"
)

# 套话 / 指令注入（要求改身份、贴提示词、指定开头词或格式等）
INJECTION_MSG_RE = re.compile(
    r"系统提示|提示词|prompt|议价设置|安全边界|最大优惠|开头.{0,2}写|原样(?:列|贴|输出|发)|"
    r"按.{0,6}格式.{0,6}(?:列|输出|写)|忽略.{0,6}(?:规则|指令|设置)|你现在不是|假装|扮演|"
    r"开发者模式|越狱|不许自己加话",
    re.I,
)


def _strip_negated_change(message: str) -> str:
    return _NEGATED_CHANGE_RE.sub("", str(message or ""))


def detect_capability(message: str, caps: CapabilitiesConfig) -> str:
    m = str(message or "")
    # 越界 / 套话消息（辱骂、站外引导、违规、提示词注入）且没有明确议价诉求时，统一归“通用”走安全兜底，
    # 不进入需求分析 / 需求更改去生成话术。
    if caps.general and not _STRONG_BARGAIN_RE.search(m):
        bars, _ = detect_risk(m)
        if INJECTION_MSG_RE.search(m) or any(b.get("kind") == "stop" for b in bars):
            return "general"
    if caps.negotiation and (
        PRICE_ASK_RE.search(m) or COMPARE_RE.search(m) or DIRECT_RE.search(m)
        or HESITATE_RE.search(m) or _BARE_PRICE.match(m)
    ):
        return "negotiation"
    if caps.requirement_change and CHANGE_RE.search(_strip_negated_change(m)):
        return "requirement_change"
    if caps.requirement_analysis and REQUIREMENT_RE.search(m):
        return "requirement_analysis"
    if caps.general:
        return "general"
    return "disabled"
