"""本地 SQLite：决策留痕 + 需求更改（近似版）状态。"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    request_id TEXT,
    capability TEXT,
    buyer_type TEXT,
    strategy TEXT,
    action TEXT,
    reason TEXT,
    model TEXT,
    latency_ms INTEGER,
    checks TEXT,
    item_title TEXT,
    masked_message TEXT,
    reply_text TEXT
);
CREATE TABLE IF NOT EXISTS change_state(
    fingerprint TEXT PRIMARY KEY,
    remaining INTEGER NOT NULL,
    changes INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class StateStore:
    """轻量状态存储；每次操作独立连接，够插件这种低频场景用。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    # ------------------------------------------------------------------
    # 决策日志
    # ------------------------------------------------------------------
    def log_decision(self, record: dict[str, Any]) -> None:
        checks = record.get("checks")
        checks_json = json.dumps(checks, ensure_ascii=False) if checks is not None else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO decisions(
                    created_at, request_id, capability, buyer_type, strategy, action, reason,
                    model, latency_ms, checks, item_title, masked_message, reply_text
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    _now(),
                    str(record.get("request_id") or ""),
                    str(record.get("capability") or ""),
                    str(record.get("buyer_type") or ""),
                    str(record.get("strategy") or ""),
                    str(record.get("action") or ""),
                    str(record.get("reason") or ""),
                    str(record.get("model") or ""),
                    int(record.get("latency_ms") or 0),
                    checks_json,
                    str(record.get("item_title") or "")[:200],
                    str(record.get("masked_message") or "")[:500],
                    str(record.get("reply_text") or "")[:500],
                ),
            )
            conn.commit()

    def recent_decisions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # 需求更改（近似版）状态
    # ------------------------------------------------------------------
    def get_remaining(self, fingerprint: str) -> Optional[int]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT remaining FROM change_state WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return int(row[0]) if row is not None else None

    def init_conversation(self, fingerprint: str, included: int) -> int:
        """不存在则按 included 初始化；已存在则原样返回当前剩余次数。"""
        remaining = max(0, int(included))
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO change_state(fingerprint, remaining, changes, updated_at)
                   VALUES (?,?,0,?)
                   ON CONFLICT(fingerprint) DO NOTHING""",
                (fingerprint, remaining, _now()),
            )
            conn.commit()
            row = conn.execute(
                "SELECT remaining FROM change_state WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return int(row[0]) if row is not None else remaining

    def consume_revision(self, fingerprint: str) -> int:
        """扣 1 次修改余量，返回剩余次数。"""
        with self._lock, self._connect() as conn:
            conn.execute(
                """UPDATE change_state
                   SET remaining = remaining - 1, changes = changes + 1, updated_at = ?
                   WHERE fingerprint = ? AND remaining > 0""",
                (_now(), fingerprint),
            )
            conn.commit()
            row = conn.execute(
                "SELECT remaining FROM change_state WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def claim_revision(self, fingerprint: str, included: int, history_used: int = 0) -> tuple[int, bool]:
        """原子地“读余量 → 首次出现则按包含次数 − 历史已用次数初始化 → 有余量就扣 1 次”。

        返回 (扣减前的剩余次数, 本次是否扣减)。整个读-判-扣在同一个 IMMEDIATE 事务里完成，
        并发相同指纹的请求不会同时读到 remaining=1 而都回复“计入包含次数”。
        """
        initial = max(0, int(included) - max(0, int(history_used)))
        with self._lock:
            conn = self._connect()
            try:
                conn.isolation_level = None
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT remaining FROM change_state WHERE fingerprint = ?", (fingerprint,)
                ).fetchone()
                if row is None:
                    remaining_before = initial
                    conn.execute(
                        """INSERT INTO change_state(fingerprint, remaining, changes, updated_at)
                           VALUES (?,?,0,?)""",
                        (fingerprint, remaining_before, _now()),
                    )
                else:
                    remaining_before = int(row[0])
                consumed = remaining_before > 0
                if consumed:
                    conn.execute(
                        """UPDATE change_state
                           SET remaining = remaining - 1, changes = changes + 1, updated_at = ?
                           WHERE fingerprint = ? AND remaining > 0""",
                        (_now(), fingerprint),
                    )
                conn.execute("COMMIT")
                return remaining_before, consumed
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def refund_revision(self, fingerprint: str) -> None:
        """撤销一次已 claim 但最终未能发出的扣减（例如自检失败走了兜底）。"""
        with self._lock:
            conn = self._connect()
            try:
                conn.isolation_level = None
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """UPDATE change_state
                       SET remaining = remaining + 1, changes = CASE WHEN changes > 0 THEN changes - 1 ELSE 0 END,
                           updated_at = ?
                       WHERE fingerprint = ?""",
                    (_now(), fingerprint),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()
