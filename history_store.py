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


def _completed_cards(raw: Any) -> List[Dict[str, Any]]:
    """Keep completed choices without live tool handles or editable drafts."""
    cards = []
    for card in raw[:32] if isinstance(raw, list) else []:
        if not isinstance(card, dict) or card.get("status") not in ("submitted", "skipped"):
            continue
        questions, results = card.get("questions"), card.get("answers")
        if not isinstance(questions, list):
            continue
        qs, answers = [], []
        for i, question in enumerate(questions[:6]):
            if not isinstance(question, dict) or not isinstance(question.get("question"), str):
                continue
            text = question["question"][:300]
            options = question.get("options")
            qs.append({"question": text, "is_multi_select": bool(question.get("is_multi_select")),
                       "options": [s[:220] for s in options[:8] if isinstance(s, str)] if isinstance(options, list) else []})
            if card["status"] == "submitted":
                answer = results[i] if isinstance(results, list) and i < len(results) else {}
                answer = answer if isinstance(answer, dict) else {}
                selected = answer.get("selected")
                answers.append({"question": text, "custom": str(answer.get("custom") or "")[:4096],
                                "selected": [s[:220] for s in selected[:8] if isinstance(s, str)]
                                if isinstance(selected, list) else []})
        if qs:
            cards.append({"id": str(card.get("id") or "")[:256], "status": card["status"],
                          "mode": "cli" if card.get("mode") == "cli" else "tool",
                          "questions": qs, "answers": answers})
    return cards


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
        if role == "assistant" and isinstance(item.get("answerInfo"), dict):
            entry["answerInfo"] = item["answerInfo"]
        if role == "assistant" and item.get("choiceCards"):
            cards = _completed_cards(item["choiceCards"])
            if cards:
                entry["choiceCards"] = cards
        cleaned.append(entry)
    return cleaned


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _escape_like(text: str) -> str:
    """转义 SQLite LIKE 通配符与反斜杠，配合 ESCAPE '\\' 实现字面量匹配。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_search_text(messages: List[Dict[str, Any]]) -> str:
    """提取纯文本检索内容，避免匹配 JSON 键名及反斜杠转义失真。"""
    parts: List[str] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        txt = m.get("text")
        if isinstance(txt, str) and txt.strip():
            parts.append(txt)
        ctx = m.get("ctxSummary")
        if isinstance(ctx, str) and ctx.strip():
            parts.append(ctx)
    return "\n".join(parts)


def normalize_compaction(value: Any, message_count: int, *, truncate: bool = True) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    summary, covered = value.get("summary"), value.get("covered")
    if not isinstance(summary, str) or type(covered) is not int:
        return {}
    summary = summary.strip()
    if not summary or not 0 <= covered <= message_count:
        return {}
    if len(summary) > MAX_COMPACT_SUMMARY_CHARS:
        if not truncate:
            return {}
        summary = summary[:MAX_COMPACT_SUMMARY_CHARS].rstrip()
        if not summary:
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
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def record_usage(self, provider: str, usage: dict) -> None:
        tokens = usage.get("total")
        try:
            with self._connect() as conn:
                conn.execute("""INSERT INTO daily_usage VALUES (?, ?, 1, ?, ?)
                    ON CONFLICT(day, provider) DO UPDATE SET requests=requests+1,
                    reported=reported+excluded.reported, tokens=tokens+excluded.tokens""",
                    (time.strftime("%Y-%m-%d"), provider, int(tokens is not None), tokens if tokens is not None else 0))
        except sqlite3.Error:
            pass

    def usage_summary(self, provider: str) -> dict:
        empty = {"today": {"requests": 0, "reported": 0, "tokens": 0}, "all": {"requests": 0, "reported": 0, "tokens": 0}}
        try:
            with self._connect() as conn:
                result = {}
                for period, day in (("today", time.strftime("%Y-%m-%d")), ("all", None)):
                    row = conn.execute("""SELECT COALESCE(SUM(requests),0) AS requests,
                        COALESCE(SUM(reported),0) AS reported, COALESCE(SUM(tokens),0) AS tokens
                        FROM daily_usage WHERE provider=? AND (? IS NULL OR day=?)""", (provider, day, day)).fetchone()
                    result[period] = dict(row) if row else {"requests": 0, "reported": 0, "tokens": 0}
                return result
        except sqlite3.Error:
            return empty

    def _backup_corrupt_db(self) -> None:
        """将损坏的数据库文件备份为 .broken 并清理残留 WAL/SHM 伴生文件。"""
        if self.db_path.exists():
            broken_path = self.db_path.with_name(self.db_path.name + ".broken")
            try:
                if broken_path.exists():
                    broken_path.unlink()
                self.db_path.replace(broken_path)
            except OSError:
                fallback = self.db_path.with_name(f"{self.db_path.name}.broken.{int(time.time())}")
                try:
                    self.db_path.replace(fallback)
                except OSError:
                    try:
                        self.db_path.unlink()
                    except OSError:
                        pass
        for suffix in ("-wal", "-shm"):
            sidecar = self.db_path.with_name(self.db_path.name + suffix)
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            check_row = conn.execute("PRAGMA quick_check").fetchone()
            if not check_row or str(check_row[0]).lower() != "ok":
                raise sqlite3.DatabaseError("SQLite integrity quick_check failed")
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
                    compaction_json TEXT NOT NULL DEFAULT '{}',
                    search_text TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute("""CREATE TABLE IF NOT EXISTS daily_usage (
                day TEXT NOT NULL, provider TEXT NOT NULL, requests INTEGER NOT NULL,
                reported INTEGER NOT NULL, tokens INTEGER NOT NULL, PRIMARY KEY(day, provider)
            )""")
            columns = conn.execute("PRAGMA table_info(sessions)").fetchall()
            col_names = {column["name"] for column in columns}
            if "compaction_json" not in col_names:
                conn.execute("ALTER TABLE sessions ADD COLUMN compaction_json TEXT NOT NULL DEFAULT '{}'")
            if "search_text" not in col_names:
                conn.execute("ALTER TABLE sessions ADD COLUMN search_text TEXT NOT NULL DEFAULT ''")
                # 迁移旧库记录：从 messages_json 回填纯文本检索列
                legacy_rows = conn.execute("SELECT id, messages_json FROM sessions").fetchall()
                for lr in legacy_rows:
                    try:
                        parsed_msgs = json.loads(lr["messages_json"])
                    except Exception:
                        parsed_msgs = []
                    stext = _build_search_text(parsed_msgs if isinstance(parsed_msgs, list) else [])
                    conn.execute("UPDATE sessions SET search_text = ? WHERE id = ?", (stext, lr["id"]))
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC)"
            )

    def _init_db(self) -> None:
        try:
            self._ensure_schema()
        except sqlite3.DatabaseError as exc:
            msg = str(exc).lower()
            is_corrupt = any(
                kw in msg
                for kw in ("malformed", "not a database", "corrupt", "quick_check failed", "file is encrypted")
            )
            if isinstance(exc, sqlite3.OperationalError) and not is_corrupt:
                # 锁超时/只读/权限等瞬态操作错误不应备份清空完好的历史库
                return
            self._backup_corrupt_db()
            try:
                self._ensure_schema()
            except sqlite3.Error:
                pass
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

        has_compaction_input = compaction is not None and compaction != {}
        compact = normalize_compaction(compaction, len(messages), truncate=True)
        # 传入非空但非法/越界的 compaction 时拒绝写入，绝不静默覆盖清空已有有效摘要
        if has_compaction_input and not compact:
            return False
        if compact:
            retained_start = max(0, len(messages) - MAX_MESSAGES_PER_SESSION)
            compact["covered"] = len(_sanitize_messages(messages[retained_start:compact["covered"]]))

        now = time.time()
        resolved_title = _derive_session_title(clean_msgs, title)
        payload = json.dumps(clean_msgs, ensure_ascii=False)
        search_text = _build_search_text(clean_msgs)
        compact_json = json.dumps(compact, ensure_ascii=False)
        try:
            with self._connect() as conn:
                cur = conn.execute("SELECT created_at FROM sessions WHERE id = ?", (sid,))
                row = cur.fetchone()
                created_at = _safe_float(row["created_at"], now) if row else now
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, title, model, source, messages_json, turn_count, created_at, updated_at,
                        compaction_json, search_text
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        model = excluded.model,
                        source = excluded.source,
                        messages_json = excluded.messages_json,
                        turn_count = excluded.turn_count,
                        updated_at = excluded.updated_at,
                        compaction_json = excluded.compaction_json,
                        search_text = excluded.search_text
                    """,
                    (sid, resolved_title, str(model or ""), str(source or ""), payload, user_turns, created_at, now,
                     compact_json, search_text),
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
        safe_limit = max(1, min(200, _safe_int(limit, 80)))
        try:
            with self._connect() as conn:
                if q:
                    like = f"%{_escape_like(q)}%"
                    rows = conn.execute(
                        """
                        SELECT id, title, model, source, turn_count, created_at, updated_at
                        FROM sessions
                        WHERE title LIKE ? ESCAPE '\\' OR search_text LIKE ? ESCAPE '\\'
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
                    "turn_count": _safe_int(r["turn_count"], 0),
                    "created_at": _safe_float(r["created_at"], 0.0),
                    "updated_at": _safe_float(r["updated_at"], 0.0),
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
                "turn_count": _safe_int(row["turn_count"], 0),
                "created_at": _safe_float(row["created_at"], 0.0),
                "updated_at": _safe_float(row["updated_at"], 0.0),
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

    def clear_all(self) -> Optional[int]:
        try:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM sessions")
                return int(cur.rowcount or 0)
        except sqlite3.Error:
            return None
