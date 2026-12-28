from __future__ import annotations

from xianyu_helper.state import StateStore


def test_log_and_recent(tmp_path):
    s = StateStore(tmp_path / "t.db")
    s.log_decision({"request_id": "r1", "capability": "negotiation", "action": "reply",
                    "latency_ms": 12, "checks": [{"key": "a", "ok": True}]})
    s.log_decision({"request_id": "r2", "capability": "general", "action": "fallback"})
    items = s.recent_decisions()
    assert len(items) == 2
    assert items[0]["request_id"] == "r2"
    assert items[1]["request_id"] == "r1"
    assert items[1]["latency_ms"] == 12


def test_change_state(tmp_path):
    s = StateStore(tmp_path / "t.db")
    assert s.get_remaining("fp") is None
    assert s.init_conversation("fp", 2) == 2
    assert s.consume_revision("fp") == 1
    assert s.consume_revision("fp") == 0
    assert s.consume_revision("fp") == 0
    assert s.get_remaining("fp") == 0
    # 已存在的指纹不会被 init 重置
    assert s.init_conversation("fp", 5) == 0
