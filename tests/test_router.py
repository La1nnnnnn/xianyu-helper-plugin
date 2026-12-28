from __future__ import annotations

import pytest

from xianyu_helper.config import CapabilitiesConfig
from xianyu_helper.router import detect_capability

ALLCAPS = CapabilitiesConfig(requirement_change=True)


@pytest.mark.parametrize("msg", [
    "能便宜点吗",
    "便宜 30 吧，不然就算了",
    "别家才 60，你这怎么 120",
    "太贵了，我再想想",
    "做一张头像大概多少钱",
    "120",
    "有点贵，能便宜点吗",
])
def test_negotiation_routes(msg):
    assert detect_capability(msg, ALLCAPS) == "negotiation"


def test_requirement_change_enabled():
    assert detect_capability("可以把颜色改成蓝色吗", ALLCAPS) == "requirement_change"


def test_requirement_change_disabled_falls_to_analysis():
    caps = CapabilitiesConfig(requirement_change=False)
    assert detect_capability("可以把颜色改成蓝色吗", caps) == "requirement_analysis"


def test_requirement_analysis():
    assert detect_capability("我想定制一个头像", ALLCAPS) == "requirement_analysis"


def test_general():
    assert detect_capability("在吗", ALLCAPS) == "general"


def test_all_disabled():
    caps = CapabilitiesConfig(negotiation=False, requirement_analysis=False,
                              requirement_change=False, general=False)
    assert detect_capability("能便宜点吗", caps) == "disabled"
