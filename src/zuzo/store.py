"""SQLite storage: sessions, memory, tasks/plans, token usage and skills."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    platform TEXT DEFAULT 'cli',
    user_id TEXT DEFAULT '',
    title TEXT DEFAULT '',
    created_at REAL,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT DEFAULT '',
    thinking TEXT DEFAULT '',
    provider TEXT DEFAULT '',
    model TEXT DEFAULT '',
    tokens_prompt INTEGER DEFAULT 0,
    tokens_completion INTEGER DEFAULT 0,
    meta TEXT DEFAULT '{}',
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    category TEXT DEFAULT 'fact',
    created_at REAL,
    updated_at REAL,
    UNIQUE(user_id, key)
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    status TEXT DEFAULT 'open',
    priority INTEGER DEFAULT 3,
    plan TEXT DEFAULT '[]',
    due_at TEXT DEFAULT '',
    created_at REAL,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS token_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT DEFAULT '',
    platform TEXT DEFAULT '',
    provider TEXT DEFAULT '',
    model TEXT DEFAULT '',
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_usage_created ON token_usage(created_at);
CREATE TABLE IF NOT EXISTS user_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT DEFAULT '',
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    when_text TEXT DEFAULT '',
    keywords TEXT DEFAULT '[]',
    body TEXT DEFAULT '',
    created_at REAL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT ''
);
"""


def _now() -> float:
    return time.time()


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            try:
                self._conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts "
                    "USING fts5(content, session_id UNINDEXED, role UNINDEXED)"
                )
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                pass
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ kv
    def kv_get(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def kv_set(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self._conn.commit()

    # ------------------------------------------------------------ sessions
    def ensure_session(self, session_id: Optional[str], platform: str = "cli", user_id: str = "") -> str:
        if not session_id:
            session_id = uuid.uuid4().hex[:12]
        now = _now()
        with self._lock:
            row = self._conn.execute("SELECT id FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO sessions(id,platform,user_id,title,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    (session_id, platform, str(user_id), "", now, now),
                )
                self._conn.commit()
        return session_id

    def new_session(self, platform: str = "cli", user_id: str = "") -> str:
        return self.ensure_session(None, platform, user_id)

    def set_session_title(self, session_id: str, title: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET title=? WHERE id=? AND (title='' OR title IS NULL)",
                (title[:80], session_id),
            )
            self._conn.commit()

    def touch_session(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (_now(), session_id))
            self._conn.commit()

    def list_sessions(self, user_id: Optional[str] = None, limit: int = 30) -> list[dict]:
        with self._lock:
            if user_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM sessions WHERE user_id=? ORDER BY updated_at DESC LIMIT ?",
                    (str(user_id), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                cnt = self._conn.execute(
                    "SELECT COUNT(*) c FROM messages WHERE session_id=?", (r["id"],)
                ).fetchone()["c"]
                d["message_count"] = cnt
                out.append(d)
            return out

    def get_session(self, session_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            return dict(row) if row else None

    def delete_session(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            if self.fts:
                self._conn.execute("DELETE FROM messages_fts WHERE session_id=?", (session_id,))
            self._conn.commit()

    # ------------------------------------------------------------ messages
    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        thinking: str = "",
        provider: str = "",
        model: str = "",
        tokens_prompt: int = 0,
        tokens_completion: int = 0,
        meta: Optional[dict] = None,
        created_at: Optional[float] = None,
    ) -> int:
        now = created_at or _now()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages(session_id,role,content,thinking,provider,model,"
                "tokens_prompt,tokens_completion,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id, role, content or "", thinking or "", provider or "", model or "",
                    int(tokens_prompt or 0), int(tokens_completion or 0),
                    json.dumps(meta or {}, ensure_ascii=False), now,
                ),
            )
            if self.fts and content:
                self._conn.execute(
                    "INSERT INTO messages_fts(content, session_id, role) VALUES(?,?,?)",
                    (content, session_id, role),
                )
            self._conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id))
            self._conn.commit()
            return int(cur.lastrowid)

    def get_messages(self, session_id: str, limit: Optional[int] = None, ascending: bool = True) -> list[dict]:
        with self._lock:
            if ascending:
                if limit:
                    rows = self._conn.execute(
                        "SELECT * FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
                        (session_id, limit),
                    ).fetchall()
                    rows = list(reversed(rows))
                else:
                    rows = self._conn.execute(
                        "SELECT * FROM messages WHERE session_id=? ORDER BY id ASC", (session_id,)
                    ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
                    (session_id, limit or 50),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["meta"] = json.loads(d.get("meta") or "{}")
                except Exception:
                    d["meta"] = {}
                out.append(d)
            return out

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            if self.fts:
                self._conn.execute("DELETE FROM messages_fts WHERE session_id=?", (session_id,))
            self._conn.commit()

    def session_search(self, query: str, user_id: Optional[str] = None, limit: int = 8) -> list[dict]:
        q_tokens = re.findall(r"[A-Za-z0-9\u0600-\u06FF_]+", query or "")
        if not q_tokens:
            return []
        with self._lock:
            results: list[dict] = []
            if self.fts:
                fts_q = " OR ".join('"' + t.replace('"', "") + '"' for t in q_tokens[:8])
                try:
                    sql = (
                        "SELECT m.session_id, m.role, m.content, m.created_at, s.title, s.user_id "
                        "FROM messages_fts f JOIN messages m ON m.id = f.rowid "
                        "LEFT JOIN sessions s ON s.id = f.session_id "
                        "WHERE f MATCH ?"
                    )
                    params: list[Any] = [fts_q]
                    if user_id is not None:
                        sql += " AND s.user_id=?"
                        params.append(str(user_id))
                    sql += " ORDER BY m.id DESC LIMIT ?"
                    params.append(limit)
                    for r in self._conn.execute(sql, params).fetchall():
                        d = dict(r)
                        d["snippet"] = _snippet(d["content"], q_tokens)
                        results.append(d)
                except sqlite3.OperationalError:
                    results = []
            if not results:
                like = "%" + q_tokens[0] + "%"
                rows = self._conn.execute(
                    "SELECT m.session_id, m.role, m.content, m.created_at, s.title, s.user_id "
                    "FROM messages m LEFT JOIN sessions s ON s.id=m.session_id "
                    "WHERE m.content LIKE ? ORDER BY m.id DESC LIMIT ?",
                    (like, limit),
                ).fetchall()
                for r in rows:
                    d = dict(r)
                    if user_id is not None and str(d.get("user_id") or "") != str(user_id):
                        continue
                    d["snippet"] = _snippet(d["content"], q_tokens)
                    results.append(d)
            return results[:limit]

    # -------------------------------------------------------------- memory
    def set_memory(self, user_id: str, key: str, value: str, category: str = "fact") -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO memory(user_id,key,value,category,created_at,updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value, category=excluded.category, updated_at=excluded.updated_at",
                (str(user_id), key.strip()[:200], str(value).strip(), category, now, now),
            )
            self._conn.commit()

    def get_memory(self, user_id: str, key: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM memory WHERE user_id=? AND key=?", (str(user_id), key)
            ).fetchone()
            return row["value"] if row else None

    def list_memory(self, user_id: str, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memory WHERE user_id=? ORDER BY updated_at DESC LIMIT ?",
                (str(user_id), limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_memory(self, user_id: str, key: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM memory WHERE user_id=? AND key=?", (str(user_id), key)
            )
            self._conn.commit()
            return cur.rowcount > 0

    # --------------------------------------------------------------- tasks
    def create_task(
        self,
        user_id: str,
        title: str,
        steps: Optional[list] = None,
        description: str = "",
        priority: int = 3,
        due_at: str = "",
    ) -> int:
        now = _now()
        normalized = _normalize_steps(steps or [])
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO tasks(user_id,title,description,status,priority,plan,due_at,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    str(user_id), title.strip(), description or "", "open", int(priority or 3),
                    json.dumps(normalized, ensure_ascii=False), due_at or "", now, now,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_task(self, task_id: int) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id=?", (int(task_id),)).fetchone()
            return self._task_row(row) if row else None

    def list_tasks(self, user_id: Optional[str] = None, status: Optional[str] = None, limit: int = 30) -> list[dict]:
        sql = "SELECT * FROM tasks WHERE 1=1"
        params: list[Any] = []
        if user_id is not None:
            sql += " AND user_id=?"
            params.append(str(user_id))
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY CASE status WHEN 'done' THEN 1 ELSE 0 END, priority ASC, id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._task_row(r) for r in rows]

    def update_task(self, task_id: int, **fields) -> Optional[dict]:
        allowed = {"title", "description", "status", "priority", "plan", "due_at"}
        sets = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "plan":
                value = json.dumps(_normalize_steps(value), ensure_ascii=False)
            sets.append(f"{key}=?")
            params.append(value)
        if not sets:
            return self.get_task(task_id)
        sets.append("updated_at=?")
        params.append(_now())
        params.append(int(task_id))
        with self._lock:
            self._conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", params)
            self._conn.commit()
        return self.get_task(task_id)

    def set_task_step(self, task_id: int, step_index: int, done: bool = True) -> Optional[dict]:
        task = self.get_task(task_id)
        if not task:
            return None
        plan = task["plan"]
        if 0 <= step_index < len(plan):
            plan[step_index]["done"] = done
        status = "done" if plan and all(s.get("done") for s in plan) else "in_progress"
        if not plan:
            status = task["status"]
        return self.update_task(task_id, plan=plan, status=status)

    def delete_task(self, task_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM tasks WHERE id=?", (int(task_id),))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _task_row(row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["plan"] = json.loads(d.get("plan") or "[]")
        except Exception:
            d["plan"] = []
        return d

    # --------------------------------------------------------------- usage
    def record_usage(self, usage, *, user_id: str = "", platform: str = "", provider: str = "", model: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO token_usage(user_id,platform,provider,model,prompt_tokens,completion_tokens,"
                "total_tokens,reasoning_tokens,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    str(user_id), platform, provider, model, usage.prompt_tokens, usage.completion_tokens,
                    usage.total_tokens, usage.reasoning_tokens, _now(),
                ),
            )
            self._conn.commit()

    def usage_summary(self, user_id: Optional[str] = None, hours: float = 24) -> dict:
        since = _now() - hours * 3600
        where = "created_at>=?"
        params: list[Any] = [since]
        if user_id is not None:
            where += " AND user_id=?"
            params.append(str(user_id))
        with self._lock:
            totals = self._conn.execute(
                f"SELECT COUNT(*) calls, COALESCE(SUM(prompt_tokens),0) prompt, "
                f"COALESCE(SUM(completion_tokens),0) completion, COALESCE(SUM(total_tokens),0) total, "
                f"COALESCE(SUM(reasoning_tokens),0) reasoning FROM token_usage WHERE {where}",
                params,
            ).fetchone()
            by_provider = self._conn.execute(
                f"SELECT provider, model, COUNT(*) calls, SUM(total_tokens) total FROM token_usage "
                f"WHERE {where} GROUP BY provider, model ORDER BY total DESC LIMIT 10",
                params,
            ).fetchall()
            all_time = self._conn.execute(
                "SELECT COALESCE(SUM(total_tokens),0) t, COUNT(*) c FROM token_usage"
            ).fetchone()
        return {
            "hours": hours,
            "calls": int(totals["calls"] or 0),
            "prompt_tokens": int(totals["prompt"] or 0),
            "completion_tokens": int(totals["completion"] or 0),
            "total_tokens": int(totals["total"] or 0),
            "reasoning_tokens": int(totals["reasoning"] or 0),
            "by_provider": [dict(r) for r in by_provider],
            "all_time_tokens": int(all_time["t"] or 0),
            "all_time_calls": int(all_time["c"] or 0),
        }

    def tokens_last_24h(self, user_id: Optional[str] = None) -> int:
        return self.usage_summary(user_id=user_id, hours=24)["total_tokens"]

    # --------------------------------------------------------- user skills
    def save_user_skill(
        self,
        user_id: str,
        title: str,
        description: str = "",
        when_text: str = "",
        keywords: Optional[list[str]] = None,
        body: str = "",
    ) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO user_skills(user_id,title,description,when_text,keywords,body,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    str(user_id), title.strip()[:200], description or "", when_text or "",
                    json.dumps(keywords or [], ensure_ascii=False), body or "", _now(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_user_skills(self, user_id: Optional[str] = None, limit: int = 50) -> list[dict]:
        with self._lock:
            if user_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM user_skills WHERE user_id=? OR user_id='' ORDER BY id DESC LIMIT ?",
                    (str(user_id), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM user_skills ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["keywords"] = json.loads(d.get("keywords") or "[]")
                except Exception:
                    d["keywords"] = []
                out.append(d)
            return out

    def delete_user_skill(self, skill_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM user_skills WHERE id=?", (int(skill_id),))
            self._conn.commit()
            return cur.rowcount > 0


def _normalize_steps(steps: list) -> list[dict]:
    out = []
    for item in steps or []:
        if isinstance(item, dict):
            title = str(item.get("title") or item.get("step") or "").strip()
            if title:
                out.append({"title": title, "done": bool(item.get("done", False))})
        elif isinstance(item, str):
            for line in item.splitlines():
                line = re.sub(r"^\s*(\d+[\.\)\-:]|[-*•✅☐])\s*", "", line).strip()
                if line:
                    out.append({"title": line, "done": False})
    return out


def _snippet(content: str, query_tokens: list[str], width: int = 160) -> str:
    content = (content or "").replace("\n", " ").strip()
    low = content.lower()
    pos = -1
    for tok in query_tokens:
        p = low.find(tok.lower())
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    if pos < 0:
        return content[:width]
    start = max(0, pos - width // 3)
    return ("…" if start > 0 else "") + content[start:start + width] + ("…" if start + width < len(content) else "")
