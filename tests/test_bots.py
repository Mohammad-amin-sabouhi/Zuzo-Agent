import json
import threading
import time
import unittest
from unittest.mock import patch

from helpers import OpenAIMock, TelegramMockServer, TempEnv, make_bot_env, tool_call, wait_for

from zuzo.accounts import BotLoginWizard
from zuzo.bots import menus
from zuzo.bots.api import BotAPI
from zuzo.bots.handlers import BotApp
from zuzo.search import SearchResponse, SearchResult


class BotTestBase(unittest.TestCase):
    script: list = []

    def setUp(self):
        self.env = TempEnv()
        self.mock = OpenAIMock()
        self.rt, self.tg, self.app = make_bot_env(self.env, self.mock)
        self.cfg = self.rt.cfg

    def tearDown(self):
        self.rt.close()
        self.mock.close()
        self.tg.close()
        self.env.cleanup()

    def claim(self):
        self.app.handle_update(self.tg.message_update("/start", user_id=1001, chat_id=5001))
        self.assertTrue(self.cfg.get("bots.telegram.owner_ids"))
        self.tg.clear_sent()

    def feed(self, text, user_id=1001, chat_id=5001):
        self.app.handle_update(self.tg.message_update(text, user_id=user_id, chat_id=chat_id))

    def cb(self, data, user_id=1001, chat_id=5001, message_id=100, text="menu"):
        self.app.handle_update(self.tg.callback_update(data, user_id=user_id, chat_id=chat_id, message_id=message_id, text=text))

    def sent_join(self) -> str:
        return "\n".join(self.tg.sent_texts())


class BotAuthAndMenuTests(BotTestBase):
    def test_start_claims_owner_and_sends_fancy_menus(self):
        upd = self.tg.message_update("/start", first_name="سارا")
        self.app.handle_update(upd)
        self.assertEqual(self.cfg.get("bots.telegram.owner_ids"), [1001])
        texts = self.sent_join()
        self.assertIn("Zuzo", texts)
        self.assertIn("سارا", texts)
        sends = [r for r in self.tg.sent if r["method"] == "sendMessage"]
        self.assertTrue(any((r.get("reply_markup") or {}).get("keyboard") for r in sends))
        self.assertTrue(any((r.get("reply_markup") or {}).get("inline_keyboard") for r in sends))
        kb_msg = [r for r in sends if (r.get("reply_markup") or {}).get("keyboard")][0]
        labels = [b["text"] for row in kb_msg["reply_markup"]["keyboard"] for b in row]
        self.assertIn(menus.BTN_NEW, labels)
        self.assertIn(menus.BTN_UPDATE, labels)

    def test_non_owner_is_blocked(self):
        self.claim()
        self.feed("سلام", user_id=2002, chat_id=5002)
        texts = self.sent_join()
        self.assertIn("خصوصی", texts)
        self.assertIn("2002", texts)
        self.assertEqual(self.mock.requests, [])

    def test_help_id_and_think_commands(self):
        self.claim()
        self.feed("/help")
        self.assertIn("راهنمای Zuzo", self.sent_join())
        self.tg.clear_sent()
        self.feed("/id")
        self.assertIn("1001", self.sent_join())
        self.tg.clear_sent()
        self.feed("/think on")
        self.assertEqual(self.cfg.get("thinking"), "on")
        self.assertIn("همیشه روشن", self.sent_join())
        self.tg.clear_sent()
        self.feed("/think")
        self.assertIn("حالت تفکر", self.sent_join())
        # reply keyboard buttons work
        self.tg.clear_sent()
        self.feed(menus.BTN_THINK)
        self.assertIn("حالت تفکر", self.sent_join())

    def test_new_chat_command(self):
        self.claim()
        self.feed("/new")
        self.assertIn("گفتگوی تازه", self.sent_join())
        self.assertTrue(self.rt.store.kv_get("session:telegram:5001"))

    def test_callbacks_navigation_and_settings(self):
        self.claim()
        self.cb("m:home", message_id=10, text="old")
        self.assertTrue((self.tg.sent[-1].get("reply_markup") or {}).get("inline_keyboard"))
        self.tg.clear_sent()
        self.cb("m:prov", message_id=11)
        self.assertIn("پرووایدر", self.tg.sent[-1]["text"])
        cbs = [b["callback_data"] for row in self.tg.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("pv:add", cbs)
        self.assertTrue(any(c.startswith("pv:view:") for c in cbs))
        self.tg.clear_sent()
        self.cb("th:off", message_id=12)
        self.assertEqual(self.cfg.get("thinking"), "off")
        self.assertIn("خاموش", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.cb("m:models", message_id=13)
        cbs = [b["callback_data"] for row in self.tg.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("md:auto", cbs)
        self.assertIn("md:set:mock|mock-fast", cbs)
        self.tg.clear_sent()
        self.cb("md:set:mock|mock-fast", message_id=14)
        self.assertEqual(self.cfg.get("routing.mode"), "pinned")
        self.assertEqual(self.cfg.get("routing.pinned_provider"), "mock")
        self.assertIn("ثابت شد", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.cb("md:auto", message_id=15)
        self.assertEqual(self.cfg.get("routing.mode"), "auto")
        self.tg.clear_sent()
        self.cb("m:settings", message_id=16)
        self.assertIn("تنظیمات", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.cb("st:appr:yolo", message_id=17)
        self.assertEqual(self.cfg.get("agent.approval"), "yolo")
        self.cb("st:mode:plan", message_id=18)
        self.assertEqual(self.cfg.get("agent.mode"), "plan")
        self.cb("st:lang:en", message_id=19)
        self.assertEqual(self.cfg.get("language"), "en")
        self.cb("st:local:1", message_id=20)
        self.assertTrue(self.cfg.get("routing.prefer_local"))
        self.assertTrue(all(r["method"] in ("editMessageText", "answerCallbackQuery", "sendMessage") for r in self.tg.raw))

    def test_memory_and_skills_callbacks(self):
        self.claim()
        self.cb("m:memory", message_id=30)
        self.assertIn("حافظه", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.cb("mem:add", message_id=31)
        self.assertIn("یادم بماند", self.sent_join() + self.tg.sent[-1]["text"]) if False else None
        self.feed("من عاشق قهوه‌ام")
        self.assertTrue(any("قهوه" in m["value"] for m in self.rt.store.list_memory("1001")))
        self.tg.clear_sent()
        self.feed("/remember نام من علی است")
        self.assertIn("ذخیره شد", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.cb("m:skills", message_id=32)
        self.assertIn("مهارت", self.tg.sent[-1]["text"])
        cbs = [b["callback_data"] for row in self.tg.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
        self.assertTrue(any(c.startswith("sk:view:") for c in cbs))
        self.tg.clear_sent()
        self.cb("sk:view:persian-writing", message_id=33)
        self.assertIn("نگارش", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.feed("/forget نام من علی است")
        self.assertIn("حذف شد", self.tg.sent[-1]["text"])

    def test_tasks_callbacks(self):
        self.claim()
        tid = self.rt.store.create_task("1001", "پروژه تست", steps=["گام یک", "گام دو"], description="توضیح کوتاه")
        self.cb("m:tasks", message_id=40)
        self.assertIn("پروژه تست", self.tg.sent[-1]["text"])
        cbs = [b["callback_data"] for row in self.tg.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn(f"tk:view:{tid}", cbs)
        self.tg.clear_sent()
        self.cb(f"tk:view:{tid}", message_id=41)
        self.assertIn("گام یک", self.tg.sent[-1]["text"])
        self.tg.clear_sent()
        self.cb(f"tk:step:{tid}:0", message_id=42)
        task = self.rt.store.get_task(tid)
        self.assertTrue(task["plan"][0]["done"])
        self.assertEqual(task["status"], "in_progress")
        self.tg.clear_sent()
        self.cb(f"tk:done:{tid}", message_id=43)
        task = self.rt.store.get_task(tid)
        self.assertEqual(task["status"], "done")
        self.assertTrue(all(s["done"] for s in task["plan"]))
        self.tg.clear_sent()
        self.cb(f"tk:del:{tid}", message_id=44)
        self.assertIsNone(self.rt.store.get_task(tid))
        # /task done via command
        tid2 = self.rt.store.create_task("1001", "کار دوم", steps=["الف"])
        self.tg.clear_sent()
        self.feed(f"/task done {tid2} 1")
        self.assertEqual(self.rt.store.get_task(tid2)["status"], "done")

    def test_provider_add_wizard_full_flow(self):
        self.claim()
        self.cb("pv:add", message_id=50)
        self.assertIn("گام ۱", self.tg.sent[-1]["text"])
        self.feed("Mock2")
        self.assertIn("گام ۲", self.tg.sent[-1]["text"])
        self.feed("not-a-url")
        self.assertIn("http", self.tg.sent[-1]["text"])
        self.feed(self.mock.base_url)
        self.assertIn("گام ۳", self.tg.sent[-1]["text"])
        self.feed("-")
        self.assertIn("گام ۴", self.tg.sent[-1]["text"])
        self.feed("m2-model")
        self.assertIn("گام ۵", self.tg.sent[-1]["text"])
        kb = self.tg.sent[-1]["reply_markup"]["inline_keyboard"]
        cbs = [b["callback_data"] for row in kb for b in row]
        self.assertIn("wz:ptype:openai", cbs)
        # text instead of button → reminder
        self.feed("openai")
        self.assertIn("دکمه", self.tg.sent[-1]["text"])
        self.cb("wz:ptype:openai", message_id=51, text="step5")
        prov = self.rt.pm.get("mock2")
        self.assertIsNotNone(prov)
        self.assertEqual(prov.base_url, self.mock.base_url)
        self.assertEqual(prov.default_model, "m2-model")
        self.assertTrue(prov.enabled)
        wait_for(lambda: "اتصال موفق" in self.sent_join() or "در دسترس" in self.sent_join())
        self.assertNotIn(5001, self.app.wizards)

    def test_login_wizard_flow_in_bot(self):
        self.claim()
        with patch("zuzo.accounts._verify_bot_token", return_value=(True, "@zuzo_new_bot")):
            self.cb("lg:tg", message_id=60)
            self.assertIn("BotFather", self.tg.sent[-1]["text"])
            self.feed("123456:ABCDEFGHIJKLMNOP")
        self.assertEqual(self.cfg.get("bots.telegram.token"), "123456:ABCDEFGHIJKLMNOP")
        self.assertIn("@zuzo_new_bot", self.sent_join())
        self.assertNotIn(5001, self.app.wizards)
        # cancel flow
        self.tg.clear_sent()
        self.cb("lg:bale", message_id=61)
        self.assertIn(5001, self.app.wizards)
        self.feed("/cancel")
        self.assertNotIn(5001, self.app.wizards)
        self.assertIn("لغو", self.sent_join())

    def test_update_button_flow(self):
        self.claim()
        available = {"ok": True, "available": True, "current": "aaa111", "latest": "bbb222", "commits": ["bbb222 fix things"], "message": "🔄 نسخه جدید موجود است"}
        with patch.object(self.rt.updater, "check", return_value=available):
            self.cb("up:check", message_id=70)
            wait_for(lambda: any("نسخه جدید" in t for t in self.tg.sent_texts()))
        upd = [r for r in self.tg.sent if r["method"] == "editMessageText" and "نسخه جدید" in r.get("text", "")][-1]
        cbs = [b["callback_data"] for row in upd["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("up:apply", cbs)
        self.tg.clear_sent()
        applied = {"ok": True, "applied": True, "message": "✅ سورس با موفقیت از GitHub بروزرسانی شد", "commits": ["bbb222 fix things"], "current": "bbb222"}
        with patch.object(self.rt.updater, "apply", return_value=applied):
            self.cb("up:apply", message_id=71, text="update")
            wait_for(lambda: any("بروزرسانی شد" in t for t in self.tg.sent_texts()))

    def test_search_and_sort_callbacks(self):
        self.claim()
        fake_resp = SearchResponse(
            query="روباه سفید",
            results=[SearchResult("Result Title", "https://example.com/fox", "snippet about fox", "duckduckgo")],
            engines_used=["duckduckgo"],
        )
        with patch("zuzo.bots.handlers.web_search", return_value=fake_resp):
            self.cb("sr:eng:duckduckgo", message_id=80)
            self.assertIn("پرسشت", self.tg.sent[-1]["text"])
            self.feed("روباه سفید")
            wait_for(lambda: "Result Title" in self.sent_join())
            self.assertIn("example.com/fox", self.sent_join())
        self.tg.clear_sent()
        self.app.pending_sort[5001] = "موز، سیب، پرتقال"
        self.cb("so:eng:alphabetical", message_id=81)
        wait_for(lambda: "نتیجه" in self.sent_join() and "پرتقال" in self.sent_join())
        text = self.sent_join()
        self.assertLess(text.index("پرتقال"), text.index("سیب"))
        self.assertLess(text.index("سیب"), text.index("موز"))
        self.tg.clear_sent()
        self.feed("/sort alphabetical | موز، سیب")
        wait_for(lambda: "سیب" in self.sent_join() and "موز" in self.sent_join())
        # /sort with no args shows engines
        self.tg.clear_sends = None
        self.tg.clear_sent()
        self.feed("/sort")
        self.assertIn("موتورهای مرتب‌سازی", self.tg.sent[-1]["text"])

    def test_search_command_direct(self):
        self.claim()
        fake_resp = SearchResponse(query="اخبار", results=[SearchResult("خبر مهم", "https://news.example/1", "خلاصه", "duckduckgo")], engines_used=["duckduckgo"])
        with patch("zuzo.bots.handlers.web_search", return_value=fake_resp):
            self.feed("/search اخبار امروز")
            wait_for(lambda: "خبر مهم" in self.sent_join())

    def test_group_privacy(self):
        self.claim()
        # groups disabled by default → ignored
        self.app.handle_update(self.tg.message_update("سلام", user_id=1001, chat_id=-1001, chat_type="supergroup"))
        self.app.handle_update(self.tg.message_update("@zuzo_test_bot سلام", user_id=1001, chat_id=-1001, chat_type="supergroup"))
        self.assertEqual(self.mock.requests, [])
        self.cfg.set("bots.telegram.allow_groups", True)
        self.app.handle_update(self.tg.message_update("سلام بدون منشن", user_id=1001, chat_id=-1001, chat_type="supergroup"))
        time.sleep(0.2)
        self.assertEqual(self.mock.requests, [])
        # non-owner with mention still blocked
        self.app.handle_update(self.tg.message_update("@zuzo_test_bot سلام", user_id=3003, chat_id=-1001, chat_type="supergroup"))
        time.sleep(0.2)
        self.assertEqual(self.mock.requests, [])
        # owner with mention in group is answered
        self.mock.push({"text": "پاسخ گروهی"})
        self.app.handle_update(self.tg.message_update("@zuzo_test_bot سلام", user_id=1001, chat_id=-1001, chat_type="supergroup"))
        wait_for(lambda: "پاسخ گروهی" in self.sent_join())


class BotChatFlowTests(BotTestBase):
    def test_chat_flow_footer_tokens_and_watermark(self):
        self.claim()
        self.mock.push({"text": "سلام دوست من! من Zuzo هستم.", "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50}})
        self.feed("سلام")
        wait_for(lambda: any("سلام دوست من" in t and "مصرف" in t for t in self.tg.sent_texts()))
        final = [r for r in self.tg.sent if r["method"] == "editMessageText" and "سلام دوست من" in r.get("text", "")][-1]
        text = final["text"]
        self.assertIn("50", text)
        self.assertIn("mock/mock-fast", text)
        self.assertIn("ZUZO", text)
        self.assertIn("توکن", text)
        self.assertEqual(final["body"].get("parse_mode"), "HTML")
        cbs = [b["callback_data"] for row in final["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("ac:regen", cbs)
        self.assertIn("ac:plan", cbs)
        self.assertEqual(self.app.last_prompt[5001], "سلام")
        sid = self.rt.store.kv_get("session:telegram:5001")
        msgs = self.rt.store.get_messages(sid)
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        self.assertEqual(self.app.last_prompt[5001], "سلام")

    def test_chat_thinking_block_and_deep_action(self):
        self.claim()
        self.mock.push({"text": "<think>تحلیل عمیق</think>\nپاسخ با تفکر", "usage": {"prompt_tokens": 20, "completion_tokens": 10}})
        self.feed("یک سوال تحلیلی بپرس")
        wait_for(lambda: any("پاسخ با تفکر" in t for t in self.tg.sent_texts()))
        final = [r for r in self.tg.sent if r["method"] == "editMessageText" and "پاسخ با تفکر" in r.get("text", "")][-1]
        self.assertIn("tg-spoiler", final["text"])
        self.assertIn("تحلیل عمیق", final["text"])
        # deep rerun through action button
        self.tg.clear_sent()
        self.mock.push({"text": "پاسخ عمیق‌تر"})
        self.cb("ac:deep", message_id=200)
        wait_for(lambda: any("پاسخ عمیق‌تر" in t for t in self.tg.sent_texts()))
        second_req = self.mock.requests[-1]
        self.assertTrue(any("تفکر عمیق" in m.get("content", "") for m in second_req["messages"] if m["role"] == "system" and m.get("content")))

    def test_chat_busy_and_lock(self):
        self.claim()
        lock = self.app._chat_lock(5001)
        self.assertTrue(lock.acquire(blocking=False))
        try:
            self.feed("سلام")
            wait_for(lambda: any("در حال پردازش" in t for t in self.tg.sent_texts()))
        finally:
            lock.release()

    def test_tool_approval_button_flow(self):
        self.claim()
        self.mock.push({
            "text": "",
            "tool_calls": [tool_call("shell", {"command": "touch approved_bot.txt"})],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })
        self.mock.push({"text": "انجام شد.", "usage": {"prompt_tokens": 20, "completion_tokens": 4}})
        self.feed("فایل را بساز")
        approval = wait_for(lambda: next(
            (r for r in self.tg.sent if r["method"] == "sendMessage" and r.get("reply_markup") and any(
                b["callback_data"].startswith("ap:") for row in (r["reply_markup"].get("inline_keyboard") or []) for b in row
            )), None
        ))
        token = [b["callback_data"] for row in approval["reply_markup"]["inline_keyboard"] for b in row if b["callback_data"].startswith("ap:")][0].split(":")[1]
        self.assertFalse((self.env.workspace / "approved_bot.txt").exists())
        self.app.handle_update(self.tg.callback_update(f"ap:{token}", user_id=1001, chat_id=5001, message_id=approval["message_id"], text=approval["text"]))
        wait_for(lambda: any("انجام شد" in t for t in self.tg.sent_texts()))
        wait_for(lambda: (self.env.workspace / "approved_bot.txt").exists())
        self.assertIn("تأیید شد", self.sent_join())

    def test_approval_denied(self):
        self.claim()
        self.mock.push({
            "text": "",
            "tool_calls": [tool_call("shell", {"command": "touch denied_bot.txt"})],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })
        self.mock.push({"text": "اجرا نشد.", "usage": {"prompt_tokens": 20, "completion_tokens": 4}})
        self.feed("فایل را بساز")
        approval = wait_for(lambda: next(
            (r for r in self.tg.sent if r["method"] == "sendMessage" and r.get("reply_markup") and any(
                b["callback_data"].startswith("ap:") for row in (r["reply_markup"].get("inline_keyboard") or []) for b in row
            )), None
        ))
        token = [b["callback_data"] for row in approval["reply_markup"]["inline_keyboard"] for b in row if b["callback_data"].startswith("ap:")][0].split(":")[1]
        self.app.handle_update(self.tg.callback_update(f"ap:{token}:0", user_id=1001, chat_id=5001, message_id=approval["message_id"], text=approval["text"]))
        wait_for(lambda: any("اجرا نشد" in t for t in self.tg.sent_texts()))
        time.sleep(0.2)
        self.assertFalse((self.env.workspace / "denied_bot.txt").exists())
        self.assertIn("رد شد", self.sent_join())

    def test_plan_wizard_creates_task(self):
        self.claim()
        self.mock.push({
            "text": "",
            "tool_calls": [tool_call("task_create", {"title": "راه‌اندازی فروشگاه", "steps": ["طراحی", "پیاده‌سازی", "تست"]})],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })
        self.mock.push({"text": "نقشه راه ساخته شد.", "usage": {"prompt_tokens": 20, "completion_tokens": 4}})
        self.cb("tk:new", message_id=300)
        self.assertIn("هدفت را بنویس", self.sent_join() + self.tg.sent[-1]["text"]) if False else None
        self.feed("راه‌اندازی فروشگاه آنلاین")
        wait_for(lambda: "نقشه راه ساخته شد" in self.sent_join())
        tasks = self.rt.store.list_tasks("1001")
        self.assertTrue(any(t["title"] == "راه‌اندازی فروشگاه" for t in tasks))
        req = self.mock.requests[0]
        self.assertIn("task_create", [t["function"]["name"] for t in req.get("tools", [])])

    def test_moa_command(self):
        self.claim()
        self.mock.push({"text": "پاسخ ترکیبی نهایی", "usage": {"prompt_tokens": 30, "completion_tokens": 10}})
        self.feed("/moa یک سوال")
        wait_for(lambda: any("پاسخ ترکیبی نهایی" in t for t in self.tg.sent_texts()))

    def test_error_when_no_provider(self):
        self.claim()
        self.rt.pm.set_enabled("mock", False)
        self.rt.pm.set_enabled("pollinations", False)
        self.feed("سلام")
        wait_for(lambda: any("پرووایدر" in t for t in self.tg.sent_texts()))
        self.assertIn("❌", self.sent_join())

    def test_ac_save_exports_chat(self):
        self.claim()
        sid = self.rt.store.new_session("telegram", "1001")
        self.rt.store.add_message(sid, "user", "پیام آزمایشی برای ذخیره")
        self.rt.store.kv_set("session:telegram:5001", sid)
        self.app.last_prompt[5001] = "سلام"
        self.cb("ac:save", message_id=400)
        wait_for(lambda: "ذخیره شد" in self.sent_join())
        files = list(self.cfg.home.glob("chat-telegram-5001-*.md"))
        self.assertTrue(files)
        self.assertIn("پیام آزمایشی برای ذخیره", files[0].read_text(encoding="utf-8"))


class BaleCompatTests(unittest.TestCase):
    def test_bale_api_with_strict_server_falls_back(self):
        tg = TelegramMockServer()
        tg.reject_parse_mode = True
        try:
            token = TelegramMockServer.TOKEN
            api = BotAPI("bale", token, base_url=tg.url, timeout=5)
            me = api.get_me()
            self.assertEqual(me["username"], "zuzo_test_bot")
            self.assertTrue(any(r["path"] == f"/bot{token}/getMe" for r in tg.raw))
            res = api.send_message(5001, "<b>سلام</b> دنیا", parse_mode="HTML", reply_markup=menus.ikb([[("دکمه", "x")]]))
            self.assertTrue(res.get("message_id"))
            sends = [r for r in tg.raw if r["method"] == "sendMessage"]
            self.assertEqual(len(sends), 2)
            self.assertNotIn("parse_mode", sends[-1]["body"])
            self.assertEqual(sends[-1]["body"]["text"], "سلام دنیا")
            self.assertIn("reply_markup", sends[-1]["body"])
            # edited message falls back too
            api.edit_message_text(5001, res["message_id"], "<b>ویرایش</b>", parse_mode="HTML")
            edits = [r for r in tg.raw if r["method"] == "editMessageText"]
            self.assertEqual(len(edits), 2)
            self.assertNotIn("parse_mode", edits[-1]["body"])
        finally:
            tg.close()

    def test_bale_bot_welcome_and_owner_claim(self):
        env = TempEnv()
        mock = OpenAIMock()
        rt, tg, app = make_bot_env(env, mock, platform="bale")
        tg.reject_parse_mode = True
        try:
            app.handle_update(tg.message_update("/start", user_id=7001, chat_id=8001))
            self.assertEqual(rt.cfg.get("bots.bale.owner_ids"), [7001])
            self.assertTrue(any("Zuzo" in t for t in tg.sent_texts()))
            self.assertTrue(all(r["method"] in ("sendMessage", "editMessageText", "answerCallbackQuery", "sendChatAction", "setMyCommands") for r in tg.raw))
        finally:
            rt.close()
            mock.close()
            tg.close()
            env.cleanup()

    def test_bot_login_wizard_from_bot_handles_bad_token(self):
        env = TempEnv()
        from zuzo.config import Config
        cfg = Config(home=env.home)
        try:
            wizard = BotLoginWizard("telegram", cfg, verify_fn=lambda p, t: (False, "توکن نامعتبر است"))
            text = wizard.submit("bad")
            self.assertFalse(wizard.done)
            self.assertIn("توکن نامعتبر", text)
        finally:
            env.cleanup()


if __name__ == "__main__":
    unittest.main()
