from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xianyu_helper.config import load_config  # noqa: E402
from xianyu_helper.pipeline import Pipeline  # noqa: E402
from xianyu_helper.state import StateStore  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    c = load_config(ROOT / "config.example.json")
    c.logging.db_path = str(tmp_path / "guard.db")
    c.logging.store_text = False
    c.llm.api_key = ""
    c.llm.api_key_env = "XIANYU_HELPER_TEST_NO_KEY"
    return c


class FakeLLM:
    """测试用模型替身：记录调用、按脚本返回 JSON 或抛错。"""

    def __init__(self, responses=None, available=True, error=None):
        self._responses = responses
        self.available_flag = available
        self.error = error
        self.calls: list[dict] = []

    def available(self) -> bool:
        return self.available_flag

    def chat_json(self, system, user, *, timeout=None, temperature=None, max_tokens=None, deadline=None):
        self.calls.append({"system": system, "user": user, "timeout": timeout, "deadline": deadline,
                           "temperature": temperature, "max_tokens": max_tokens})
        if self.error is not None:
            raise self.error
        r = self._responses
        if callable(r):
            return r(system, user)
        if isinstance(r, list):
            if not r:
                raise AssertionError("FakeLLM responses exhausted")
            return r.pop(0)
        if r is None:
            raise AssertionError("FakeLLM no responses configured")
        return r


@pytest.fixture
def make_fake_llm():
    return FakeLLM


@pytest.fixture
def make_pipeline(cfg):
    def _make(llm=None) -> Pipeline:
        return Pipeline(cfg, llm=llm, state=StateStore(cfg.logging.db_path))
    return _make
