"""Agent tools: web, files, shell, Python, planning, memory, skills and more."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from . import http
from .difficulty import analyze as analyze_difficulty
from .search import format_results, web_search
from .sorting import ENGINES, sort_text

MAX_TOOL_OUTPUT = 7000

DANGEROUS_PATTERNS = [
    r"rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+/(\s|$|\*)",
    r"rm\s+-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+/(\s|$|\*)",
    r"\bmkfs(\.\w+)?\b",
    r"\bdd\b.*\bof=/dev/",
    r":\(\)\s*\{\s*:\|:&\s*\};:",
    r">\s*/dev/(sd|hd|nvme|vd)",
    r"\b(shutdown|reboot|poweroff|halt|init\s+0)\b",
    r"\bchmod\s+-R\s+777\s+/(\s|$)",
    r"\bchown\s+-R\s+.*\s+/(\s|$)",
]

READONLY_COMMANDS = {
    "ls", "ll", "la", "pwd", "cat", "head", "tail", "wc", "grep", "egrep", "find",
    "echo", "printf", "whoami", "id", "date", "uname", "df", "du", "free", "uptime",
    "ps", "which", "file", "stat", "sort", "uniq", "cut", "tr", "tree", "hostname",
    "nproc", "lscpu", "lsblk", "printf", "basename", "dirname", "realpath", "readlink",
}
GIT_READONLY = {"status", "diff", "log", "branch", "show", "remote", "rev-parse", "tag"}
SHELL_META_RE = re.compile(r"[;&|`$><\n]")


class ToolError(Exception):
    pass


@dataclass
class ToolContext:
    cfg: Any
    store: Any
    skills: Any
    pm: Any
    local_models: Any = None
    accounts: Any = None
    updater: Any = None
    user_id: str = "local"
    platform: str = "cli"
    session_id: str = ""
    mode: str = "build"
    approval: str = "smart"
    approval_cb: Optional[Callable[[str, str, str], bool]] = None  # (tool, preview, reason) -> bool
    emit: Optional[Callable[[dict], None]] = None
    timeout: int = 25
    extra: dict = field(default_factory=dict)

    @property
    def workspace(self) -> Path:
        return self.cfg.workspace

    def send_event(self, kind: str, **data) -> None:
        if self.emit:
            try:
                self.emit({"type": kind, **data})
            except Exception:
                pass


@dataclass
class ToolResult:
    ok: bool
    output: str
    denied: bool = False


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… [خروجی کوتاه شد؛ {len(text) - limit} کاراکتر دیگر]"


def _safe_path(ctx: ToolContext, path: str) -> Path:
    raw = Path(str(path or ".")).expanduser()
    root = ctx.workspace.resolve()
    target = raw if raw.is_absolute() else (root / raw)
    try:
        target = target.resolve()
    except Exception:
        target = target.absolute()
    if target != root and root not in target.parents:
        raise ToolError(f"دسترسی به مسیر خارج از فضای کاری مجاز نیست: {path}")
    return target


def is_readonly_command(command: str) -> bool:
    cmd = (command or "").strip()
    if not cmd or SHELL_META_RE.search(cmd):
        return False
    try:
        parts = shlex.split(cmd)
    except Exception:
        return False
    if not parts:
        return False
    first = parts[0]
    if first in READONLY_COMMANDS:
        return True
    if first == "git" and len(parts) > 1 and parts[1] in GIT_READONLY:
        return True
    if first in ("python3", "python", "node", "pip", "pip3") and len(parts) >= 2 and parts[1] in ("--version", "-V"):
        return True
    return False


def _confirm(ctx: ToolContext, tool: str, preview: str, reason: str) -> bool:
    if ctx.approval == "yolo":
        return True
    if ctx.approval_cb is None:
        return False
    ctx.send_event("approval_needed", tool=tool, preview=preview, reason=reason)
    try:
        allowed = bool(ctx.approval_cb(tool, preview, reason))
    except Exception:
        allowed = False
    ctx.send_event("approval_result", tool=tool, allowed=allowed)
    return allowed


# ----------------------------------------------------------------- handlers
def t_web_search(ctx: ToolContext, query: str = "", max_results: int = 5, **_) -> str:
    if not query:
        raise ToolError("عبارت جستجو لازم است")
    engines = ctx.cfg.get("search.engines", ["duckduckgo", "wikipedia", "mojeek"])
    resp = web_search(query, engines=engines, max_results=int(max_results or 5), timeout=float(ctx.cfg.get("search.timeout", 10)))
    return format_results(resp, max_results=int(max_results or 5))


def t_fetch_url(ctx: ToolContext, url: str = "", max_chars: int = 5000, **_) -> str:
    from .search import fetch_url
    page = fetch_url(url, max_chars=int(max_chars or 5000))
    return f"📄 {page['title']}\n🔗 {page['url']}\n\n{page['text']}"


def t_read_file(ctx: ToolContext, path: str = "", start_line: int = 1, end_line: int = 200, **_) -> str:
    target = _safe_path(ctx, path)
    if not target.exists():
        raise ToolError(f"فایل پیدا نشد: {path}")
    if target.is_dir():
        return t_list_files(ctx, path=path)
    raw = target.read_bytes()[:300_000]
    if b"\x00" in raw:
        raise ToolError("فایل باینری است و نمایش داده نمی‌شود")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    start = max(1, int(start_line or 1))
    end = min(len(lines), int(end_line or 200), start + 399)
    out = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
    more = f"\n… (کل خطوط: {len(lines)})" if end < len(lines) else ""
    return _truncate(f"📄 {target.relative_to(ctx.workspace.resolve())}\n{out}{more}")


def t_write_file(ctx: ToolContext, path: str = "", content: str = "", **_) -> str:
    if ctx.mode == "plan":
        raise ToolError("در حالت برنامه‌ریزی (plan) نوشتن فایل مجاز نیست. حالت را با /mode build عوض کن.")
    target = _safe_path(ctx, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(content or ""), encoding="utf-8")
    return f"✅ فایل نوشته شد: {target.relative_to(ctx.workspace.resolve())} ({len(str(content or ''))} کاراکتر)"


def t_edit_file(ctx: ToolContext, path: str = "", old_text: str = "", new_text: str = "", **_) -> str:
    if ctx.mode == "plan":
        raise ToolError("در حالت برنامه‌ریزی (plan) ویرایش فایل مجاز نیست.")
    target = _safe_path(ctx, path)
    if not target.exists():
        raise ToolError(f"فایل پیدا نشد: {path}")
    text = target.read_text(encoding="utf-8", errors="replace")
    if old_text not in text:
        raise ToolError("متن قدیمی در فایل پیدا نشد. فایل را دوباره بخوان و متن دقیق را بده.")
    target.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
    return f"✅ فایل ویرایش شد: {target.relative_to(ctx.workspace.resolve())}"


def t_list_files(ctx: ToolContext, path: str = ".", **_) -> str:
    target = _safe_path(ctx, path)
    if not target.exists():
        raise ToolError(f"مسیر پیدا نشد: {path}")
    if target.is_file():
        return str(target.relative_to(ctx.workspace.resolve()))
    items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:300]
    lines = [f"📁 {target.relative_to(ctx.workspace.resolve()) or '.'} ({len(items)} مورد)"]
    for p in items:
        if p.is_dir():
            lines.append(f"  📁 {p.name}/")
        else:
            try:
                size = p.stat().st_size
            except Exception:
                size = 0
            lines.append(f"  📄 {p.name} ({size} B)")
    return _truncate("\n".join(lines))


def t_shell(ctx: ToolContext, command: str = "", timeout: int = 25, **_) -> str:
    command = (command or "").strip()
    if not command:
        raise ToolError("دستور خالی است")
    if ctx.mode == "plan":
        raise ToolError("در حالت برنامه‌ریزی اجرای دستور شل مجاز نیست. حالت را با /mode build عوض کن.")
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, command, re.I):
            raise ToolError("این دستور پرخطر است و همیشه مسدود می‌شود.")
    readonly = is_readonly_command(command)
    if not readonly:
        allowed = _confirm(ctx, "shell", command, "اجرای دستور در ترمینال سرور")
        if not allowed:
            return "⛔️ اجرای دستور توسط کاربر تأیید نشد."
    limit = max(1, min(int(timeout or 25), 120, ctx.timeout))
    try:
        proc = subprocess.run(
            command, shell=True, cwd=str(ctx.workspace), capture_output=True,
            text=True, timeout=limit, errors="replace",
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"دستور بیش از {limit} ثانیه طول کشید و متوقف شد.")
    output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    return _truncate(f"$ {command}\n[exit {proc.returncode}]\n{output.strip() or '(بدون خروجی)'}")


def t_run_python(ctx: ToolContext, code: str = "", timeout: int = 25, **_) -> str:
    if not code:
        raise ToolError("کد پایتون خالی است")
    if ctx.mode == "plan":
        raise ToolError("در حالت برنامه‌ریزی اجرای کد مجاز نیست.")
    allowed = _confirm(ctx, "run_python", code[:500], "اجرای کد پایتون در سرور")
    if not allowed:
        return "⛔️ اجرای کد توسط کاربر تأیید نشد."
    limit = max(1, min(int(timeout or 25), 120, ctx.timeout))
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=str(ctx.workspace), capture_output=True,
            text=True, timeout=limit, errors="replace",
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"کد بیش از {limit} ثانیه اجرا شد و متوقف شد.")
    output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    return _truncate(f"[exit {proc.returncode}]\n{output.strip() or '(بدون خروجی)'}")


def t_sort_text(ctx: ToolContext, text: str = "", engine: str = "relevance", query: str = "", **_) -> str:
    if engine not in ENGINES:
        return f"موتور ناشناخته. موتورها: {', '.join(ENGINES)}"
    out = sort_text(text, engine=engine, query=query)
    return out or "(متنی برای مرتب‌سازی نبود)"


def t_analyze_difficulty(ctx: ToolContext, text: str = "", **_) -> str:
    d = analyze_difficulty(text)
    return json.dumps(d.to_dict(), ensure_ascii=False, indent=2)


def t_remember(ctx: ToolContext, key: str = "", value: str = "", **_) -> str:
    if not key or not value:
        raise ToolError("کلید و مقدار حافظه لازم است")
    ctx.store.set_memory(ctx.user_id, key, value, "fact")
    return f"🧠 در حافظه ذخیره شد: {key} = {value}"


def t_recall(ctx: ToolContext, key: str = "", **_) -> str:
    if key:
        val = ctx.store.get_memory(ctx.user_id, key)
        return f"{key} = {val}" if val is not None else f"چیزی با کلید «{key}» در حافظه نیست."
    items = ctx.store.list_memory(ctx.user_id, limit=50)
    if not items:
        return "حافظه خالی است."
    return "\n".join(f"• {m['key']}: {m['value']}" for m in items)


def t_session_search(ctx: ToolContext, query: str = "", limit: int = 6, **_) -> str:
    results = ctx.store.session_search(query, user_id=ctx.user_id, limit=int(limit or 6))
    if not results:
        return "در گفتگوهای قبلی چیزی پیدا نشد."
    lines = []
    for r in results:
        title = r.get("title") or "(بدون عنوان)"
        lines.append(f"🗂 {title} · نشست {r['session_id']} · {r['role']}\n   {r['snippet']}")
    return "\n".join(lines)


def t_task_create(ctx: ToolContext, title: str = "", steps: Any = None, description: str = "", priority: int = 3, **_) -> str:
    if not title:
        raise ToolError("عنوان کار لازم است")
    if isinstance(steps, str):
        try:
            parsed = json.loads(steps)
            if isinstance(parsed, list):
                steps_list = parsed
            else:
                steps_list = steps
        except Exception:
            steps_list = steps
    else:
        steps_list = steps or []
    tid = ctx.store.create_task(ctx.user_id, title, steps=steps_list, description=description, priority=int(priority or 3))
    task = ctx.store.get_task(tid)
    return f"🗂 کار #{tid} ساخته شد: {task['title']}\n" + _format_plan(task)


def _format_plan(task: dict) -> str:
    plan = task.get("plan") or []
    if not plan:
        return "   (بدون گام)"
    icons = {True: "✅", False: "☐"}
    lines = []
    for i, step in enumerate(plan):
        lines.append(f"   {i + 1}. {icons.get(bool(step.get('done')), '☐')} {step.get('title', '')}")
    return "\n".join(lines)


def t_task_list(ctx: ToolContext, status: str = "", **_) -> str:
    tasks = ctx.store.list_tasks(user_id=ctx.user_id, status=status or None, limit=25)
    if not tasks:
        return "📭 هیچ کاری ثبت نشده است."
    lines = ["🗂 کارها و برنامه‌ها:"]
    for t in tasks:
        status_fa = {"open": "باز", "in_progress": "در جریان", "done": "انجام‌شده", "cancelled": "لغوشده"}.get(t["status"], t["status"])
        lines.append(f"\n#{t['id']} [{status_fa}] {t['title']}" + (f" — {t['description']}" if t.get("description") else ""))
        lines.append(_format_plan(t))
    return _truncate("\n".join(lines))


def t_task_update(ctx: ToolContext, task_id: int = 0, status: str = "", step_index: int = -1, step_done: bool = True, title: str = "", **_) -> str:
    task = ctx.store.get_task(int(task_id or 0))
    if not task:
        raise ToolError(f"کار #{task_id} پیدا نشد")
    if int(step_index) >= 0:
        task = ctx.store.set_task_step(int(task_id), int(step_index), bool(step_done)) or task
    if status:
        task = ctx.store.update_task(int(task_id), status=status) or task
    if title:
        task = ctx.store.update_task(int(task_id), title=title) or task
    return f"✏️ کار #{task['id']} به‌روز شد [{task['status']}]: {task['title']}\n" + _format_plan(task)


def t_skill_list(ctx: ToolContext, query: str = "", **_) -> str:
    if query:
        matched = ctx.skills.match(query, user_id=ctx.user_id, limit=6)
        if not matched:
            return "مهارتی مطابق با این عبارت پیدا نشد."
        return "\n\n".join(f"🧩 {s.title} ({s.id})\n📝 {s.description}" for s in matched)
    skills = ctx.skills.all_skills(ctx.user_id)
    return "\n".join(f"• {s.id}: {s.title} — {s.description}" for s in skills)


def t_skill_get(ctx: ToolContext, skill_id: str = "", **_) -> str:
    skill = ctx.skills.get(skill_id, user_id=ctx.user_id)
    if not skill:
        raise ToolError(f"مهارت «{skill_id}» پیدا نشد")
    return f"🧩 {skill.title}\n🎯 {skill.when}\n\n{skill.body}"


def t_skill_save(ctx: ToolContext, title: str = "", body: str = "", description: str = "", when: str = "", keywords: str = "", **_) -> str:
    if not title or not body:
        raise ToolError("عنوان و متن مهارت لازم است")
    kw = [k.strip() for k in re.split(r"[,،\n]", keywords or "") if k.strip()]
    skill = ctx.skills.save_learned(ctx.user_id, title=title, body=body, description=description, when_text=when, keywords=kw or None)
    if not skill:
        raise ToolError("ذخیره مهارت ممکن نشد")
    return f"🧩 مهارت ذخیره شد: {skill.title} ({skill.id})"


def t_local_models(ctx: ToolContext, action: str = "status", model: str = "", **_) -> str:
    if ctx.local_models is None:
        raise ToolError("مدیر مدل‌های لوکال فعال نیست")
    action = (action or "status").lower()
    if action == "status":
        return ctx.local_models.format_status()
    if action == "list":
        return ctx.local_models.format_status()
    if action == "detect":
        found = ctx.local_models.detect_and_enable()
        if not found:
            return "سرور مدل لوکالی پیدا نشد."
        return "\n".join(f"✅ {f['provider']}: {', '.join(f['models'][:5])}" for f in found)
    if action == "pull":
        raise ToolError("نصب مدل ممکن است طولانی باشد؛ از دستور /local pull <model> یا منوی ربات استفاده کن.")
    if action == "delete":
        if not model:
            raise ToolError("نام مدل لازم است")
        ctx.local_models.delete(model)
        return f"🗑 مدل حذف شد: {model}"
    raise ToolError("عملیات نامعتبر است. گزینه‌ها: status, list, detect, delete")


def t_provider_list(ctx: ToolContext, **_) -> str:
    lines = []
    for p in ctx.pm.all():
        state = "🟢" if p.enabled else "⚪️"
        lines.append(
            f"{state} {p.id} — {p.name} [{p.type}/{p.tier}] "
            f"مدل: {p.default_model or '—'} | {'رایگان' if p.free else 'کلیددار'}{' | لوکال' if p.local else ''}"
        )
    active = ctx.cfg.get("routing.mode") == "pinned"
    lines.append("\nمسیریابی: " + ("ثابت روی " + str(ctx.cfg.get("routing.pinned_provider")) if active else "هوشمند (خودکار)"))
    return "\n".join(lines)


def t_current_time(ctx: ToolContext, **_) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S %Z")


def t_account_send(ctx: ToolContext, platform: str = "", target: str = "", text: str = "", **_) -> str:
    if ctx.accounts is None:
        raise ToolError("مدیر حساب‌ها فعال نیست")
    if not text:
        raise ToolError("متن پیام لازم است")
    preview = f"{platform} → {target}: {text[:200]}"
    if not _confirm(ctx, "account_send", preview, "ارسال پیام از حساب متصل"):
        return "⛔️ ارسال پیام تأیید نشد."
    return ctx.accounts.send(platform, target, text)


# ----------------------------------------------------------------- registry
def _params(props: dict, required: Optional[list[str]] = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}

TOOL_DEFS: dict[str, dict] = {
    "web_search": {
        "fn": t_web_search,
        "desc": "جستجوی وب در چند موتور جستجو و برگرداندن نتایج با لینک و خلاصه.",
        "params": _params({"query": {**S, "description": "عبارت جستجو"}, "max_results": {**I, "description": "تعداد نتایج (پیش‌فرض 5)"}}, ["query"]),
    },
    "fetch_url": {
        "fn": t_fetch_url,
        "desc": "خواندن متن اصلی یک صفحه وب با آدرس http/https.",
        "params": _params({"url": {**S, "description": "آدرس صفحه"}, "max_chars": {**I, "description": "حداکثر کاراکتر"}}, ["url"]),
    },
    "read_file": {
        "fn": t_read_file,
        "desc": "خواندن فایل از فضای کاری با شماره خط.",
        "params": _params({"path": S, "start_line": I, "end_line": I}, ["path"]),
    },
    "write_file": {
        "fn": t_write_file,
        "desc": "ساخت یا بازنویسی کامل فایل در فضای کاری.",
        "params": _params({"path": S, "content": S}, ["path", "content"]),
    },
    "edit_file": {
        "fn": t_edit_file,
        "desc": "جایگزینی یک بخش دقیق از فایل موجود.",
        "params": _params({"path": S, "old_text": S, "new_text": S}, ["path", "old_text", "new_text"]),
    },
    "list_files": {
        "fn": t_list_files,
        "desc": "فهرست کردن فایل‌ها و پوشه‌های یک مسیر در فضای کاری.",
        "params": _params({"path": S}),
    },
    "shell": {
        "fn": t_shell,
        "desc": "اجرای دستور در ترمینال سرور (در پوشه کاری). دستورهای پرخطر نیاز به تأیید دارند.",
        "params": _params({"command": S, "timeout": I}, ["command"]),
    },
    "run_python": {
        "fn": t_run_python,
        "desc": "اجرای کد پایتون در سرور و برگرداندن خروجی. نیاز به تأیید دارد.",
        "params": _params({"code": S, "timeout": I}, ["code"]),
    },
    "sort_text": {
        "fn": t_sort_text,
        "desc": "مرتب‌سازی یا خلاصه‌سازی متن با موتورهای Zuzo. موتورها: " + ", ".join(ENGINES),
        "params": _params({"text": S, "engine": {**S, "enum": list(ENGINES)}, "query": S}, ["text", "engine"]),
    },
    "analyze_difficulty": {
        "fn": t_analyze_difficulty,
        "desc": "تحلیل سطح سختی، دسته و نیازهای یک پیام.",
        "params": _params({"text": S}, ["text"]),
    },
    "remember": {
        "fn": t_remember,
        "desc": "ذخیره یک واقعیت یا ترجیح کاربر در حافظه بلندمدت.",
        "params": _params({"key": S, "value": S}, ["key", "value"]),
    },
    "recall": {
        "fn": t_recall,
        "desc": "خواندن حافظه بلندمدت؛ بدون کلید همه موارد را برمی‌گرداند.",
        "params": _params({"key": S}),
    },
    "session_search": {
        "fn": t_session_search,
        "desc": "جستجو در گفتگوهای قبلی کاربر.",
        "params": _params({"query": S, "limit": I}, ["query"]),
    },
    "task_create": {
        "fn": t_task_create,
        "desc": "ساخت کار/پروژه با فهرست گام‌ها برای برنامه‌ریزی و پیگیری.",
        "params": _params({"title": S, "steps": {"type": "array", "items": S, "description": "فهرست گام‌ها"}, "description": S, "priority": I}, ["title", "steps"]),
    },
    "task_list": {
        "fn": t_task_list,
        "desc": "نمایش کارها و وضعیت گام‌هایشان.",
        "params": _params({"status": S}),
    },
    "task_update": {
        "fn": t_task_update,
        "desc": "به‌روزرسانی وضعیت کار یا تیک زدن یک گام.",
        "params": _params({"task_id": I, "status": S, "step_index": I, "step_done": B, "title": S}, ["task_id"]),
    },
    "skill_list": {
        "fn": t_skill_list,
        "desc": "فهرست مهارت‌ها یا جستجوی مهارت مناسب.",
        "params": _params({"query": S}),
    },
    "skill_get": {
        "fn": t_skill_get,
        "desc": "خواندن متن کامل یک مهارت.",
        "params": _params({"skill_id": S}, ["skill_id"]),
    },
    "skill_save": {
        "fn": t_skill_save,
        "desc": "ذخیره یک مهارت/روش اجرایی جدید برای استفاده در آینده.",
        "params": _params({"title": S, "body": S, "description": S, "when": S, "keywords": S}, ["title", "body"]),
    },
    "local_models": {
        "fn": t_local_models,
        "desc": "وضعیت مدل‌های لوکال، شناسایی سرورها یا حذف مدل.",
        "params": _params({"action": {**S, "enum": ["status", "list", "detect", "delete"]}, "model": S}),
    },
    "provider_list": {
        "fn": t_provider_list,
        "desc": "فهرست پرووایدرها و وضعیت مسیریابی.",
        "params": _params({}),
    },
    "account_send": {
        "fn": t_account_send,
        "desc": "ارسال پیام از حساب متصل (تلگرام کاربری یا پیام‌رسان سازمانی بله).",
        "params": _params({"platform": {**S, "enum": ["telegram", "bale"]}, "target": {**S, "description": "نام کاربری/شناسه یا شماره تلفن"}, "text": S}, ["platform", "target", "text"]),
    },
    "current_time": {
        "fn": t_current_time,
        "desc": "زمان فعلی سرور.",
        "params": _params({}),
    },
}

# Tools that only read data and are safe in plan mode
READONLY_TOOLS = {
    "web_search", "fetch_url", "read_file", "list_files", "sort_text", "analyze_difficulty",
    "recall", "session_search", "task_list", "skill_list", "skill_get", "local_models",
    "provider_list", "current_time",
}


def tool_schemas(names: Optional[list[str]] = None) -> list[dict]:
    names = names or list(TOOL_DEFS)
    out = []
    for name in names:
        spec = TOOL_DEFS.get(name)
        if not spec:
            continue
        out.append({
            "type": "function",
            "function": {"name": name, "description": spec["desc"], "parameters": spec["params"]},
        })
    return out


def run_tool(ctx: ToolContext, name: str, arguments: Any) -> ToolResult:
    spec = TOOL_DEFS.get(name)
    if not spec:
        return ToolResult(False, f"ابزار ناشناخته: {name}. ابزارهای موجود: {', '.join(TOOL_DEFS)}")
    if not isinstance(arguments, dict):
        arguments = {}
    if name == "fetch_url" and not http.is_public_url(str(arguments.get("url", "")))[0]:
        return ToolResult(False, "آدرس نامعتبر یا غیرمجاز است: " + http.is_public_url(str(arguments.get("url", "")))[1])
    ctx.send_event("tool_start", tool=name, arguments=arguments)
    started = time.time()
    try:
        output = spec["fn"](ctx, **arguments)
        result = ToolResult(True, _truncate(str(output)))
    except TypeError as exc:
        result = ToolResult(False, f"آرگومان‌های ابزار {name} نامعتبر است: {exc}")
    except Exception as exc:
        result = ToolResult(False, f"خطا در ابزار {name}: {exc}")
    ctx.send_event("tool_end", tool=name, ok=result.ok, output=result.output, elapsed=round(time.time() - started, 2))
    return result
