"""Shared bot runtime for Telegram and Bale: commands, menus, wizards, agent chat."""
from __future__ import annotations

import html
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from .. import __version__
from ..accounts import (
    AccountError, BaleSafirWizard, BotLoginWizard, LoginWizard, TelegramUserWizard,
)
from ..agent import AgentError, TokenLimitError
from ..http import html_escape
from ..local_models import LocalModelError
from ..search import format_results, web_search
from ..sorting import ENGINES, engine_menu, sort_text
from ..tokens import fmt_tokens
from ..ui import mask_secret
from .api import BotAPI, BotAPIError, split_text, _strip_html
from . import menus


@dataclass
class WizardState:
    kind: str
    data: dict = field(default_factory=dict)
    obj: Any = None
    engine: str = "default"


@dataclass
class PendingApproval:
    event: threading.Event
    value: bool = False


class BotApp:
    def __init__(self, rt, platform: str, api: BotAPI):
        self.rt = rt
        self.cfg = rt.cfg
        self.platform = platform
        self.api = api
        self.wizards: dict[int, WizardState] = {}
        self.pending: dict[str, PendingApproval] = {}
        self.pending_sort: dict[int, str] = {}
        self.last_prompt: dict[int, str] = {}
        self._locks: dict[int, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._pending_guard = threading.Lock()
        self.bot_username = ""
        self.bot_id: Optional[int] = None
        self._running = True

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        try:
            me = self.api.get_me()
            self.bot_username = str(me.get("username") or "")
            self.bot_id = me.get("id")
        except Exception as exc:
            print(f"[zuzo:{self.platform}] getMe failed: {exc}")
        try:
            self.api.set_my_commands(menus.BOT_COMMANDS)
        except Exception:
            pass

    def stop(self) -> None:
        self._running = False

    def run_forever(self) -> None:
        self.start()
        offset: Optional[int] = None
        backoff = 2.0
        icon = "✈️" if self.platform == "telegram" else "💬"
        print(f"{icon} Zuzo {self.platform} bot started" + (f" (@{self.bot_username})" if self.bot_username else ""))
        while self._running:
            try:
                updates = self.api.get_updates(offset=offset, timeout=25)
                backoff = 2.0
                for upd in updates:
                    upd_id = upd.get("update_id")
                    if upd_id is not None:
                        offset = int(upd_id) + 1
                    try:
                        self.handle_update(upd)
                    except Exception as exc:
                        print(f"[zuzo:{self.platform}] update error: {exc}")
            except KeyboardInterrupt:
                break
            except BotAPIError as exc:
                if "conflict" in (exc.message or "").lower():
                    print(f"[zuzo:{self.platform}] getUpdates conflict: {exc.message}")
                    time.sleep(8)
                else:
                    print(f"[zuzo:{self.platform}] getUpdates error: {exc.message}")
                    time.sleep(backoff)
                    backoff = min(30.0, backoff * 1.6)
            except Exception as exc:
                print(f"[zuzo:{self.platform}] loop error: {exc}")
                time.sleep(backoff)
                backoff = min(30.0, backoff * 1.6)

    # --------------------------------------------------------------- update
    def handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            return self._handle_callback(update["callback_query"])
        msg = update.get("message") or update.get("edited_message")
        if not msg:
            return
        self._handle_message(msg)

    # ---------------------------------------------------------------- auth
    def _owner_ids(self) -> list[int]:
        try:
            return [int(x) for x in (self.cfg.get(f"bots.{self.platform}.owner_ids", []) or [])]
        except Exception:
            return []

    def _is_mentioned(self, msg: dict, text: str) -> bool:
        if self.bot_username and f"@{self.bot_username.lower()}" in (text or "").lower():
            return True
        reply = msg.get("reply_to_message") or {}
        from_user = reply.get("from") or {}
        if self.bot_id is not None and from_user.get("id") == self.bot_id:
            return True
        return False

    def _authorize(self, chat: dict, user: dict, msg: Optional[dict] = None, text: str = "") -> bool:
        uid = user.get("id")
        if uid is None:
            return False
        uid = int(uid)
        chat_type = chat.get("type", "private")
        owners = self._owner_ids()
        if chat_type != "private":
            if not self.cfg.get(f"bots.{self.platform}.allow_groups", False):
                return False
            if owners and uid not in owners:
                return False
            if msg is not None and not self._is_mentioned(msg, text):
                return False
            return True
        if not owners:
            self.cfg.set(f"bots.{self.platform}.owner_ids", [uid])
            try:
                self.api.send_message(
                    chat["id"],
                    "👑 <b>شما به‌عنوان مالک این بات ثبت شدید.</b>\n"
                    "از این پس فقط شما (و شناسه‌هایی که در تنظیمات اضافه کنی) می‌توانید با Zuzo کار کنید.",
                    parse_mode="HTML",
                )
            except Exception:
                pass
            return True
        if uid in owners:
            return True
        try:
            self.api.send_message(
                chat["id"],
                f"⛔️ این بات خصوصی است.\nشناسه شما: <code>{uid}</code>\n"
                "برای دسترسی، مالک بات باید این شناسه را به لیست مالکان اضافه کند.",
                parse_mode="HTML",
            )
        except Exception:
            pass
        return False

    # ------------------------------------------------------------- message
    def _handle_message(self, msg: dict) -> None:
        chat = msg.get("chat") or {}
        user = msg.get("from") or {}
        if user.get("is_bot"):
            return
        chat_id = chat.get("id")
        if chat_id is None:
            return
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not self._authorize(chat, user, msg, text):
            return
        if not text:
            self._send(chat_id, "🦊 فعلاً فقط پیام متنی پشتیبانی می‌شود. متن یا دستور /help را بفرست.")
            return

        # Persistent reply keyboard buttons (always work; cancel any running wizard)
        if text in menus.MENU_BUTTONS:
            self.wizards.pop(chat_id, None)
            return self._handle_menu_button(chat_id, user, menus.MENU_BUTTONS[text])

        wiz = self.wizards.get(chat_id)
        if wiz and not text.startswith("/"):
            if wiz.kind == "provider_add_type":
                return self._send(chat_id, menus.wizard_prompt("provider_add_type") + "\nلطفاً یکی از دکمه‌ها را انتخاب کن.", menus.provider_type_keyboard())
            return self._continue_wizard(chat_id, user, text)

        if text.startswith("/"):
            return self._handle_command(chat_id, user, msg, text)

        # Clean @mention in groups
        if self.bot_username:
            text = re.sub(rf"@{re.escape(self.bot_username)}\b", "", text, flags=re.I).strip()
        if not text:
            return self._send(chat_id, "🦊 بله؟ پیامت را بنویس.")
        return self._spawn_chat(chat_id, user, text)

    def _handle_menu_button(self, chat_id: int, user: dict, action: str) -> None:
        mapping = {
            "HOME_NEW": "/new", "HOME_THINK": "/think", "HOME_SEARCH": "/search",
            "HOME_PLAN": "__plan__", "HOME_TASKS": "/tasks", "HOME_PROVIDERS": "/providers",
            "HOME_MODELS": "/local", "HOME_SKILLS": "/skills", "HOME_MEMORY": "/memory",
            "HOME_MOA": "/moa", "HOME_ACCOUNT": "/login", "HOME_STATUS": "/status",
            "HOME_UPDATE": "__update__", "HOME_SETTINGS": "/settings", "HOME_HELP": "/help",
        }
        cmd = mapping.get(action)
        if cmd == "__plan__":
            self.wizards[chat_id] = WizardState("task_new")
            return self._send(chat_id, menus.wizard_prompt("task_new"))
        if cmd == "__update__":
            return self._spawn_update_check(chat_id)
        if cmd:
            self._dispatch_command(chat_id, user, None, cmd, "")

    # ------------------------------------------------------------- commands
    def _handle_command(self, chat_id: int, user: dict, msg: dict, text: str) -> None:
        parts = text.split()
        cmd = parts[0].split("@")[0].lower()
        rest = text[len(parts[0]):].strip()
        if cmd in ("/cancel", "/stop"):
            if self.wizards.pop(chat_id, None):
                return self._send(chat_id, "✖️ عملیات فعلی لغو شد.", menus.ikb([menus.back_row()]))
            return self._send(chat_id, "عملیاتی برای لغو وجود ندارد.", menus.ikb([menus.back_row()]))
        self._dispatch_command(chat_id, user, msg, cmd, rest)

    def _dispatch_command(self, chat_id: int, user: dict, msg: Optional[dict], cmd: str, rest: str) -> None:
        user_id = int(user.get("id", 0))
        name = user.get("first_name") or ""
        if cmd in ("/start", "/menu"):
            self._send(chat_id, menus.welcome_text(name), menus.reply_menu())
            self._send(chat_id, "👇 <b>منوی سریع Zuzo</b>", menus.home_keyboard())
            return
        if cmd == "/help":
            self._send(chat_id, menus.help_text(), menus.reply_menu())
            return
        if cmd in ("/id", "/whoami"):
            self._send(chat_id, f"🆔 شناسه کاربر: <code>{user_id}</code>\n💬 شناسه گفتگو: <code>{chat_id}</code>\n🤖 نام بات: @{html_escape(self.bot_username or '—')}")
            return
        if cmd in ("/new", "/newchat", "/reset"):
            sid = self.rt.store.new_session(self.platform, str(user_id))
            self.rt.store.kv_set(self._session_key(chat_id), sid)
            self._send(chat_id, "✨ <b>گفتگوی تازه ساخته شد.</b>\nحافظه بلندمدت و کارها حفظ می‌شوند. پیامت را بفرست.", menus.ikb([menus.back_row()]))
            return
        if cmd == "/providers" or cmd == "/provider":
            if rest:
                return self._provider_command(chat_id, rest)
            return self._send(chat_id, menus.providers_text(self.rt.pm, self.cfg), menus.providers_keyboard(self.rt.pm, self.cfg))
        if cmd == "/model" or cmd == "/models":
            if rest:
                if rest.strip().lower() == "auto":
                    self.cfg.set("routing.mode", "auto")
                    return self._send(chat_id, "🤖 مسیریابی هوشمند فعال شد.", menus.models_keyboard(self.rt.pm, self.cfg))
                resolved = self.rt.pm.resolve_target(rest.strip()) or (lambda p: (p, p.pick_model()) if p else None)(self.rt.pm.get(rest.strip()))
                if not resolved:
                    return self._send(chat_id, f"❌ پرووایدر یا مدل «{html_escape(rest)}» پیدا نشد.")
                prov, model = resolved
                self.cfg.set("routing.mode", "pinned")
                self.cfg.set("routing.pinned_provider", prov.id, save=False)
                self.cfg.set("routing.pinned_model", model)
                return self._send(chat_id, f"📌 مدل ثابت شد: <code>{html_escape(prov.id)}/{html_escape(model)}</code>", menus.models_keyboard(self.rt.pm, self.cfg))
            return self._send(chat_id, menus.models_text(self.rt.pm, self.cfg), menus.models_keyboard(self.rt.pm, self.cfg))
        if cmd == "/think":
            if rest.lower() in ("auto", "on", "off"):
                self.cfg.set("thinking", rest.lower())
                label = menus.THINK_LABEL[rest.lower()]
                return self._send(chat_id, f"🧠 حالت تفکر: <b>{label}</b>", menus.think_keyboard(self.cfg))
            return self._send(chat_id, menus.think_text(self.cfg), menus.think_keyboard(self.cfg))
        if cmd == "/mode":
            if rest.lower() in ("build", "plan"):
                self.cfg.set("agent.mode", rest.lower())
                return self._send(chat_id, f"🛠 حالت اجرا: <b>{menus.MODE_LABEL[rest.lower()]}</b>", menus.settings_keyboard(self.cfg))
            return self._send(chat_id, menus.settings_text(self.cfg), menus.settings_keyboard(self.cfg))
        if cmd == "/settings":
            return self._send(chat_id, menus.settings_text(self.cfg), menus.settings_keyboard(self.cfg))
        if cmd in ("/approval", "/yolo"):
            if cmd == "/yolo" and not rest:
                cur = self.cfg.get("agent.approval", "smart")
                val = "smart" if cur == "yolo" else "yolo"
            else:
                val = rest.lower()
            if val not in ("smart", "always", "yolo"):
                return self._send(chat_id, "🔐 سطح تأیید: smart | always | yolo\nمثال: /approval smart")
            self.cfg.set("agent.approval", val)
            return self._send(chat_id, f"🔐 سطح تأیید: <b>{menus.APPROVAL_LABEL[val]}</b>", menus.settings_keyboard(self.cfg))
        if cmd == "/plan":
            if not rest:
                self.wizards[chat_id] = WizardState("task_new")
                return self._send(chat_id, menus.wizard_prompt("task_new"))
            return self._spawn_chat(chat_id, user, rest, plan_task=True)
        if cmd in ("/tasks", "/task"):
            return self._tasks_command(chat_id, cmd, rest)
        if cmd == "/search":
            if rest:
                return self._spawn_search(chat_id, rest, "default")
            return self._send(chat_id, menus.search_engines_text(), menus.search_engines_keyboard())
        if cmd == "/sort":
            if rest and "|" in rest:
                engine, text = rest.split("|", 1)
                return self._do_sort(chat_id, engine.strip().lower(), text.strip())
            if rest and rest.strip() in ENGINES:
                self.pending_sort[chat_id] = rest  # unlikely; show engines
            return self._send(chat_id, menus.sort_engines_text(), menus.sort_engine_keyboard())
        if cmd == "/memory":
            return self._send(chat_id, menus.memory_text(self.rt.store.list_memory(str(user_id))), menus.memory_keyboard())
        if cmd == "/remember":
            if not rest:
                return self._send(chat_id, "💾 بنویس: /remember متن موردنظر")
            key = rest[:45]
            self.rt.store.set_memory(str(user_id), key, rest, "manual")
            return self._send(chat_id, "🧠 <b>در حافظه بلندمدت ذخیره شد.</b>\nاز این به بعد در پاسخ‌ها به خاطر می‌آورم.", menus.memory_keyboard())
        if cmd == "/forget":
            if not rest:
                return self._send(chat_id, "🗑 بنویس: /forget کلید حافظه")
            ok = self.rt.store.delete_memory(str(user_id), rest.strip())
            return self._send(chat_id, "🗑 حذف شد." if ok else "چیزی با این کلید پیدا نشد.", menus.memory_keyboard())
        if cmd == "/skills":
            return self._send(chat_id, menus.skills_text(self.rt.skills.all_skills(str(user_id))), menus.skills_keyboard(self.rt.skills.all_skills(str(user_id))))
        if cmd == "/local":
            return self._send_local(chat_id)
        if cmd == "/moa":
            if rest:
                return self._spawn_moa(chat_id, user, rest)
            self.wizards[chat_id] = WizardState("moa")
            return self._send(chat_id, menus.wizard_prompt("moa"))
        if cmd == "/status":
            return self._send(chat_id, menus.status_text(self.rt, self.platform, self.cfg), menus.ikb([menus.back_row()]))
        if cmd in ("/tokens", "/usage"):
            return self._send(chat_id, menus.tokens_text(self.rt.store.usage_summary(hours=24), int(self.cfg.get("tokens.daily_cap", 0) or 0)), menus.ikb([menus.back_row()]))
        if cmd in ("/login", "/account", "/accounts"):
            if cmd == "/account" and rest.lower() == "status":
                return self._send(chat_id, menus.login_text(self.rt.accounts), menus.login_keyboard())
            return self._send(chat_id, menus.login_text(self.rt.accounts), menus.login_keyboard())
        if cmd == "/update":
            return self._spawn_update_check(chat_id)
        if cmd == "/lang":
            if rest.lower() in ("fa", "en"):
                self.cfg.set("language", rest.lower())
            return self._send(chat_id, f"🌐 زبان: <b>{'فارسی' if self.cfg.get('language') == 'fa' else 'English'}</b>", menus.settings_keyboard(self.cfg))
        return self._send(chat_id, f"🤔 دستور «{html_escape(cmd)}» را نمی‌شناسم.\n/help را ببین یا فقط پیامت را بنویس.", menus.reply_menu())

    def _provider_command(self, chat_id: int, rest: str) -> None:
        parts = rest.split()
        sub = parts[0].lower()
        if sub == "add":
            self.wizards[chat_id] = WizardState("provider_add", {"step": "name"})
            return self._send(chat_id, menus.wizard_prompt("provider_add_name"))
        if sub == "test" and len(parts) > 1:
            return self._spawn_provider_test(chat_id, parts[1])
        if sub in ("remove", "rm", "del") and len(parts) > 1:
            ok = self.rt.pm.remove(parts[1])
            return self._send(chat_id, f"🗑 پرووایدر {html_escape(parts[1])} حذف شد." if ok else "❌ پیدا نشد.", menus.providers_keyboard(self.rt.pm, self.cfg))
        if sub in ("use", "set") and len(parts) > 1:
            return self._dispatch_command(chat_id, {"id": 0}, None, "/model", " ".join(parts[1:]))
        return self._send(chat_id, menus.providers_text(self.rt.pm, self.cfg), menus.providers_keyboard(self.rt.pm, self.cfg))

    # --------------------------------------------------------------- tasks
    def _tasks_command(self, chat_id: int, cmd: str, rest: str) -> None:
        uid = self._uid_for_chat(chat_id)
        parts = rest.split()
        if cmd == "/task" and parts:
            sub = parts[0].lower()
            if sub in ("done", "complete") and len(parts) >= 2 and parts[1].isdigit():
                tid = int(parts[1])
                if len(parts) >= 3 and parts[2].isdigit():
                    self.rt.store.set_task_step(tid, int(parts[2]) - 1, True)
                else:
                    self.rt.store.update_task(tid, status="done")
                task = self.rt.store.get_task(tid)
                if task:
                    text, kb = menus.task_detail(task)
                    return self._send(chat_id, text, kb)
            if sub in ("del", "delete", "rm") and len(parts) >= 2 and parts[1].isdigit():
                self.rt.store.delete_task(int(parts[1]))
        tasks = self.rt.store.list_tasks(uid, limit=20)
        self._send(chat_id, menus.tasks_text(tasks), menus.tasks_keyboard(tasks))

    def _uid_for_chat(self, chat_id: int) -> Optional[str]:
        owners = self._owner_ids()
        if owners:
            return str(owners[0])
        return None

    # ------------------------------------------------------------ chat run
    def _session_key(self, chat_id: int) -> str:
        return f"session:{self.platform}:{chat_id}"

    def _chat_lock(self, chat_id: int) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(chat_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[chat_id] = lock
            return lock

    def _send(self, chat_id: int, text: str, keyboard: Optional[dict] = None, parse_mode: str = "HTML") -> Optional[dict]:
        try:
            if len(str(text)) > 4000 and "<" in str(text):
                return self.api.send_long(chat_id, _strip_html(str(text))[:12000], reply_markup=keyboard)
            return self.api.send_message(chat_id, text, reply_markup=keyboard, parse_mode=parse_mode)
        except BotAPIError as exc:
            try:
                return self.api.send_message(chat_id, _strip_html(str(text)), reply_markup=keyboard)
            except Exception:
                print(f"[zuzo:{self.platform}] send failed: {exc}")
                return None
        except Exception as exc:
            print(f"[zuzo:{self.platform}] send error: {exc}")
            return None

    def _edit(self, chat_id: int, message_id: int, text: str, keyboard: Optional[dict] = None, parse_mode: str = "HTML") -> None:
        try:
            self.api.edit_message_text(chat_id, message_id, text, reply_markup=keyboard, parse_mode=parse_mode)
        except BotAPIError:
            try:
                self.api.edit_message_text(chat_id, message_id, _strip_html(text), reply_markup=keyboard)
            except Exception:
                try:
                    self.api.send_message(chat_id, _strip_html(text), reply_markup=keyboard)
                except Exception:
                    pass
        except Exception:
            pass

    def _spawn_chat(self, chat_id: int, user: dict, text: str, *, deep: bool = False, plan_task: bool = False) -> None:
        self.last_prompt[chat_id] = text
        t = threading.Thread(target=self._process_chat, args=(chat_id, user, text), kwargs={"deep": deep, "plan_task": plan_task}, daemon=True)
        t.start()

    def _process_chat(self, chat_id: int, user: dict, text: str, *, deep: bool = False, plan_task: bool = False) -> None:
        lock = self._chat_lock(chat_id)
        if not lock.acquire(blocking=False):
            self._send(chat_id, "⏳ یک درخواست دیگر در حال پردازش است. چند لحظه بعد دوباره بفرست.")
            return
        uid = str(user.get("id", ""))
        placeholder_id: Optional[int] = None
        try:
            session_id = self.rt.store.kv_get(self._session_key(chat_id)) or ""
            if not session_id or not self.rt.store.get_session(session_id):
                session_id = self.rt.store.new_session(self.platform, uid)
                self.rt.store.kv_set(self._session_key(chat_id), session_id)
            try:
                self.api.send_chat_action(chat_id, "typing")
            except Exception:
                pass
            sent = self._send(chat_id, "🦊 <i>Zuzo در حال تحلیل پیام است…</i>")
            placeholder_id = (sent or {}).get("message_id")
            state: dict[str, Any] = {
                "text": "", "thinking": "", "tool_line": "", "route_line": "", "notice": "",
                "last_edit": 0.0, "message_id": placeholder_id,
            }

            def on_event(evt: dict) -> None:
                etype = evt.get("type")
                if etype == "text_delta":
                    state["text"] += evt.get("text", "")
                elif etype == "thinking_delta":
                    state["thinking"] += evt.get("text", "")
                elif etype == "route":
                    d = evt.get("difficulty") or {}
                    state["route_line"] = f"⚙️ {evt.get('provider')}/{evt.get('model')} · 🎯 {d.get('label_fa', '')}"
                elif etype == "tool_call":
                    state["tool_line"] = f"🛠 اجرای ابزار: {evt.get('tool')}…"
                    self._edit_interim(chat_id, state, force=True)
                    return
                elif etype == "tool_end":
                    state["tool_line"] = ("✅ " if evt.get("ok") else "❌ ") + f"ابزار {evt.get('tool')}"
                elif etype == "provider_error":
                    state["notice"] = f"⚠️ {evt.get('provider')}: {str(evt.get('message'))[:160]}"
                elif etype in ("status", "route_switch"):
                    state["notice"] = str(evt.get("text") or "")
                now = time.time()
                if now - state["last_edit"] >= 1.4:
                    self._edit_interim(chat_id, state)

            approval_cb = self._make_approval_cb(chat_id)

            prompt = text
            extra = ""
            if plan_task:
                prompt = (
                    "این هدف را به یک برنامه عملیاتی دقیق با گام‌های کوتاه و قابل اجرا تقسیم کن. "
                    "برنامه را با ابزار task_create ثبت کن و در پایان خلاصه‌ای از نقشه و ترتیب کارها بده:\n" + text
                )
            if deep:
                extra = "کاربر حالت تفکر عمیق را درخواست کرده؛ کامل و مرحله‌به‌مرحله تحلیل کن."

            result = self.rt.agent.run_turn(
                session_id, prompt, user_id=uid, platform=self.platform, on_event=on_event,
                thinking="on" if deep else None, approval_cb=approval_cb, extra_system=extra,
            )
            self.rt.store.kv_set(self._session_key(chat_id), result.session_id or session_id)
            self._send_final(chat_id, placeholder_id, result, menus.post_answer_keyboard())
            if plan_task:
                tasks = self.rt.store.list_tasks(uid, limit=10)
                self._send(chat_id, menus.tasks_text(tasks), menus.tasks_keyboard(tasks))
        except TokenLimitError as exc:
            self._finish_error(chat_id, placeholder_id, f"⛔️ {exc}")
        except AgentError as exc:
            self._finish_error(chat_id, placeholder_id, f"❌ {exc}\n\nمی‌توانی با /providers پرووایدر را بررسی کنی یا /model auto بزنی.")
        except Exception as exc:
            self._finish_error(chat_id, placeholder_id, f"❌ خطای غیرمنتظره: {exc}")
        finally:
            try:
                lock.release()
            except RuntimeError:
                pass

    def _edit_interim(self, chat_id: int, state: dict, force: bool = False) -> None:
        mid = state.get("message_id")
        if not mid or not self.placeholder_exists(mid):
            return
        if not force and time.time() - state["last_edit"] < 1.2:
            return
        state["last_edit"] = time.time()
        parts = []
        if state.get("route_line"):
            parts.append(state["route_line"])
        if state.get("thinking"):
            parts.append("💭 " + state["thinking"][-500:])
        if state.get("tool_line"):
            parts.append(state["tool_line"])
        if state.get("notice"):
            parts.append(state["notice"])
        if state.get("text"):
            parts.append(state["text"][-2400:])
        preview = "\n\n".join(parts) or "🦊 در حال فکر کردن…"
        try:
            self.api.edit_message_text(chat_id, mid, preview[:3900])
        except Exception:
            pass

    def placeholder_exists(self, mid: int) -> bool:
        return mid is not None

    def _finish_error(self, chat_id: int, placeholder_id: Optional[int], text: str) -> None:
        kb = menus.ikb([[("🔄 تلاش دوباره", "ac:regen"), ("⚙️ پرووایدرها", "m:prov")], menus.back_row()])
        if placeholder_id:
            self._edit(chat_id, placeholder_id, html_escape(text), kb)
        else:
            self._send(chat_id, html_escape(text), kb)

    def _send_final(self, chat_id: int, placeholder_id: Optional[int], result, keyboard: Optional[dict]) -> None:
        body = result.text or ""
        thinking = (result.thinking or "").strip()
        footer = menus.footer_text(result)
        spoiler = ""
        if thinking:
            spoiler = "<tg-spoiler>💭 <b>تفکر:</b>\n" + html_escape(thinking[:1100]) + "</tg-spoiler>\n\n"
        body_html = menus.markdown_to_html(body)
        html_full = spoiler + body_html + "\n\n" + footer
        if len(html_full) <= 3950:
            if placeholder_id:
                self._edit(chat_id, placeholder_id, html_full, keyboard, parse_mode="HTML")
            else:
                self._send(chat_id, html_full, keyboard)
            return
        chunks = split_text(body, 2500)
        if len(chunks) == 1:
            chunks = [body[:2500], body[2500:]]
        first_html = spoiler + menus.markdown_to_html(chunks[0]) + "\n\n<i>… ادامه در پیام بعد</i>"
        if placeholder_id:
            self._edit(chat_id, placeholder_id, first_html[:3950], None, parse_mode="HTML")
        else:
            self._send(chat_id, first_html[:3950])
        for i, chunk in enumerate(chunks[1:], start=1):
            last = i == len(chunks) - 1
            html_chunk = menus.markdown_to_html(chunk) + (("\n\n" + footer) if last else "")
            if len(html_chunk) > 3950:
                # extremely long chunk: send as plain text pieces
                for piece in split_text(_strip_html(html_chunk), 3500):
                    self._send(chat_id, piece, keyboard if last else None, parse_mode="")
            else:
                self._send(chat_id, html_chunk, keyboard if last else None)

    # ----------------------------------------------------------- approvals
    def _make_approval_cb(self, chat_id: int):
        def cb(tool: str, preview: str, reason: str) -> bool:
            token = uuid.uuid4().hex[:10]
            pending = PendingApproval(threading.Event(), False)
            with self._pending_guard:
                self.pending[token] = pending
            text = (
                f"⚠️ <b>تأیید اجرای ابزار</b>\n{menus.LINE}\n"
                f"🛠 ابزار: <code>{html_escape(tool)}</code>\n"
                f"📋 دلیل: {html_escape(reason)}\n\n"
                f"<pre>{html_escape(str(preview)[:900])}</pre>\n\n"
                "<i>تا ۱۲۰ ثانیه منتظر پاسخ توام. پس از آن، اجرا لغو می‌شود.</i>"
            )
            kb = menus.ikb([[("✅ تأیید و اجرا", f"ap:{token}"), ("❌ رد", f"ap:{token}:0")]])
            try:
                self._send(chat_id, text, kb)
            except Exception:
                with self._pending_guard:
                    self.pending.pop(token, None)
                return False
            pending.event.wait(timeout=120)
            with self._pending_guard:
                self.pending.pop(token, None)
            self._send(chat_id, "✅ تأیید شد؛ اجرا می‌کنم…" if pending.value else "❌ اجرا رد شد.")
            return pending.value
        return cb

    # ------------------------------------------------------------- wizards
    def _start_login_wizard(self, chat_id: int, wizard: LoginWizard) -> None:
        self.wizards[chat_id] = WizardState("login", obj=wizard)
        self._send(chat_id, html_escape(wizard.first_prompt()), menus.ikb([[("✖️ لغو", "wz:cancel")]]))

    def _continue_wizard(self, chat_id: int, user: dict, text: str) -> None:
        wiz = self.wizards.get(chat_id)
        if not wiz:
            return self._spawn_chat(chat_id, user, text)
        uid = str(user.get("id", ""))
        if wiz.kind == "provider_add":
            step = wiz.data.get("step")
            val = text.strip()
            if step == "name":
                wiz.data["name"] = val[:60]
                wiz.data["step"] = "url"
                return self._send(chat_id, menus.wizard_prompt("provider_add_url"))
            if step == "url":
                if not re.match(r"^https?://", val):
                    return self._send(chat_id, "❌ آدرس باید با http:// یا https:// شروع شود. دوباره بفرست یا /cancel.")
                wiz.data["base_url"] = val.rstrip("/")
                wiz.data["step"] = "key"
                return self._send(chat_id, menus.wizard_prompt("provider_add_key"))
            if step == "key":
                wiz.data["api_key"] = "" if val in ("-", "بدون", "none", "skip") else val
                wiz.data["step"] = "model"
                return self._send(chat_id, menus.wizard_prompt("provider_add_model"))
            if step == "model":
                wiz.data["model"] = val
                wiz.kind = "provider_add_type"
                return self._send(chat_id, menus.wizard_prompt("provider_add_type"), menus.provider_type_keyboard())
            return self._send(chat_id, "لطفاً از دکمه‌های بالا نوع پرووایدر را انتخاب کن یا /cancel بزن.", menus.provider_type_keyboard())
        if wiz.kind == "local_pull":
            self.wizards.pop(chat_id, None)
            name = text.strip()
            sent = self._send(chat_id, f"⏳ دریافت مدل <code>{html_escape(name)}</code> شروع شد…\nاین ممکن است چند دقیقه طول بکشد.")
            mid = (sent or {}).get("message_id")
            threading.Thread(target=self._run_pull, args=(chat_id, mid, name), daemon=True).start()
            return
        if wiz.kind == "search_query":
            self.wizards.pop(chat_id, None)
            return self._spawn_search(chat_id, text.strip(), wiz.engine or "default")
        if wiz.kind == "sort_text":
            self.wizards.pop(chat_id, None)
            self.pending_sort[chat_id] = text
            return self._send(chat_id, "🔀 موتور مرتب‌سازی را انتخاب کن:", menus.sort_engine_keyboard())
        if wiz.kind == "task_new":
            self.wizards.pop(chat_id, None)
            return self._spawn_chat(chat_id, user, text.strip(), plan_task=True)
        if wiz.kind == "memory_add":
            self.wizards.pop(chat_id, None)
            fact = text.strip()
            if len(fact) < 2:
                return self._send(chat_id, "متن خیلی کوتاه است.", menus.memory_keyboard())
            self.rt.store.set_memory(uid, fact[:45], fact, "manual")
            return self._send(chat_id, "🧠 <b>در حافظه ذخیره شد.</b>", menus.memory_keyboard())
        if wiz.kind == "moa":
            self.wizards.pop(chat_id, None)
            return self._spawn_moa(chat_id, user, text.strip())
        if wiz.kind == "login" and wiz.obj is not None:
            try:
                reply = wiz.obj.submit(text.strip())
            except Exception as exc:
                reply = f"❌ خطا: {exc}\nدوباره تلاش کن یا /cancel بزن."
            if wiz.obj.done:
                self.wizards.pop(chat_id, None)
                return self._send(chat_id, html_escape(reply), menus.login_done_keyboard())
            return self._send(chat_id, html_escape(reply), menus.ikb([[("✖️ لغو", "wz:cancel")]]))
        self.wizards.pop(chat_id, None)
        return self._spawn_chat(chat_id, user, text)

    # ------------------------------------------------------- async workers
    def _spawn_search(self, chat_id: int, query: str, engine: str = "default") -> None:
        sent = self._send(chat_id, f"🔍 جستجو برای «{html_escape(query[:120])}»…")
        mid = (sent or {}).get("message_id")
        threading.Thread(target=self._run_search, args=(chat_id, mid, query, engine), daemon=True).start()

    def _run_search(self, chat_id: int, mid: Optional[int], query: str, engine: str) -> None:
        if engine and engine != "default":
            engines = [engine]
        else:
            engines = self.cfg.get("search.engines", ["duckduckgo", "wikipedia", "mojeek"])
        try:
            started = time.time()
            resp = web_search(query, engines=engines, max_results=int(self.cfg.get("search.max_results", 8) or 8), timeout=float(self.cfg.get("search.timeout", 10) or 10))
            body = format_results(resp, max_results=int(self.cfg.get("search.max_results", 8) or 8))
            body += f"\n\n⏱ {time.time() - started:.1f}s · موتورها: {', '.join(resp.engines_used) or '—'}"
            kb = menus.ikb([[("🔍 جستجوی دیگر", "sr:menu")], [("🏠 منو", "m:home")]])
            text = html_escape(body)
            if len(text) > 3900:
                chunks = split_text(body, 3400)
                if mid:
                    self._edit(chat_id, mid, html_escape(chunks[0]), None)
                for i, ch in enumerate(chunks[1:], 1):
                    self._send(chat_id, html_escape(ch), kb if i == len(chunks) - 1 else None)
            else:
                if mid:
                    self._edit(chat_id, mid, text, kb)
                else:
                    self._send(chat_id, text, kb)
        except Exception as exc:
            if mid:
                self._edit(chat_id, mid, f"❌ جستجو ناموفق بود: {html_escape(str(exc))}", menus.ikb([menus.back_row()]))
            else:
                self._send(chat_id, f"❌ جستجو ناموفق بود: {html_escape(str(exc))}")

    def _do_sort(self, chat_id: int, engine: str, text: str) -> None:
        if engine not in ENGINES:
            return self._send(chat_id, f"❌ موتور ناشناخته «{html_escape(engine)}».\n" + html_escape(engine_menu()))
        query = ""
        if engine in ("relevance", "semantic", "summarize") and "|" in text:
            text, query = text.split("|", 1)
            query = query.strip()
        out = sort_text(text, engine=engine, query=query)
        body = f"🔀 <b>نتیجه ({ENGINES[engine]['title']}):</b>\n\n{html_escape(out)}"
        if len(body) <= 3900:
            self._send(chat_id, body, menus.sort_result_keyboard())
        else:
            self._send(chat_id, body[:3900])
            self._send(chat_id, html_escape(out[1800:]), menus.sort_result_keyboard())

    def _spawn_moa(self, chat_id: int, user: dict, text: str) -> None:
        self.last_prompt[chat_id] = text
        threading.Thread(target=self._run_moa, args=(chat_id, user, text), daemon=True).start()

    def _run_moa(self, chat_id: int, user: dict, text: str) -> None:
        uid = str(user.get("id", ""))
        lock = self._chat_lock(chat_id)
        if not lock.acquire(blocking=False):
            return self._send(chat_id, "⏳ یک درخواست دیگر در حال پردازش است.")
        mid = None
        try:
            sent = self._send(chat_id, "✨ <i>ترکیب چند مدل: پرسش هم‌زمان به مدل‌ها فرستاده شد…</i>")
            mid = (sent or {}).get("message_id")
            session_id = self.rt.store.kv_get(self._session_key(chat_id)) or self.rt.store.new_session(self.platform, uid)
            statuses: list[str] = []

            def on_evt(evt):
                if evt.get("type") == "status":
                    statuses.append(evt.get("text", ""))
                    if mid:
                        self._edit(chat_id, mid, html_escape("\n".join(statuses[-6:])))

            result = self.rt.agent.mix_of_agents(text, user_id=uid, platform=self.platform, session_id=session_id, on_event=on_evt)
            result.session_id = session_id
            self._send_final(chat_id, mid, result, menus.post_answer_keyboard())
        except Exception as exc:
            self._finish_error(chat_id, mid, f"❌ {exc}")
        finally:
            try:
                lock.release()
            except RuntimeError:
                pass

    def _run_pull(self, chat_id: int, mid: Optional[int], name: str) -> None:
        last = {"t": 0.0}

        def progress(evt: dict) -> None:
            now = time.time()
            if now - last["t"] < 1.8:
                return
            last["t"] = now
            if not mid:
                return
            status = evt.get("status", "")
            if evt.get("percent") is not None:
                bar_len = 16
                filled = int(bar_len * evt["percent"] / 100)
                bar = "█" * filled + "░" * (bar_len - filled)
                text = f"⬇️ <b>دریافت {html_escape(name)}</b>\n{bar} {evt['percent']}%\n{html_escape(status)}"
            else:
                text = f"⬇️ <b>دریافت {html_escape(name)}</b>\n{html_escape(status or 'در حال آماده‌سازی…')}"
            if mid:
                self._edit(chat_id, mid, text)

        try:
            lm = self.rt.local_models
            result = lm.pull(name, progress_cb=progress)
            prov = self.rt.pm.get("ollama")
            if prov and not prov.default_model:
                self.rt.pm.update("ollama", default_model=name)
            text = (
                f"✅ <b>مدل لوکال نصب شد: {html_escape(name)}</b>\n{menus.LINE}\n"
                f"وضعیت: {html_escape(result)}\n\n"
                "حالا می‌توانی از منوی «مدل انتخاب» یا با دستور /model آن را فعال کنی."
            )
            if mid:
                self._edit(chat_id, mid, text, menus.ikb([[("🎯 انتخاب مدل", "m:models"), ("🤖 مدل‌های لوکال", "m:local")]]))
            else:
                self._send(chat_id, text, menus.ikb([[("🎯 انتخاب مدل", "m:models")]]))
        except LocalModelError as exc:
            text = f"❌ <b>نصب مدل ناموفق بود</b>\n{html_escape(str(exc))}"
            if mid:
                self._edit(chat_id, mid, text, menus.local_keyboard())
            else:
                self._send(chat_id, text, menus.local_keyboard())
        except Exception as exc:
            text = f"❌ خطای غیرمنتظره در دریافت مدل: {html_escape(str(exc))}"
            if mid:
                self._edit(chat_id, mid, text, menus.local_keyboard())
            else:
                self._send(chat_id, text, menus.local_keyboard())

    def _send_local(self, chat_id: int) -> None:
        status = self.rt.local_models.status(timeout=1.2)
        self._send(chat_id, menus.local_text(status, self.rt.local_models), menus.local_keyboard())

    def _spawn_provider_test(self, chat_id: int, pid: str, mid: Optional[int] = None, edit_text: bool = False) -> None:
        def work():
            ok, msg = self.rt.pm.test(pid, timeout=20)
            text = f"{'✅' if ok else '❌'} <b>تست {html_escape(pid)}</b>\n{html_escape(msg)}"
            kb = menus.providers_keyboard(self.rt.pm, self.cfg)
            if edit_text and mid:
                self._edit(chat_id, mid, text, kb)
            else:
                self._send(chat_id, text, kb)
        threading.Thread(target=work, daemon=True).start()

    def _spawn_update_check(self, chat_id: int, mid: Optional[int] = None) -> None:
        if not mid:
            sent = self._send(chat_id, "⏳ بررسی بروزرسانی از GitHub…")
            mid = (sent or {}).get("message_id")

        def work():
            state = self.rt.updater.check()
            text = menus.update_text(state)
            kb = menus.update_keyboard(state)
            if mid:
                self._edit(chat_id, mid, text, kb)
            else:
                self._send(chat_id, text, kb)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ callbacks
    def _handle_callback(self, cb: dict) -> None:
        cb_id = cb.get("id")
        data = cb.get("data") or ""
        msg = cb.get("message") or {}
        chat = msg.get("chat") or {}
        user = cb.get("from") or {}
        chat_id = chat.get("id")
        message_id = msg.get("message_id")
        text = msg.get("text") or ""
        if chat_id is None:
            return
        if not self._authorize(chat, user, None, ""):
            try:
                self.api.answer_callback_query(cb_id, "⛔️ دسترسی ندارید", show_alert=True)
            except Exception:
                pass
            return

        def toast(t: str = "", alert: bool = False) -> None:
            try:
                self.api.answer_callback_query(cb_id, t, show_alert=alert)
            except Exception:
                pass

        if data == "noop":
            return toast()
        # approvals
        if data.startswith("ap:"):
            parts = data.split(":")
            token = parts[1] if len(parts) > 1 else ""
            deny = len(parts) > 2 and parts[2] == "0"
            with self._pending_guard:
                pending = self.pending.get(token)
            if not pending:
                return toast("این درخواست منقضی شده است.", True)
            pending.value = not deny
            pending.event.set()
            try:
                self.api.edit_message_text(
                    chat_id, message_id,
                    (_strip_html(text) + ("\n\n❌ رد شد" if deny else "\n\n✅ تأیید شد")),
                    reply_markup=menus.ikb([]),
                )
            except Exception:
                pass
            return toast("❌ رد شد" if deny else "✅ تأیید شد")

        # Acknowledge quickly so clients stop their loading spinner
        try:
            self.api.answer_callback_query(cb_id, "")
        except Exception:
            pass
        try:
            self._route_callback(chat_id, message_id, user, data, text, msg)
        except Exception as exc:
            toast(f"خطا: {str(exc)[:120]}", True)

    def _route_callback(self, chat_id: int, message_id: int, user: dict, data: str, text: str, msg: dict) -> None:
        uid = str(user.get("id", ""))
        name = user.get("first_name") or ""

        def toast(t: str = "", alert: bool = False) -> None:
            try:
                # callback id is not passed here; answered in wrapper for errors only
                pass
            except Exception:
                pass

        # Navigation / simple menu screens
        if data in ("m:home", "m:main"):
            self._edit(chat_id, message_id, menus.welcome_text(name), menus.home_keyboard())
            return
        if data == "m:help":
            self._edit(chat_id, message_id, menus.help_text(), menus.ikb([menus.back_row()]))
            return
        if data == "m:new":
            sid = self.rt.store.new_session(self.platform, uid)
            self.rt.store.kv_set(self._session_key(chat_id), sid)
            self._edit(chat_id, message_id, "✨ <b>گفتگوی تازه ساخته شد.</b>\nپیامت را بفرست؛ حافظه و کارها حفظ شده‌اند.", menus.ikb([[("💬 شروع چت", "noop")], menus.back_row()]))
            return
        if data == "m:think":
            self._edit(chat_id, message_id, menus.think_text(self.cfg), menus.think_keyboard(self.cfg))
            return
        if data.startswith("th:"):
            val = data.split(":", 1)[1]
            if val in ("auto", "on", "off"):
                self.cfg.set("thinking", val)
            self._edit(chat_id, message_id, menus.think_text(self.cfg), menus.think_keyboard(self.cfg))
            return
        if data == "m:prov":
            self._edit(chat_id, message_id, menus.providers_text(self.rt.pm, self.cfg), menus.providers_keyboard(self.rt.pm, self.cfg))
            return
        if data.startswith("pv:"):
            return self._provider_callback(chat_id, message_id, data)
        if data == "m:models":
            self._edit(chat_id, message_id, menus.models_text(self.rt.pm, self.cfg), menus.models_keyboard(self.rt.pm, self.cfg))
            return
        if data == "md:auto":
            self.cfg.set("routing.mode", "auto")
            self.cfg.set("routing.pinned_provider", "", save=False)
            self.cfg.set("routing.pinned_model", "")
            self._edit(chat_id, message_id, menus.models_text(self.rt.pm, self.cfg), menus.models_keyboard(self.rt.pm, self.cfg))
            return
        if data.startswith("md:set:"):
            payload = data[len("md:set:"):]
            if "|" in payload:
                pid, model = payload.split("|", 1)
                prov = self.rt.pm.get(pid)
                if prov and prov.base_url:
                    self.cfg.set("routing.mode", "pinned")
                    self.cfg.set("routing.pinned_provider", prov.id, save=False)
                    self.cfg.set("routing.pinned_model", model)
                    text_out = f"📌 مدل ثابت شد: <code>{html_escape(prov.id)}/{html_escape(model)}</code>\n\n" + menus.models_text(self.rt.pm, self.cfg)
                    self._edit(chat_id, message_id, text_out, menus.models_keyboard(self.rt.pm, self.cfg))
                    return
            self._edit(chat_id, message_id, "❌ مدل پیدا نشد. دوباره انتخاب کن.", menus.models_keyboard(self.rt.pm, self.cfg))
            return
        if data == "m:tasks":
            tasks = self.rt.store.list_tasks(uid, limit=20)
            self._edit(chat_id, message_id, menus.tasks_text(tasks), menus.tasks_keyboard(tasks))
            return
        if data == "tk:new":
            self.wizards[chat_id] = WizardState("task_new")
            self._send(chat_id, menus.wizard_prompt("task_new"), menus.ikb([[("✖️ لغو", "wz:cancel")]]))
            return
        if data.startswith("tk:"):
            return self._task_callback(chat_id, message_id, uid, data)
        if data == "m:skills":
            skills = self.rt.skills.all_skills(uid)
            self._edit(chat_id, message_id, menus.skills_text(skills), menus.skills_keyboard(skills))
            return
        if data.startswith("sk:view:"):
            sid = data[len("sk:view:"):]
            skill = self.rt.skills.get(sid, user_id=uid)
            if not skill:
                self._edit(chat_id, message_id, "❌ مهارت پیدا نشد.", menus.ikb([menus.back_row("m:skills", "🔙 مهارت‌ها")]))
                return
            body = f"🧩 <b>{html_escape(skill.title)}</b>\n<code>{html_escape(skill.id)}</code>\n{menus.LINE}\n🎯 {html_escape(skill.when)}\n\n{menus.markdown_to_html(skill.body[:3000])}"
            self._edit(chat_id, message_id, body, menus.ikb([[("🔙 مهارت‌ها", "m:skills"), ("🏠 منو", "m:home")]]))
            return
        if data == "m:memory":
            self._edit(chat_id, message_id, menus.memory_text(self.rt.store.list_memory(uid)), menus.memory_keyboard())
            return
        if data == "mem:add":
            self.wizards[chat_id] = WizardState("memory_add")
            self._send(chat_id, menus.wizard_prompt("memory_add"), menus.ikb([[("✖️ لغو", "wz:cancel")]]))
            return
        if data == "m:login":
            self._edit(chat_id, message_id, menus.login_text(self.rt.accounts), menus.login_keyboard())
            return
        if data == "lg:tg":
            self._start_login_wizard(chat_id, BotLoginWizard("telegram", self.cfg))
            return
        if data == "lg:bale":
            self._start_login_wizard(chat_id, BotLoginWizard("bale", self.cfg))
            return
        if data == "lg:tguser":
            self._start_login_wizard(chat_id, TelegramUserWizard(self.cfg))
            return
        if data == "lg:safir":
            self._start_login_wizard(chat_id, BaleSafirWizard(self.cfg))
            return
        if data in ("lg:status", "m:account"):
            self._edit(chat_id, message_id, menus.login_text(self.rt.accounts), menus.login_keyboard())
            return
        if data == "m:status":
            self._edit(chat_id, message_id, menus.status_text(self.rt, self.platform, self.cfg), menus.ikb([[("🪙 مصرف توکن", "m:tokens")], menus.back_row()]))
            return
        if data == "m:tokens":
            self._edit(chat_id, message_id, menus.tokens_text(self.rt.store.usage_summary(hours=24), int(self.cfg.get("tokens.daily_cap", 0) or 0)), menus.ikb([menus.back_row()]))
            return
        if data == "m:settings":
            self._edit(chat_id, message_id, menus.settings_text(self.cfg), menus.settings_keyboard(self.cfg))
            return
        if data.startswith("st:"):
            return self._settings_callback(chat_id, message_id, data)
        if data == "m:local":
            self._edit(chat_id, message_id, menus.local_text(self.rt.local_models.status(timeout=1.2), self.rt.local_models), menus.local_keyboard())
            return
        if data == "lc:pull":
            self.wizards[chat_id] = WizardState("local_pull")
            self._send(chat_id, menus.wizard_prompt("local_pull"), menus.ikb([[("✖️ لغو", "wz:cancel")]]))
            return
        if data == "lc:detect":
            def work():
                found = self.rt.local_models.detect_and_enable()
                self._edit(chat_id, message_id, menus.local_text(self.rt.local_models.status(timeout=1.2), self.rt.local_models), menus.local_keyboard())
                if found:
                    self._send(chat_id, "✅ سرور لوکال شناسایی شد:\n" + "\n".join(f"• {html_escape(f['provider'])}: {html_escape(', '.join(f['models'][:5]))}" for f in found))
            threading.Thread(target=work, daemon=True).start()
            return
        if data in ("up:check", "m:update"):
            self._spawn_update_check(chat_id, message_id)
            return
        if data == "up:apply":
            self._edit(chat_id, message_id, "⏳ <b>بروزرسانی سورس از گیت‌هاب…</b>\nلطفاً صبر کن.", menus.ikb([]))

            def work():
                state = self.rt.updater.apply()
                lines = [f"{'✅' if state.get('applied') else '⚠️'} {html_escape(state.get('message', ''))}"]
                for line in (state.get("commits") or [])[:8]:
                    lines.append(f"• <code>{html_escape(line[:100])}</code>")
                if state.get("applied"):
                    lines.append("\n<i>برای اعمال کامل، سرویس را دوباره اجرا کن.</i>")
                self._edit(chat_id, message_id, "\n".join(lines), menus.ikb([[("🔄 بررسی دوباره", "up:check"), ("🏠 منو", "m:home")]]))
            threading.Thread(target=work, daemon=True).start()
            return
        if data == "sr:menu":
            self._edit(chat_id, message_id, menus.search_engines_text(), menus.search_engines_keyboard())
            return
        if data.startswith("sr:eng:"):
            engine = data[len("sr:eng:"):]
            self.wizards[chat_id] = WizardState("search_query", engine=engine)
            label = engine if engine != "default" else "همه موتورها"
            self._send(chat_id, f"🔍 موتور: <b>{html_escape(label)}</b>\nپرسشت را بفرست تا جستجو کنم.", menus.ikb([[("✖️ لغو", "wz:cancel")]]))
            return
        if data.startswith("so:eng:"):
            engine = data[len("so:eng:"):]
            pending_text = self.pending_sort.get(chat_id)
            if not pending_text:
                self._edit(chat_id, message_id, "متنی برای مرتب‌سازی ذخیره نشده. دوباره از /sort شروع کن.", menus.ikb([menus.back_row()]))
                return
            self._do_sort(chat_id, engine, pending_text)
            return
        if data == "so:again":
            self._send(chat_id, menus.sort_engines_text(), menus.sort_engine_keyboard())
            return
        if data == "m:moa":
            self.wizards[chat_id] = WizardState("moa")
            self._send(chat_id, menus.wizard_prompt("moa"), menus.ikb([[("✖️ لغو", "wz:cancel")]]))
            return
        if data == "wz:cancel":
            self.wizards.pop(chat_id, None)
            self._send(chat_id, "✖️ لغو شد.", menus.ikb([menus.back_row()]))
            return
        if data.startswith("wz:ptype:"):
            return self._finish_provider_wizard(chat_id, message_id, data[len("wz:ptype:"):])
        if data.startswith("ac:"):
            return self._action_callback(chat_id, message_id, user, data[len("ac:"):])

    def _provider_callback(self, chat_id: int, message_id: int, data: str) -> None:
        parts = data.split(":", 2)
        op = parts[1] if len(parts) > 1 else ""
        pid = parts[2] if len(parts) > 2 else ""
        if op == "add":
            self.wizards[chat_id] = WizardState("provider_add", {"step": "name"})
            self._send(chat_id, menus.wizard_prompt("provider_add_name"), menus.ikb([[("✖️ لغو", "wz:cancel")]]))
            return
        if op == "detect":
            self._edit(chat_id, message_id, "🔍 در حال شناسایی سرورهای مدل لوکال…", menus.ikb([]))

            def work():
                found = self.rt.local_models.detect_and_enable()
                msg = ("✅ سرورهای لوکال شناسایی و فعال شدند:\n" + "\n".join(f"• {html_escape(f['provider'])}: {html_escape(', '.join(f['models'][:5]))}" for f in found)) if found else "سرور مدل لوکالی پیدا نشد. برای مدل لوکال از منوی «مدل‌های لوکال» Ollama را بررسی کن."
                self._edit(chat_id, message_id, msg + "\n\n" + menus.providers_text(self.rt.pm, self.cfg), menus.providers_keyboard(self.rt.pm, self.cfg))
            threading.Thread(target=work, daemon=True).start()
            return
        if op == "pick":
            self._edit(chat_id, message_id, menus.models_text(self.rt.pm, self.cfg), menus.models_keyboard(self.rt.pm, self.cfg))
            return
        prov = self.rt.pm.get(pid)
        if not prov:
            self._edit(chat_id, message_id, "❌ پرووایدر پیدا نشد.", menus.providers_keyboard(self.rt.pm, self.cfg))
            return
        if op == "view":
            self._edit(chat_id, message_id, menus.provider_detail_text(prov), menus.provider_detail_keyboard(prov))
        elif op == "use":
            self.cfg.set("routing.mode", "pinned")
            self.cfg.set("routing.pinned_provider", prov.id, save=False)
            self.cfg.set("routing.pinned_model", prov.pick_model())
            self._edit(chat_id, message_id, "📌 <b>مدل ثابت شد:</b> <code>" + html_escape(prov.id + "/" + prov.pick_model()) + "</code>\n\n" + menus.providers_text(self.rt.pm, self.cfg), menus.providers_keyboard(self.rt.pm, self.cfg))
        elif op == "test":
            self._edit(chat_id, message_id, f"⏳ در حال تست اتصال <code>{html_escape(pid)}</code>…", menus.ikb([]))
            self._spawn_provider_test(chat_id, pid, mid=message_id, edit_text=True)
        elif op == "on":
            self.rt.pm.set_enabled(pid, True)
            self._edit(chat_id, message_id, menus.provider_detail_text(self.rt.pm.get(pid)), menus.provider_detail_keyboard(self.rt.pm.get(pid)))
        elif op == "off":
            self.rt.pm.set_enabled(pid, False)
            self._edit(chat_id, message_id, menus.provider_detail_text(self.rt.pm.get(pid)), menus.provider_detail_keyboard(self.rt.pm.get(pid)))
        elif op == "del":
            self.rt.pm.remove(pid)
            self._edit(chat_id, message_id, f"🗑 پرووایدر {html_escape(pid)} حذف شد.\n\n" + menus.providers_text(self.rt.pm, self.cfg), menus.providers_keyboard(self.rt.pm, self.cfg))

    def _finish_provider_wizard(self, chat_id: int, message_id: int, ptype: str) -> None:
        wiz = self.wizards.get(chat_id)
        if not wiz or wiz.kind != "provider_add_type":
            self._send(chat_id, "نشست افزودن پرووایدر منقضی شده. دوباره از /providers شروع کن.", menus.ikb([menus.back_row("m:prov")]))
            return
        self.wizards.pop(chat_id, None)
        d = wiz.data
        try:
            prov = self.rt.pm.add(
                name=d.get("name", ""), base_url=d.get("base_url", ""), model=d.get("model", ""),
                api_key=d.get("api_key", ""), type="" if ptype == "auto" else ptype,
            )
        except Exception as exc:
            self._edit(chat_id, message_id, f"❌ ساخته نشد: {html_escape(str(exc))}", menus.ikb([menus.back_row("m:prov")]))
            return
        self._edit(chat_id, message_id, "✅ پرووایدر ساخته شد:\n" + menus.provider_detail_text(prov) + "\n\n⏳ در حال تست اتصال…", menus.ikb([]))
        self._spawn_provider_test(chat_id, prov.id, mid=message_id, edit_text=True)

    def _task_callback(self, chat_id: int, message_id: int, uid: str, data: str) -> None:
        parts = data.split(":")
        op = parts[1] if len(parts) > 1 else ""
        if op == "view" and len(parts) >= 3:
            task = self.rt.store.get_task(int(parts[2]))
            if not task:
                self._edit(chat_id, message_id, "❌ کار پیدا نشد.", menus.tasks_keyboard(self.rt.store.list_tasks(uid)))
                return
            text, kb = menus.task_detail(task)
            self._edit(chat_id, message_id, text, kb)
        elif op == "step" and len(parts) >= 4:
            tid, idx = int(parts[2]), int(parts[3])
            task = self.rt.store.get_task(tid)
            if task and 0 <= idx < len(task["plan"]):
                new_done = not bool(task["plan"][idx].get("done"))
                self.rt.store.set_task_step(tid, idx, new_done)
            task = self.rt.store.get_task(tid)
            if task:
                text, kb = menus.task_detail(task)
                self._edit(chat_id, message_id, text, kb)
        elif op == "done" and len(parts) >= 3:
            tid = int(parts[2])
            task = self.rt.store.update_task(tid, status="done")
            if task:
                for i in range(len(task.get("plan") or [])):
                    self.rt.store.set_task_step(tid, i, True)
                task = self.rt.store.get_task(tid)
                text, kb = menus.task_detail(task)
                self._edit(chat_id, message_id, text, kb)
        elif op == "del" and len(parts) >= 3:
            self.rt.store.delete_task(int(parts[2]))
            tasks = self.rt.store.list_tasks(uid, limit=20)
            self._edit(chat_id, message_id, menus.tasks_text(tasks), menus.tasks_keyboard(tasks))

    def _settings_callback(self, chat_id: int, message_id: int, data: str) -> None:
        parts = data.split(":", 2)
        key, val = (parts[1] if len(parts) > 1 else ""), (parts[2] if len(parts) > 2 else "")
        if key == "mode" and val in ("build", "plan"):
            self.cfg.set("agent.mode", val)
        elif key == "appr" and val in ("smart", "always", "yolo"):
            self.cfg.set("agent.approval", val)
        elif key == "lang" and val in ("fa", "en"):
            self.cfg.set("language", val)
        elif key == "local" and val in ("0", "1"):
            self.cfg.set("routing.prefer_local", val == "1")
        elif key == "mem" and val in ("0", "1"):
            self.cfg.set("agent.auto_memory", val == "1")
        elif key == "skill" and val in ("0", "1"):
            self.cfg.set("agent.auto_skills", val == "1")
        elif key == "fallback" and val in ("0", "1"):
            self.cfg.set("routing.fallback", val == "1")
        self._edit(chat_id, message_id, menus.settings_text(self.cfg), menus.settings_keyboard(self.cfg))

    def _action_callback(self, chat_id: int, message_id: int, user: dict, action: str) -> None:
        prompt = self.last_prompt.get(chat_id)
        if action == "save":
            return self._save_chat(chat_id, user)
        if not prompt:
            self._send(chat_id, "🗒 هنوز پیامی برای این اقدام ثبت نشده. اول یک پرسش بفرست.")
            return
        if action == "regen":
            return self._spawn_chat(chat_id, user, prompt)
        if action == "deep":
            return self._spawn_chat(chat_id, user, prompt, deep=True)
        if action == "plan":
            return self._spawn_chat(chat_id, user, prompt, plan_task=True)
        if action == "search":
            return self._spawn_search(chat_id, prompt)
        self._send(chat_id, "عملیات ناشناخته است.")

    def _save_chat(self, chat_id: int, user: dict) -> None:
        session_id = self.rt.store.kv_get(self._session_key(chat_id), "")
        rows = self.rt.store.get_messages(session_id, ascending=True) if session_id else []
        if not rows:
            return self._send(chat_id, "گفتگوی فعلی خالی است.")
        lines = ["# Zuzo Chat Export", "", f"Session: {session_id}", ""]
        for r in rows:
            who = {"user": "👤 کاربر", "assistant": "🦊 Zuzo", "summary": "🗜 خلاصه"}.get(r["role"], r["role"])
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created_at"]))
            lines.append(f"## {who} · {ts}")
            if r.get("thinking"):
                lines.append("> 💭 " + r["thinking"].replace("\n", "\n> "))
            lines.append("")
            lines.append(r["content"] or "")
            lines.append("")
        path = self.rt.cfg.home / f"chat-{self.platform}-{chat_id}-{time.strftime('%Y%m%d-%H%M%S')}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        self._send(chat_id, f"💾 گفتگو ذخیره شد:\n<code>{html_escape(str(path))}</code>", menus.ikb([[("🏠 منو", "m:home")]]))
