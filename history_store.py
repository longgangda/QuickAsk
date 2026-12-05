# -*- coding: utf-8 -*-
"""
QuickAsk 轻量级本地对话历史存储（基于 Python 标准库 sqlite3 + WAL 模式）：
- 零第三方依赖、跨平台通用、天然支持并发读写安全；
- 默认保存在与 config.json 同级的 history.db（Windows 下即 %APPDATA%\\QuickAsk\\history.db）；
- 自动维护会话标题、模型标识、来源标签与最近 200 条对话上限，避免数据库无限膨胀。
"""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Dict, Iterator, List, Optional

MAX_STORED_SESSIONS = 200
MAX_MESSAGES_PER_SESSION = 120
MAX_COMPACT_SUMMARY_CHARS = 4000


def _derive_session_title(messages: List[Dict[str, Any]], explicit_title: str = "") -> str:
    raw = (explicit_title or "").strip()
    if raw:
        return raw[:60]
    for m in messages:
        if isinstance(m, dict) and m.get("role") == "user" and not m.get("isError"):
            txt = " ".join(str(m.get("text") or "").split())
            if txt:
                return txt[:48] + ("…" if len(txt) > 48 else "")
    return "未命名对话"


def _sanitize_messages(messages: Any) -> List[Dict[str, Any]]:
    if not isinstance(messages, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for item in messages[-MAX_MESSAGES_PER_SESSION:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip()
        if role not in ("user", "assistant"):
            continue
        entry: Dict[str, Any] = {
            "role": role,
            "text": str(item.get("text") or ""),
        }
        if item.get("historyText"):
            entry["historyText"] = str(item["historyText"])
        if item.get("ctxSummary"):
            entry["ctxSummary"] = str(item["ctxSummary"])
        if item.get("isError") or item.get("is_error"):
            entry["isError"] = True
        if item.get("thoughtSec"):
            entry["thoughtSec"] = str(item["thoughtSec"])
        cleaned.append(entry)
    return cleaned


def normalize_compaction(value: Any, message_count: int) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    summary, covered = value.get("summary"), value.get("covered")
    if not isinstance(summary, str) or type(covered) is not int:
        return {}
    summary = summary.strip()
    if not summary or len(summary) > MAX_COMPACT_SUMMARY_CHARS or not 0 <= covered <= message_count:
        return {}
    return {"summary": summary, "covered": covered}


class HistoryStore:
    """线程安全的轻量 SQLite 历史对话存储引擎。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).resolve()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        model TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT '',
                        messages_json TEXT NOT NULL,
                        turn_count INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        compaction_json TEXT NOT NULL DEFAULT '{}'
                    )
                    """
                )
                columns = conn.execute("PRAGMA table_info(sessions)").fetchall()
                if not any(column["name"] == "compaction_json" for column in columns):
                    conn.execute("ALTER TABLE sessions ADD COLUMN compaction_json TEXT NOT NULL DEFAULT '{}'")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC)"
                )
        except sqlite3.Error:
            pass

    def upsert_session(
        self,
        session_id: str,
        messages: List[Dict[str, Any]],
        *,
        model: str = "",
        source: str = "",
        title: str = "",
        compaction: Any = None,
    ) -> bool:
        sid = str(session_id or "").strip()
        clean_msgs = _sanitize_messages(messages)
        if not sid or not clean_msgs:
            return False
        # 至少包含一条有效用户消息才落库，避免空壳或纯报错会话污染列表
        user_turns = sum(1 for m in clean_msgs if m.get("role") == "user" and not m.get("isError"))
        if user_turns <= 0:
            return False

        now = time.time()
        resolved_title = _derive_session_title(clean_msgs, title)
        payload = json.dumps(clean_msgs, ensure_ascii=False)
        compact = normalize_compaction(compaction, len(messages))
        if compact:
            retained_start = max(0, len(messages) - MAX_MESSAGES_PER_SESSION)
            compact["covered"] = len(_sanitize_messages(messages[retained_start:compact["covered"]]))
        compact_json = json.dumps(compact, ensure_ascii=False)
        try:
            with self._connect() as conn:
                cur = conn.execute("SELECT created_at FROM sessions WHERE id = ?", (sid,))
                row = cur.fetchone()
                created_at = float(row["created_at"]) if row else now
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, title, model, source, messages_json, turn_count, created_at, updated_at, compaction_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        model = excluded.model,
                        source = excluded.source,
                        messages_json = excluded.messages_json,
                        turn_count = excluded.turn_count,
                        updated_at = excluded.updated_at,
                        compaction_json = excluded.compaction_json
                    """,
                    (sid, resolved_title, str(model or ""), str(source or ""), payload, user_turns, created_at, now,
                     compact_json),
                )
                # 超过上限时自动清理最旧会话，保持数据库轻量
                conn.execute(
                    """
                    DELETE FROM sessions WHERE id IN (
                        SELECT id FROM sessions ORDER BY updated_at DESC LIMIT -1 OFFSET ?
                    )
                    """,
                    (MAX_STORED_SESSIONS,),
                )
            return True
        except sqlite3.Error:
            return False

    def list_sessions(self, query: str = "", limit: int = 80) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        safe_limit = max(1, min(200, int(limit)))
        try:
            with self._connect() as conn:
                if q:
                    like = f"%{q}%"
                    rows = conn.execute(
                        """
                        SELECT id, title, model, source, turn_count, created_at, updated_at
                        FROM sessions
                        WHERE title LIKE ? OR messages_json LIKE ?
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (like, like, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, title, model, source, turn_count, created_at, updated_at
                        FROM sessions
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (safe_limit,),
                    ).fetchall()
            return [
                {
                    "id": str(r["id"]),
                    "title": str(r["title"]),
                    "model": str(r["model"]),
                    "source": str(r["source"]),
                    "turn_count": int(r["turn_count"]),
                    "created_at": float(r["created_at"]),
                    "updated_at": float(r["updated_at"]),
                }
                for r in rows
            ]
        except sqlite3.Error:
            return []

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        sid = str(session_id or "").strip()
        if not sid:
            return None
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT id, title, model, source, messages_json, turn_count, created_at, updated_at, compaction_json
                    FROM sessions WHERE id = ?
                    """,
                    (sid,),
                ).fetchone()
            if not row:
                return None
            try:
                msgs = json.loads(row["messages_json"])
            except Exception:
                msgs = []
            msgs = msgs if isinstance(msgs, list) else []
            try:
                compact = normalize_compaction(json.loads(row["compaction_json"]), len(msgs))
            except (TypeError, ValueError):
                compact = {}
            return {
                "id": str(row["id"]),
                "title": str(row["title"]),
                "model": str(row["model"]),
                "source": str(row["source"]),
                "messages": msgs,
                "compaction": compact,
                "turn_count": int(row["turn_count"]),
                "created_at": float(row["created_at"]),
                "updated_at": float(row["updated_at"]),
            }
        except sqlite3.Error:
            return None

    def delete_session(self, session_id: str) -> bool:
        sid = str(session_id or "").strip()
        if not sid:
            return False
        try:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
                return cur.rowcount > 0
        except sqlite3.Error:
            return False

    def clear_all(self) -> int:
        try:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM sessions")
                return int(cur.rowcount or 0)
        except sqlite3.Error:
            return 0
