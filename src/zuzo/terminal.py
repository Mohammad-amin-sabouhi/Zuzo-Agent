"""Interactive terminal chat for Zuzo.

Works on any SSH/server terminal with zero third-party dependencies:
streaming output, thinking blocks, tool activity, slash commands, history,
tab completion, multiline input and a live token footer under every answer.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from . import __version__
from .accounts import (
    BaleSafirWizard, BotLoginWizard, TelegramUserWizard,
)
from .agent import AgentError, TokenLimitError, TurnResult
from .local_models import LocalModelError
from .search import ENGINE_TITLES, engine_list_text, fetch_url, format_results, web_search
from .sorting import ENGINES, engine_menu, sort_text
from .tokens import fmt_tokens, usage_from_openai
from .ui import (
    WATERMARK, banner, c, footer, print_banner, render_markdown, term_width, color_enabled,
)
from .tools import ToolContext, t_task_list, t_task_update

SLASH_COMMANDS = [
    "/help", "/banner", "/new", "/sessions", "/resume", "/save", "/compact", "/clear",
    "/model", "/providers", "/provider", "/think", "/mode", "/approval", "/yolo",
    "/plan", "/tasks", "/task", "/search", "/fetch", "/sort", "/moa", "/memory",
    "/remember", "/skills", "/skill", "/local", "/tokens", "/status", "/doctor",
    "/update", "/login", "/bots", "/account", "/lang", "/about", "/exit",
]

HELP_TEXT = """\
🦊 راهنمای Zuzo

💬 گفتگو
  فقط بنویس و Enter بزن. برای خط چندخطی آخر خط \\ بگذار.
  !<دستور>  اجرای مستقیم دستور شل در پوشه کاری (خارج از حافظه مدل)
  /new                 گفتگوی تازه
  /sessions            فهرست گفتگوهای قبلی
  /resume <id>         ادامه یک گفتگوی قبلی
  /save [file]         خروجی Markdown گفتگو
  /compact             خلاصه و فشرده‌سازی گفتگو
  /clear               پاک کردن صفحه

🧠 مدل و مسیریابی
  /think [auto|on|off]      حالت تفکر (خودکار برای پیام‌های سخت)
  /model [auto|provider/model]  انتخاب دستی یا بازگشت به مسیریابی هوشمند
  /providers                فهرست پرووایدرها
  /provider add|test|remove|use|enable|disable ...  مدیریت پرووایدر (رایگان، کلیددار، لوکال، کاستوم)
  /moa <متن>                رأی‌گیری موازی چند مدل و ترکیب پاسخ‌ها
  /mode [build|plan]        حالت اجرا (plan فقط خواندن و برنامه‌ریزی)
  /approval [smart|always|yolo]  سطح تأیید ابزارها
  /yolo                     روشن/خاموش کردن تأیید خودکار

🔍 جستجو و ابزارها
  /search <پرسش>            جستجوی چندموتوره وب
  /fetch <url>              خواندن متن صفحه
  /sort <موتور> | <متن>     مرتب‌سازی/خلاصه‌سازی متن (بدون آرگومان: فهرست موتورها)
  /tasks                    کارها و برنامه‌ها
  /task done <id> [شماره گام] · /task del <id>
  /plan <هدف>               ساخت برنامه عملیاتی و ثبت کارها
  /memory [list|add k v|del k] · /remember <متن>
  /skills [عبارت] · /skill <id>

🤖 مدل لوکال و حساب‌ها
  /local [status|detect|pull <model>|rm <model>|install]
  /login [telegram|bale|telegram-user|bale-safir]   اتصال مرحله‌به‌مرحله بات یا حساب
  /bots · /account status|chats|send <platform> <target> <text>

📊 سامانه
  /tokens · /status · /doctor · /update [check|apply] · /lang [fa|en] · /exit
"""


# ----------------------------------------------------------------- renderer
class StreamRenderer:
    """Prints streaming events from the agent with colors and code highlighting."""

    def __init__(self, *, show_route: bool = True, out=None):
        self.out = out or sys.stdout
        self.show_route = show_route
        self._thinking_open = False
        self._text_open = False
        self._in_code = False
        self._line_start = True
        self.color = color_enabled(self.out)

    def w(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    def handle(self, evt: dict) -> None:
        etype = evt.get("type")
        if etype == "route":
            if self.show_route:
                d = evt.get("difficulty") or {}
                route = f"⚙️ {evt.get('provider')}/{evt.get('model')}  ·  🎯 {d.get('label_fa', '')} ({d.get('category', '')})"
                if evt.get("reason"):
                    route += f"  ·  {evt.get('reason')}"
                self._close_text()
                self.w(c("  " + route, "dim", enabled=self.color) + "\n")
        elif etype == "thinking_delta":
            if not self._thinking_open:
                self._close_text()
                self.w("\n" + c("  💭 تفکر: ", "purple", bold=True, enabled=self.color))
                self._thinking_open = True
            self.w(c(evt.get("text", ""), "dim", italic=True, enabled=self.color))
        elif etype == "text_delta":
            if self._thinking_open:
                self._thinking_open = False
                self.w("\n")
            if not self._text_open:
                self.w("\n" + c("  🦊 ", "orange", bold=True, enabled=self.color))
                self._text_open = True
            chunk = evt.get("text", "")
            self._write_stream_text(chunk)
        elif etype == "tool_call":
            self._close_text()
            args = json.dumps(evt.get("arguments") or {}, ensure_ascii=False)
            if len(args) > 160:
                args = args[:157] + "..."
            self.w(c(f"  🛠 {evt.get('tool')} {args}", "cyan", enabled=self.color) + "\n")
        elif etype == "approval_needed":
            self.w(c(f"\n  ⚠️ تأیید لازم: {evt.get('tool')} — {evt.get('reason', '')}\n", "gold", bold=True, enabled=self.color))
            preview = str(evt.get("preview") or "")
            self.w(c("  " + preview.replace("\n", "\n  ") + "\n", "white", enabled=self.color))
        elif etype == "tool_end":
            icon = "✅" if evt.get("ok") else "❌"
            first = (evt.get("output") or "").strip().splitlines()
            snippet = first[0][:110] if first else ""
            self.w(c(f"  {icon} {evt.get('tool')} · {evt.get('elapsed', 0)}s" + (f" · {snippet}" if snippet else ""), "green" if evt.get("ok") else "red", dim=True, enabled=self.color) + "\n")
        elif etype == "provider_error":
            self.w(c(f"  ⚠️ {evt.get('provider')}: {evt.get('message')}", "red", enabled=self.color) + "\n")
        elif etype == "status":
            self._close_text()
            self.w(c(f"  {evt.get('text', '')}", "gold", enabled=self.color) + "\n")
        elif etype == "learned":
            self.w(c(f"  🧩 مهارت جدید آموخته و ذخیره شد: {evt.get('title')}", "purple", enabled=self.color) + "\n")

    def _write_stream_text(self, chunk: str) -> None:
        if not self.color:
            self.w(chunk)
            return
        for line in chunk.splitlines(keepends=True):
            stripped = line.strip()
            if stripped.startswith("```"):
                self._in_code = not self._in_code
                self.w(c(line, "dim"))
                continue
            if self._in_code:
                self.w(c(line, "ice"))
            else:
                self.w(line)
        if chunk.endswith("\n"):
            self._line_start = True

    def _close_text(self) -> None:
        if self._text_open:
            self._text_open = False
        if self._thinking_open:
            self._thinking_open = False

    def finish(self) -> None:
        self._close_text()
        self.w("\n")


def cli_approval(tool: str, preview: str, reason: str) -> bool:
    """Ask the human in the terminal before risky tools run."""
    try:
        answer = input(c(f"  ⚠️ اجرای «{tool}» تأیید شود؟ [{reason}] (y/N): ", "gold", bold=True))
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in ("y", "yes", "بله", "ب", "آره")


def run_agent_stream(rt, session_id: Optional[str], text: str, *, user_id: str = "local", platform: str = "cli",
                     renderer: Optional[StreamRenderer] = None, override: Optional[str] = None,
                     thinking: Optional[str] = None, approval_cb: Optional[Callable] = None) -> TurnResult:
    renderer = renderer or StreamRenderer()
    approval_cb = approval_cb or cli_approval
    try:
        result = rt.agent.run_turn(
            session_id, text, user_id=user_id, platform=platform, on_event=renderer.handle,
            override=override, thinking=thinking, approval_cb=approval_cb,
        )
    except KeyboardInterrupt:
        renderer.finish()
        raise
    renderer.finish()
    return result


class TerminalApp:
    def __init__(self, rt):
        self.rt = rt
        self.cfg = rt.cfg
        self.session_id: Optional[str] = self.rt.store.kv_get("cli_session") or None
        if not self.session_id:
            self.session_id = self.rt.store.new_session("cli", "local")
            self.rt.store.kv_set("cli_session", self.session_id)
        self._setup_readline()

    # ------------------------------------------------------------- readline
    def _setup_readline(self) -> None:
        try:
            import readline

            hist = self.cfg.home / "history.txt"
            try:
                if hist.exists():
                    readline.read_history_file(str(hist))
            except Exception:
                pass
            try:
                readline.set_history_length(1000)
            except Exception:
                pass

            app = self

            class _Completer:
                def complete(self, text, state):
                    options = app._completions(text)
                    try:
                        return options[state]
                    except IndexError:
                        return None

            readline.set_completer(_Completer().complete)
            readline.parse_and_bind("tab: complete")
            readline.set_completer_delims(" \t\n")
            self._readline = readline
            self._hist_file = hist
        except Exception:
            self._readline = None
            self._hist_file = None

    def _completions(self, text: str) -> list[str]:
        if text.startswith("/"):
            return [cmd + " " for cmd in SLASH_COMMANDS if cmd.startswith(text)]
        return []

    def _save_history(self) -> None:
        if self._readline and self._hist_file:
            try:
                self._readline.write_history_file(str(self._hist_file))
            except Exception:
                pass

    # ----------------------------------------------------------------- loop
    def run(self) -> None:
        print_banner()
        if self.cfg.first_run:
            print(c("  ✨ اولین اجرا: پرووایدر رایگان Pollinations از قبل فعال است. بدون کلید API شروع کن!", "green") + "\n")
        while True:
            try:
                line = input(c("🦊 شما › ", "orange", bold=True))
            except EOFError:
                print()
                break
            except KeyboardInterrupt:
                print()
                continue
            text = line.strip()
            if not text:
                continue
            # Multiline continuation with trailing backslash
            while text.endswith("\\") and not text.startswith("/"):
                try:
                    nxt = input(c("   … › ", "dim"))
                except (EOFError, KeyboardInterrupt):
                    break
                text = text[:-1].rstrip("\n") + "\n" + nxt
            if text.startswith("!"):
                self._bang_shell(text[1:].strip())
                continue
            if text.startswith("/"):
                should_exit = self.handle_command(text)
                if should_exit:
                    break
                continue
            try:
                result = run_agent_stream(self.rt, self.session_id, text)
                print(footer(result))
                self.session_id = result.session_id
                self.rt.store.kv_set("cli_session", self.session_id)
            except TokenLimitError as exc:
                print(c(f"\n⛔️ {exc}", "red"))
            except AgentError as exc:
                print(c(f"\n❌ {exc}", "red"))
            except KeyboardInterrupt:
                print(c("\n⏹ پاسخ متوقف شد.", "gold"))
            except Exception as exc:
                print(c(f"\n❌ خطای غیرمنتظره: {exc}", "red"))
            print()
        self._save_history()
        print(c(f"\n🦊 {WATERMARK} — خداحافظ!", "orange"))

    def _bang_shell(self, command: str) -> None:
        if not command:
            print(c("  نمونه: !ls -la", "dim"))
            return
        try:
            proc = subprocess.run(command, shell=True, cwd=str(self.cfg.workspace), timeout=60, capture_output=True, text=True)
            out = (proc.stdout or "") + (proc.stderr or "")
            print(c(f"  $ {command} · exit {proc.returncode}", "dim"))
            print(out.rstrip() or "  (بدون خروجی)")
        except Exception as exc:
            print(c(f"  ❌ خطا: {exc}", "red"))

    def _ctx(self, **overrides) -> ToolContext:
        base = dict(
            cfg=self.cfg, store=self.rt.store, skills=self.rt.skills, pm=self.rt.pm,
            local_models=self.rt.local_models, accounts=self.rt.accounts, updater=self.rt.updater,
            user_id="local", platform="cli", session_id=self.session_id or "",
        )
        base.update(overrides)
        return ToolContext(**base)

    # ------------------------------------------------------------- commands
    def handle_command(self, line: str) -> bool:
        parts = line.split()
        cmd = parts[0].lower()
        args = parts[1:]
        rest = line[len(cmd):].strip()
        handler = {
            "/help": self.cmd_help, "/banner": lambda a, r: (print_banner(), None)[1],
            "/new": self.cmd_new, "/sessions": self.cmd_sessions, "/resume": self.cmd_resume,
            "/save": self.cmd_save, "/export": self.cmd_save, "/compact": self.cmd_compact,
            "/clear": self.cmd_clear, "/model": self.cmd_model, "/providers": self.cmd_providers,
            "/provider": self.cmd_provider, "/think": self.cmd_think, "/mode": self.cmd_mode,
            "/approval": self.cmd_approval, "/yolo": self.cmd_yolo, "/plan": self.cmd_plan,
            "/tasks": self.cmd_tasks, "/task": self.cmd_task, "/search": self.cmd_search,
            "/fetch": self.cmd_fetch, "/sort": self.cmd_sort, "/moa": self.cmd_moa,
            "/memory": self.cmd_memory, "/remember": self.cmd_remember, "/skills": self.cmd_skills,
            "/skill": self.cmd_skill, "/local": self.cmd_local, "/tokens": self.cmd_tokens,
            "/status": self.cmd_status, "/doctor": self.cmd_doctor, "/update": self.cmd_update,
            "/login": self.cmd_login, "/bots": self.cmd_bots, "/account": self.cmd_account,
            "/lang": self.cmd_lang, "/about": self.cmd_about,
        }.get(cmd)
        if cmd in ("/exit", "/quit"):
            return True
        if not handler:
            print(c(f"  دستور ناشناخته: {cmd} — /help را ببین.", "red"))
            return False
        try:
            handler(args, rest)
        except KeyboardInterrupt:
            print(c("\n  لغو شد.", "gold"))
        except Exception as exc:
            print(c(f"  ❌ خطا: {exc}", "red"))
        return False

    def cmd_help(self, args, rest):
        print(HELP_TEXT)

    def cmd_new(self, args, rest):
        self.session_id = self.rt.store.new_session("cli", "local")
        self.rt.store.kv_set("cli_session", self.session_id)
        print(c(f"  ✨ گفتگوی تازه ساخته شد ({self.session_id}).", "green"))

    def cmd_clear(self, args, rest):
        os.system("cls" if os.name == "nt" else "clear")
        print_banner()

    def cmd_sessions(self, args, rest):
        sessions = self.rt.store.list_sessions(limit=15)
        if not sessions:
            print(c("  هیچ گفتگویی ثبت نشده.", "dim"))
            return
        print(c("  🗂 گفتگوهای اخیر:", "orange", bold=True))
        for s in sessions:
            mark = "▶" if s["id"] == self.session_id else " "
            title = s.get("title") or "(بدون عنوان)"
            when = time.strftime("%m-%d %H:%M", time.localtime(s["updated_at"]))
            print(f"  {mark} {c(s['id'], 'ice')} · {when} · {s['message_count']} پیام · {title[:60]}")

    def cmd_resume(self, args, rest):
        if not args:
            print(c("  استفاده: /resume <session_id>", "dim"))
            return
        sid = args[0]
        sess = self.rt.store.get_session(sid)
        if not sess:
            print(c(f"  گفتگو با شناسه {sid} پیدا نشد.", "red"))
            return
        self.session_id = sid
        self.rt.store.kv_set("cli_session", sid)
        print(c(f"  ↩️ ادامه گفتگو: {sess.get('title') or sid} ({sid})", "green"))

    def cmd_save(self, args, rest):
        rows = self.rt.store.get_messages(self.session_id or "", ascending=True)
        if not rows:
            print(c("  گفتگو خالی است.", "dim"))
            return
        lines = ["# Zuzo Chat Export", ""]
        for r in rows:
            who = {"user": "👤 کاربر", "assistant": "🦊 Zuzo", "summary": "🗜 خلاصه"}.get(r["role"], r["role"])
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created_at"]))
            lines.append(f"## {who} · {ts}")
            if r.get("thinking"):
                lines.append("> 💭 " + r["thinking"].replace("\n", "\n> "))
            lines.append("")
            lines.append(r["content"] or "")
            lines.append("")
        content = "\n".join(lines)
        if args:
            path = Path(args[0]).expanduser()
        else:
            path = self.cfg.home / f"chat-{self.session_id}-{time.strftime('%Y%m%d-%H%M%S')}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(c(f"  💾 ذخیره شد: {path}", "green"))

    def cmd_compact(self, args, rest):
        msg = self.rt.agent.compact_session(self.session_id or "", user_id="local")
        print(c("  " + msg, "green"))

    def _provider_lines(self):
        lines = []
        for p in self.rt.pm.all():
            state = "🟢" if p.enabled else "⚪️"
            key = "رایگان" if p.free else "کلیددار"
            local = " · لوکال" if p.local else ""
            lines.append(f"  {state} {c(p.id, 'ice', bold=True)} — {p.name} · {p.type}/{p.tier} · {key}{local}")
            lines.append(f"      مدل: {p.default_model or '—'} · آدرس: {p.base_url}")
            if p.api_key:
                lines.append(f"      کلید: {'***' if p.type != 'openai' or '127.0.0.1' not in p.base_url else '—'} · اولویت: {p.priority}")
        return lines

    def cmd_providers(self, args, rest):
        print(c("  ⚙️ پرووایدرها:", "orange", bold=True))
        print("\n".join(self._provider_lines()))
        mode = self.cfg.get("routing.mode", "auto")
        if mode == "pinned":
            print(c(f"  📌 مسیریابی دستی: {self.cfg.get('routing.pinned_provider')}/{self.cfg.get('routing.pinned_model')}", "gold"))
        else:
            print(c("  🤖 مسیریابی: هوشمند (بر اساس سختی پیام)", "dim"))

    def cmd_model(self, args, rest):
        if not args or args[0] == "auto":
            self.cfg.set("routing.mode", "auto")
            self.cfg.set("routing.pinned_provider", "", save=False)
            self.cfg.set("routing.pinned_model", "", save=False)
            self.cfg.save()
            print(c("  🤖 مسیریابی هوشمند فعال شد.", "green"))
            return
        target = args[0]
        resolved = self.rt.pm.resolve_target(target)
        if not resolved:
            prov = self.rt.pm.get(target)
            if prov and prov.model_list():
                resolved = (prov, prov.pick_model())
        if not resolved:
            print(c(f"  پرووایدر/مدل «{target}» پیدا نشد. /providers را ببین.", "red"))
            return
        prov, model = resolved
        self.cfg.set("routing.mode", "pinned")
        self.cfg.set("routing.pinned_provider", prov.id, save=False)
        self.cfg.set("routing.pinned_model", model)
        print(c(f"  📌 مدل ثابت شد: {prov.id}/{model}", "green"))

    def cmd_provider(self, args, rest):
        sub = args[0].lower() if args else "list"
        if sub in ("list", "ls"):
            return self.cmd_providers([], "")
        if sub == "test":
            if len(args) < 2:
                print(c("  استفاده: /provider test <id>", "dim"))
                return
            print(c(f"  ⏳ تست {args[1]} ...", "dim"))
            ok, msg = self.rt.pm.test(args[1])
            print(c("  " + ("✅ " if ok else "❌ ") + msg, "green" if ok else "red"))
            return
        if sub in ("remove", "rm", "delete"):
            if len(args) < 2:
                print(c("  استفاده: /provider remove <id>", "dim"))
                return
            if self.rt.pm.remove(args[1]):
                print(c(f"  🗑 پرووایدر {args[1]} حذف شد.", "green"))
            else:
                print(c("  پیدا نشد.", "red"))
            return
        if sub in ("enable", "disable"):
            if len(args) < 2:
                print(c(f"  استفاده: /provider {sub} <id>", "dim"))
                return
            self.rt.pm.set_enabled(args[1], sub == "enable")
            print(c(f"  {args[1]} → {sub}", "green"))
            return
        if sub in ("use", "set"):
            return self.cmd_model(args[1:], rest)
        if sub == "add":
            return self._add_provider_wizard()
        print(c("  زیردستورها: list | add | test <id> | remove <id> | use <id[/model]> | enable/disable <id>", "dim"))

    def _ask(self, prompt: str) -> str:
        return input(c("  " + prompt, "ice"))

    def _add_provider_wizard(self) -> None:
        print(c("  ➕ افزودن پرووایدر کاستوم (هر سرویس سازگار با OpenAI / Anthropic / Ollama)", "orange", bold=True))
        name = self._ask("نام نمایشی (مثلاً Groq من): ").strip()
        if not name:
            print(c("  لغو شد.", "dim"))
            return
        base = self._ask("آدرس Base URL (مثلاً https://api.groq.com/openai/v1 یا http://127.0.0.1:11434): ").strip()
        key = self._ask("کلید API (برای سرویس رایگان/بدون کلید فقط Enter): ").strip()
        model = self._ask("نام مدل (مثلاً llama-3.3-70b-versatile): ").strip()
        ptype = self._ask("نوع [openai/ollama/anthropic/pollinations] (Enter = تشخیص خودکار): ").strip()
        try:
            prov = self.rt.pm.add(name=name, base_url=base, model=model, api_key=key, type=ptype)
        except ValueError as exc:
            print(c(f"  ❌ {exc}", "red"))
            return
        print(c(f"  ✅ پرووایدر «{prov.id}» ساخته شد. در حال تست اتصال...", "green"))
        ok, msg = self.rt.pm.test(prov.id)
        print(c("  " + ("✅ " if ok else "⚠️ ") + msg, "green" if ok else "gold"))

    def cmd_think(self, args, rest):
        cur = self.cfg.get("thinking", "auto")
        if not args:
            print(c(f"  🧠 حالت تفکر: {cur} (auto = خودکار برای پیام‌های سخت)", "ice"))
            return
        val = args[0].lower()
        if val not in ("auto", "on", "off"):
            print(c("  گزینه‌ها: auto | on | off", "dim"))
            return
        self.cfg.set("thinking", val)
        print(c(f"  🧠 حالت تفکر → {val}", "green"))

    def cmd_mode(self, args, rest):
        cur = self.cfg.get("agent.mode", "build")
        if not args:
            print(c(f"  🛠 حالت اجرا: {cur} (build = تغییر و اجرا · plan = فقط خواندن و برنامه‌ریزی)", "ice"))
            return
        val = args[0].lower()
        if val not in ("build", "plan"):
            print(c("  گزینه‌ها: build | plan", "dim"))
            return
        self.cfg.set("agent.mode", val)
        print(c(f"  🛠 حالت اجرا → {val}", "green"))

    def cmd_approval(self, args, rest):
        cur = self.cfg.get("agent.approval", "smart")
        if not args:
            print(c(f"  🔐 سطح تأیید: {cur} (smart = فقط دستورهای پرخطر · always = همه · yolo = بدون تأیید)", "ice"))
            return
        val = args[0].lower()
        if val not in ("smart", "always", "yolo"):
            print(c("  گزینه‌ها: smart | always | yolo", "dim"))
            return
        self.cfg.set("agent.approval", val)
        print(c(f"  🔐 سطح تأیید → {val}", "green"))

    def cmd_yolo(self, args, rest):
        cur = self.cfg.get("agent.approval", "smart")
        new = "smart" if cur == "yolo" else "yolo"
        self.cfg.set("agent.approval", new)
        print(c(f"  🔐 سطح تأیید → {new}" + (" (احتیاط: دستورها بدون تأیید اجرا می‌شوند)" if new == "yolo" else ""), "gold"))

    def cmd_plan(self, args, rest):
        if not rest:
            print(c("  استفاده: /plan <هدف یا پروژه>", "dim"))
            return
        prompt = (
            "برای این هدف یک برنامه عملیاتی دقیق و قابل اجرا بنویس، آن را با ابزار task_create ثبت کن "
            "(گام‌های مشخص و کوتاه) و در پایان خلاصه‌ای از نقشه و ترتیب انجام کارها بده:\n" + rest
        )
        try:
            res = run_agent_stream(self.rt, self.session_id, prompt)
            print(footer(res))
        except Exception as exc:
            print(c(f"  ❌ {exc}", "red"))

    def cmd_tasks(self, args, rest):
        print(c("  " + t_task_list(self._ctx()), "white"))

    def cmd_task(self, args, rest):
        sub = args[0].lower() if args else "list"
        if sub in ("list", "ls"):
            return self.cmd_tasks([], "")
        if sub == "done" and len(args) >= 2:
            tid = int(args[1])
            step = int(args[2]) if len(args) > 2 else -1
            ctx = self._ctx()
            if step >= 0:
                print(c("  " + t_task_update(ctx, task_id=tid, step_index=step - 1, step_done=True), "green"))
            else:
                print(c("  " + t_task_update(ctx, task_id=tid, status="done"), "green"))
            return
        if sub in ("del", "delete", "rm") and len(args) >= 2:
            ok = self.rt.store.delete_task(int(args[1]))
            print(c("  🗑 حذف شد." if ok else "  پیدا نشد.", "green" if ok else "red"))
            return
        print(c("  استفاده: /task done <id> [شماره گام] | /task del <id>", "dim"))

    def cmd_search(self, args, rest):
        if not rest:
            print(c("  استفاده: /search <پرسش>", "dim"))
            print(c("  موتورها: " + engine_list_text().replace("\n", " · "), "dim"))
            return
        started = time.time()
        engines = self.cfg.get("search.engines", ["duckduckgo", "wikipedia", "mojeek"])
        resp = web_search(rest, engines=engines, max_results=int(self.cfg.get("search.max_results", 8) or 8), timeout=float(self.cfg.get("search.timeout", 10) or 10))
        print(render_markdown(format_results(resp)))
        print(c(f"  ⏱ {time.time() - started:.1f}s · موتورهای پاسخ‌دهنده: {', '.join(resp.engines_used) or '—'}", "dim"))

    def cmd_fetch(self, args, rest):
        if not rest:
            print(c("  استفاده: /fetch <url>", "dim"))
            return
        page = fetch_url(rest, max_chars=3500)
        print(c(f"  📄 {page['title']}", "orange", bold=True))
        print(c(f"  🔗 {page['url']}", "ice"))
        print(render_markdown(page["text"]))

    def cmd_sort(self, args, rest):
        if not rest or rest in ("engines", "list", "?"):
            print(c("  🔀 موتورهای مرتب‌سازی Zuzo:", "orange", bold=True))
            print(engine_menu())
            print(c("\n  استفاده: /sort <موتور> | <متن چندخطی یا با \\n>", "dim"))
            print(c("  مثال: /sort alphabetical | موز، سیب، پرتقال", "dim"))
            return
        if "|" not in rest:
            print(c("  فرمت: /sort <موتور> | <متن>", "gold"))
            return
        engine, text = rest.split("|", 1)
        engine = engine.strip().lower()
        text = text.strip().replace("\\n", "\n")
        if engine not in ENGINES:
            print(c(f"  موتور ناشناخته «{engine}». موتورها: {', '.join(ENGINES)}", "red"))
            return
        query = ""
        if engine in ("relevance", "semantic", "summarize") and "|" in text:
            text, query = text.split("|", 1)
            query = query.strip()
        out = sort_text(text, engine=engine, query=query)
        print(c(f"  🔀 نتیجه ({ENGINES[engine]['title']}):", "orange", bold=True))
        print(render_markdown(out))

    def cmd_moa(self, args, rest):
        if not rest:
            print(c("  استفاده: /moa <متن>", "dim"))
            return
        try:
            started = time.time()
            if self.session_id is None:
                self.session_id = self.rt.store.new_session("cli", "local")
            res = self.rt.agent.mix_of_agents(
                rest, user_id="local", platform="cli", session_id=self.session_id,
                on_event=lambda e: print(c("  " + e.get("text", ""), "gold")) if e.get("type") == "status" else None,
            )
            print()
            print(render_markdown(res.text))
            print(footer(res))
        except Exception as exc:
            print(c(f"  ❌ {exc}", "red"))

    def cmd_memory(self, args, rest):
        sub = args[0].lower() if args else "list"
        if sub == "list":
            items = self.rt.store.list_memory("local")
            if not items:
                print(c("  🧠 حافظه خالی است. با /remember یا /memory add کلید مقدار چیزی ذخیره کن.", "dim"))
                return
            print(c("  🧠 حافظه بلندمدت:", "orange", bold=True))
            for m in items:
                print(f"  • {c(m['key'], 'ice')}: {m['value']}")
            return
        if sub == "add" and len(args) >= 3:
            key = args[1]
            value = rest.split(None, 2)[2] if len(rest.split(None, 2)) > 2 else " ".join(args[2:])
            self.rt.store.set_memory("local", key, value, "manual")
            print(c(f"  🧠 ذخیره شد: {key}", "green"))
            return
        if sub in ("del", "delete", "rm") and len(args) >= 2:
            ok = self.rt.store.delete_memory("local", args[1])
            print(c("  حذف شد." if ok else "  پیدا نشد.", "green" if ok else "red"))
            return
        print(c("  استفاده: /memory [list|add <کلید> <مقدار>|del <کلید>]", "dim"))

    def cmd_remember(self, args, rest):
        if not rest:
            print(c("  استفاده: /remember <چیزی که باید یادم بماند>", "dim"))
            return
        key = rest[:48]
        self.rt.store.set_memory("local", key, rest, "manual")
        print(c("  🧠 به حافظه بلندمدت سپرده شد.", "green"))

    def cmd_skills(self, args, rest):
        if rest:
            matched = self.rt.skills.match(rest, user_id="local", limit=6)
            if not matched:
                print(c("  مهارتی پیدا نشد.", "dim"))
                return
            print("\n".join(f"  🧩 {s.id} — {s.title} · {s.description}" for s in matched))
            return
        skills = self.rt.skills.all_skills("local")
        print(c(f"  🧩 مهارت‌های Zuzo ({len(skills)}):", "orange", bold=True))
        for s in skills:
            tag = {"builtin": "", "learned": " [آموخته‌شده]", "file": " [فایل]"}.get(s.source, "")
            print(f"  • {c(s.id, 'ice')}: {s.title}{tag} — {s.description}")

    def cmd_skill(self, args, rest):
        if not args:
            return self.cmd_skills([], "")
        skill = self.rt.skills.get(args[0], user_id="local")
        if not skill:
            print(c("  مهارت پیدا نشد.", "red"))
            return
        print(c(f"  🧩 {skill.title}", "orange", bold=True))
        print(c(f"  🎯 {skill.when}", "dim"))
        print(render_markdown(skill.body))

    def cmd_local(self, args, rest):
        sub = args[0].lower() if args else "status"
        lm = self.rt.local_models
        if sub in ("status", "list", "ls"):
            print(lm.format_status())
            return
        if sub == "detect":
            found = lm.detect_and_enable()
            if not found:
                print(c("  سرور مدل لوکالی پیدا نشد.", "gold"))
            else:
                for f in found:
                    print(c(f"  ✅ {f['provider']}: {', '.join(f['models'][:6])}", "green"))
            return
        if sub == "pull" or sub == "install":
            if len(args) < 2:
                print(c("  استفاده: /local pull <نام مدل>  مثال: /local pull qwen2.5:3b", "dim"))
                return
            self._pull_model(args[1], lm)
            return
        if sub in ("rm", "remove", "delete"):
            if len(args) < 2:
                print(c("  استفاده: /local rm <نام مدل>", "dim"))
                return
            try:
                lm.delete(args[1])
                print(c(f"  🗑 مدل حذف شد: {args[1]}", "green"))
            except LocalModelError as exc:
                print(c(f"  ❌ {exc}", "red"))
            return
        print(c("  زیردستورها: status | detect | pull <model> | rm <model>", "dim"))
        print(c("  نصب Ollama (در صورت نبود): curl -fsSL https://ollama.com/install.sh | sh", "dim"))

    def _pull_model(self, name: str, lm) -> None:
        print(c(f"  ⏳ دریافت مدل {name} از Ollama ...", "ice"))
        last = {"t": 0.0, "status": ""}

        def progress(evt):
            now = time.time()
            if now - last["t"] < 1.0 and evt.get("percent") is None:
                return
            last["t"] = now
            if evt.get("percent") is not None:
                bar_len = 24
                filled = int(bar_len * evt["percent"] / 100)
                bar = "█" * filled + "░" * (bar_len - filled)
                print(c(f"\r  {evt.get('status', '')}: [{bar}] {evt['percent']}%   ", "ice"), end="", flush=True)
            else:
                status = evt.get("status", "")
                if status and status != last["status"]:
                    last["status"] = status
                    print(c(f"\r  {status}                                   ", "dim"), end="", flush=True)

        try:
            result = lm.pull(name, progress_cb=progress)
            print(c(f"\n  ✅ مدل {name} نصب شد ({result}). حالا می‌تونی با /model ollama/{name} انتخابش کنی.", "green"))
            prov = self.rt.pm.get("ollama")
            if prov and not prov.default_model:
                self.rt.pm.update("ollama", default_model=name)
        except LocalModelError as exc:
            print(c(f"\n  ❌ {exc}", "red"))

    def cmd_tokens(self, args, rest):
        s24 = self.rt.store.usage_summary("local", hours=24)
        s7 = self.rt.store.usage_summary("local", hours=24 * 7)
        cap = int(self.cfg.get("tokens.daily_cap", 0) or 0)
        print(c("  📊 مصرف توکن:", "orange", bold=True))
        print(f"  ۲۴ ساعت: {c(fmt_tokens(s24['total_tokens']), 'gold', bold=True)} توکن در {s24['calls']} فراخوانی (ورودی {fmt_tokens(s24['prompt_tokens'])} · خروجی {fmt_tokens(s24['completion_tokens'])} · تفکر {fmt_tokens(s24['reasoning_tokens'])})")
        print(f"  ۷ روز: {fmt_tokens(s7['total_tokens'])} توکن · همه زمان‌ها: {fmt_tokens(s24['all_time_tokens'])} توکن")
        print(f"  سقف ۲۴ ساعته: {f'{cap:,}' if cap else 'بدون محدودیت'} · وضعیت: {'🔴 پر' if cap and s24['total_tokens'] >= cap else '🟢'} (غیرفعال)" if not cap else f"  سقف ۲۴ ساعته: {cap:,} · وضعیت: {'🔴 پر' if s24['total_tokens'] >= cap else '🟢'}")
        if s24["by_provider"]:
            print(c("  به تفکیک پرووایدر (۲۴ ساعت):", "dim"))
            for row in s24["by_provider"]:
                print(f"   • {row['provider']}/{row['model']} — {fmt_tokens(row['total'] or 0)} توکن ({row['calls']} فراخوانی)")

    def cmd_status(self, args, rest):
        enabled = [p for p in self.rt.pm.enabled()]
        mode = self.cfg.get("routing.mode", "auto")
        print(c("  🦊 وضعیت Zuzo", "orange", bold=True))
        print(f"  نسخه: {__version__} · پوشه داده: {self.cfg.home}")
        print(f"  پوشه کاری: {self.cfg.workspace}")
        print(f"  پرووایدرهای فعال: {', '.join(p.id for p in enabled) or '—'}")
        print(f"  مسیریابی: {'دستی → ' + str(self.cfg.get('routing.pinned_provider')) + '/' + str(self.cfg.get('routing.pinned_model')) if mode == 'pinned' else 'هوشمند'}")
        print(f"  تفکر: {self.cfg.get('thinking')} · حالت: {self.cfg.get('agent.mode')} · تأیید: {self.cfg.get('agent.approval')}")
        s = self.rt.store.usage_summary("local", hours=24)
        print(f"  مصرف ۲۴ ساعت: {fmt_tokens(s['total_tokens'])} توکن · کارهای باز: {len(self.rt.store.list_tasks('local', status='open'))} · حافظه: {len(self.rt.store.list_memory('local'))} مورد")
        print(f"  بات تلگرام: {'متصل' if self.cfg.get('bots.telegram.token') else 'متصل نیست'} · بات بله: {'متصل' if self.cfg.get('bots.bale.token') else 'متصل نیست'}")
        print(f"  گفتگوی فعلی: {self.session_id}")

    def cmd_doctor(self, args, rest):
        print(c("  🩺 بررسی سلامت Zuzo", "orange", bold=True))
        print(c(f"  ✅ Python {sys.version.split()[0]} · پوشه داده: {self.cfg.home}", "green"))
        try:
            self.cfg.home.mkdir(parents=True, exist_ok=True)
            test = self.cfg.home / ".write_test"
            test.write_text("ok")
            test.unlink()
            print(c("  ✅ نوشتن در پوشه داده ممکن است", "green"))
        except Exception as exc:
            print(c(f"  ❌ نوشتن در پوشه داده ممکن نیست: {exc}", "red"))
        count = len(self.rt.store.list_sessions(limit=1000))
        print(c(f"  ✅ پایگاه داده SQLite سالم است ({count} گفتگو)", "green"))
        enabled = self.rt.pm.enabled()
        if not enabled:
            print(c("  ❌ هیچ پرووایدر فعالی نیست — /provider add", "red"))
        for p in enabled:
            ok, msg = self.rt.pm.test(p.id, timeout=12)
            print(c(f"  {'✅' if ok else '⚠️'} {p.id}: {msg}", "green" if ok else "gold"))
        for name, title in (("telegram", "تلگرام"), ("bale", "بله")):
            b = self.cfg.get(f"bots.{name}", {}) or {}
            if b.get("token"):
                print(c(f"  {'✅' if b.get('enabled') else '⚪️'} بات {title}: توکن ثبت شده" + ("" if b.get("enabled") else " (غیرفعال)"), "green"))
            else:
                print(c(f"  ⚪️ بات {title}: تنظیم نشده (اختیاری — /login {name})", "dim"))
        lm = self.rt.local_models.status(timeout=1.2)
        if lm["ollama_running"]:
            print(c(f"  ✅ Ollama در حال اجرا — {len(lm['models'])} مدل لوکال", "green"))
        else:
            print(c("  ⚪️ Ollama در دسترس نیست (اختیاری — /local)", "dim"))
        if self.rt.updater.is_git_repo():
            print(c(f"  ✅ مخزن گیت — کامیت فعلی: {self.rt.updater.current_commit() or '?'}", "green"))
            dirty = self.rt.updater._dirty_files()
            if dirty:
                print(c(f"  ⚠️ تغییرات محلی ذخیره‌نشده: {', '.join(dirty[:5])}", "gold"))
        else:
            print(c("  ⚪️ نصب از گیت‌کلون نیست؛ بروزرسانی خودکار Git غیرفعال است", "dim"))

    def cmd_update(self, args, rest):
        sub = args[0].lower() if args else "check"
        if sub == "apply":
            print(c("  ⏳ بروزرسانی از GitHub ...", "ice"))
            res = self.rt.updater.apply()
            print(c("  " + res.get("message", ""), "green" if res.get("applied") else ("gold" if res.get("available") is False else "red")))
            for line in (res.get("commits") or [])[:8]:
                print(c("   • " + line, "dim"))
            return
        res = self.rt.updater.check()
        print(c("  " + res.get("message", ""), "green" if res.get("ok") else "red"))
        if res.get("commits"):
            print(c("  تغییرات جدید:", "dim"))
            for line in res["commits"][:8]:
                print(c("   • " + line, "dim"))
        if res.get("available"):
            print(c("  برای اعمال: /update apply", "ice"))

    def cmd_login(self, args, rest):
        if args:
            which = args[0].lower()
        else:
            print(c("  🔐 اتصال حساب — کدام مورد؟", "orange", bold=True))
            print("   1) بات تلگرام (توکن BotFather)")
            print("   2) بات بله (توکن BotFather بله)")
            print("   3) اکانت شخصی تلگرام (api_id / api_hash / کد ورود)")
            print("   4) ارسال پیام بله (سرویس سفیر)")
            choice = input(c("  شماره را بزن (Enter = لغو): ", "ice")).strip()
            which = {"1": "telegram", "2": "bale", "3": "telegram-user", "4": "bale-safir"}.get(choice, "")
        if which in ("telegram", "bale"):
            wizard = BotLoginWizard(which, self.cfg)
        elif which in ("telegram-user", "tg-user", "telegram_user"):
            wizard = TelegramUserWizard(self.cfg)
        elif which in ("bale-safir", "bale_safir", "safir"):
            wizard = BaleSafirWizard(self.cfg)
        else:
            print(c("  گزینه نامعتبر است.", "dim"))
            return
        text = wizard.first_prompt()
        while not wizard.done:
            print(c("  ─────────────────────────────", "dim"))
            print(c("  " + text.replace("\n", "\n  "), "white"))
            try:
                answer = input(c("  › ", "orange", bold=True)).strip()
            except (EOFError, KeyboardInterrupt):
                print(c("\n  لغو شد.", "gold"))
                return
            if answer.lower() in ("/cancel", "cancel", "لغو"):
                print(c("  لغو شد.", "gold"))
                return
            text = wizard.submit(answer)
        print(c("  ─────────────────────────────", "dim"))
        print(c("  " + text.replace("\n", "\n  "), "green"))

    def cmd_bots(self, args, rest):
        print(c("  🤖 بات‌های Zuzo", "orange", bold=True))
        for name, title in (("telegram", "تلگرام"), ("bale", "بله")):
            b = self.cfg.get(f"bots.{name}", {}) or {}
            state = "🟢 فعال" if b.get("enabled") and b.get("token") else ("⚪️ خاموش" if b.get("token") else "🔴 متصل نیست")
            owners = ", ".join(str(x) for x in (b.get("owner_ids") or [])) or "ثبت‌نشده"
            print(f"  {title}: {state} · مالکان: {owners} · گروه‌ها: {'مجاز' if b.get('allow_groups') else 'غیرفعال'}")
        print(c("\n  راه‌اندازی: ./zuzo serve  (همه بات‌های متصل)  ·  ./zuzo bot telegram  ·  ./zuzo bot bale", "dim"))
        print(c("  اتصال: /login telegram یا /login bale", "dim"))

    def cmd_account(self, args, rest):
        sub = args[0].lower() if args else "status"
        if sub == "status":
            for s in self.rt.accounts.all_status():
                icon = "🟢" if s["logged_in"] else "⚪️"
                kind = {"bot": "بات", "user": "اکانت شخصی", "safir": "سرویس بله"}.get(s.get("kind"), "")
                print(f"  {icon} {s['platform']} · {kind} · {s['detail']}")
            return
        if sub == "chats":
            try:
                chats = self.rt.accounts.list_chats("telegram", limit=12)
                for ch in chats:
                    print(f"  • {ch['name']} · id={ch['id']}" + (f" · @{ch['username']}" if ch.get("username") else ""))
            except Exception as exc:
                print(c(f"  ❌ {exc}", "red"))
            return
        if sub == "send" and len(args) >= 4:
            platform, target = args[1], args[2]
            text = rest.split(None, 3)[3] if len(rest.split(None, 3)) > 3 else ""
            try:
                print(c("  " + self.rt.accounts.send(platform, target, text), "green"))
            except Exception as exc:
                print(c(f"  ❌ {exc}", "red"))
            return
        print(c("  استفاده: /account status | chats | send <telegram|bale> <مقصد> <متن>", "dim"))

    def cmd_lang(self, args, rest):
        if not args:
            print(c(f"  🌐 زبان: {self.cfg.get('language')}", "ice"))
            return
        val = args[0].lower()
        if val not in ("fa", "en"):
            print(c("  گزینه‌ها: fa | en", "dim"))
            return
        self.cfg.set("language", val)
        print(c(f"  🌐 زبان → {val}", "green"))

    def cmd_about(self, args, rest):
        print(banner())
        print(c("  Zuzo — ایجنت هوش مصنوعی سروری با شخصیت روباه سفید", "white"))
        print(c("  چت ترمینال · بات تلگرام · بات بله · مدل لوکال · جستجوی چندموتوره · برنامه‌ریزی · حافظه و مهارت", "dim"))
