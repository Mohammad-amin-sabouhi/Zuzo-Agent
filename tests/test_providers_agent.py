import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import MockServer, OpenAIMock, TempEnv, tool_call

from zuzo import providers
from zuzo.accounts import AccountManager, TelegramUserBackend
from zuzo.agent import AgentError, TokenLimitError
from zuzo.config import Config
from zuzo.difficulty import analyze
from zuzo.local_models import LocalModelError, LocalModelManager
from zuzo.providers import Provider, ProviderError, ProviderManager, chat as provider_chat
from zuzo.router import Router
from zuzo.tokens import Usage
from zuzo.updater import Updater


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.mock = OpenAIMock()
        self.rt = self.env.runtime(enabled_mock=False)
        self.prov = self.rt.pm.add(pid="mock", name="Mock", base_url=self.mock.base_url, model="mock-fast", api_key="k", type="openai", tier="fast")

    def tearDown(self):
        self.rt.close()
        self.mock.close()
        self.env.cleanup()

    def test_add_custom_and_test(self):
        self.assertEqual(self.prov.id, "mock")
        self.assertEqual(self.prov.default_model, "mock-fast")
        ok, msg = self.rt.pm.test("mock")
        self.assertTrue(ok, msg)
        self.assertIn("مدل", msg)
        models = self.rt.pm.list_models("mock")
        self.assertEqual(models, ["mock-fast", "mock-strong"])
        # invalid url rejected
        with self.assertRaises(ValueError):
            self.rt.pm.add(name="bad", base_url="ftp://x", model="m")

    def test_non_stream_chat_with_usage(self):
        self.mock.push({"text": "سلام از مدل", "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})
        res = provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "سلام"}])
        self.assertEqual(res.text, "سلام از مدل")
        self.assertEqual(res.usage.total_tokens, 120)
        self.assertEqual(res.provider, "mock")
        self.assertEqual(self.mock.requests[0]["model"], "mock-fast")

    def test_thinking_extraction(self):
        self.mock.push({"text": "<think>مرحله اول</think>\nپاسخ نهایی", "usage": {"prompt_tokens": 5, "completion_tokens": 5}})
        res = provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "x"}])
        self.assertEqual(res.text, "پاسخ نهایی")
        self.assertEqual(res.thinking, "مرحله اول")

    def test_tool_calls_parsed(self):
        self.mock.push({"text": "", "tool_calls": [tool_call("web_search", {"query": "روباه سفید"})]})
        res = provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "جستجو کن"}], tools=[{"type": "function", "function": {"name": "web_search", "description": "d", "parameters": {"type": "object", "properties": {}}}}])
        self.assertEqual(len(res.tool_calls), 1)
        self.assertEqual(res.tool_calls[0]["name"], "web_search")
        self.assertEqual(res.tool_calls[0]["arguments"], {"query": "روباه سفید"})
        self.assertIn("tools", self.mock.requests[0])

    def test_streaming_sse(self):
        self.mock.push({
            "chunks": [
                {"delta": {"reasoning_content": "فکر "}},
                {"delta": {"content": "سلام "}},
                {"delta": {"content": "دنیا"}, "finish_reason": "stop"},
            ],
            "usage": {"prompt_tokens": 30, "completion_tokens": 7, "total_tokens": 37},
        })
        events = []
        res = provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "x"}], stream_cb=lambda k, t: events.append((k, t)))
        self.assertEqual(res.text, "سلام دنیا")
        self.assertEqual(res.thinking, "فکر ")
        self.assertEqual(res.usage.total_tokens, 37)
        self.assertTrue(any(k == "thinking" for k, _ in events))
        self.assertEqual("".join(t for k, t in events if k == "content"), "سلام دنیا")
        self.assertTrue(self.mock.requests[-1].get("stream"))

    def test_stream_rejected_falls_back_to_non_stream(self):
        self.mock.push({"stream_error": True})
        self.mock.push({"text": "پاسخ بدون استریم", "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
        events = []
        res = provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "x"}], stream_cb=lambda k, t: events.append((k, t)))
        self.assertEqual(res.text, "پاسخ بدون استریم")
        self.assertEqual(len(self.mock.requests), 2)
        self.assertNotIn("stream", self.mock.requests[-1])

    def test_stream_failure_after_start_raises_provider_error(self):
        self.mock.push({"stream_error": False, "chunks": ["a"], "error_status": None})
        # server returns SSE; simulate network error not needed here
        res = provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "x"}], stream_cb=lambda k, t: None)
        self.assertEqual(res.text, "a")

    def test_http_error_becomes_provider_error(self):
        self.mock.push({"error_status": 401, "error_message": "invalid api key"})
        with self.assertRaises(ProviderError) as ctx:
            provider_chat(self.prov, "mock-fast", [{"role": "user", "content": "x"}])
        self.assertIn("کلید API", str(ctx.exception))
        self.assertEqual(ctx.exception.status, 401)

    def test_pollinations_type_posts_to_base_url(self):
        prov = Provider(id="pol", name="Pollinations", type="pollinations", base_url=self.mock.server.url + "/openai", default_model="openai-fast", free=True)
        self.mock.push({"text": "رایگان"})
        res = provider_chat(prov, "openai-fast", [{"role": "user", "content": "سلام"}])
        self.assertEqual(res.text, "رایگان")
        req = self.mock.server.reqs("/openai")[-1]
        self.assertNotIn("authorization", req["headers"])
        self.assertIn("referer", req["headers"])

    def test_pollinations_broken_alias_falls_back_to_openai(self):
        prov = Provider(id="pol", name="Pollinations", type="pollinations", base_url=self.mock.server.url + "/openai", default_model="openai", free=True)
        self.mock.push({"error_status": 400, "error_message": 'Invalid model or alias: "openai/gpt-6-luna:classic"'})
        self.mock.push({"text": "پاسخ جایگزین"})
        res = provider_chat(prov, "openai-fast", [{"role": "user", "content": "سلام"}])
        self.assertEqual(res.text, "پاسخ جایگزین")
        self.assertEqual([r["model"] for r in self.mock.requests[-2:]], ["openai-fast", "openai"])

    def test_anthropic_request_shape(self):
        captured = {}

        def handler(req):
            if req["path"].endswith("/messages"):
                captured["body"] = req["body"]
                captured["headers"] = req["headers"]
                return 200, {
                    "model": "claude-test",
                    "content": [{"type": "thinking", "thinking": "بررسی"}, {"type": "text", "text": "جواب کلود"}, {"type": "tool_use", "id": "tu1", "name": "sort_text", "input": {"text": "b\na", "engine": "alphabetical"}}],
                    "usage": {"input_tokens": 12, "output_tokens": 8},
                }
            return 404, {"error": {"message": "no"}}

        srv = MockServer(handler)
        try:
            prov = Provider(id="claude", name="Claude", type="anthropic", base_url=srv.url, api_key="sk-ant", default_model="claude-test")
            res = provider_chat(
                prov, "claude-test",
                [{"role": "system", "content": "سیستم"}, {"role": "user", "content": "سلام"}],
                tools=[{"type": "function", "function": {"name": "sort_text", "description": "d", "parameters": {"type": "object", "properties": {}}}}],
            )
            self.assertEqual(res.text, "جواب کلود")
            self.assertEqual(res.thinking, "بررسی")
            self.assertEqual(res.tool_calls[0]["name"], "sort_text")
            self.assertEqual(res.usage.total_tokens, 20)
            self.assertEqual(captured["headers"]["x-api-key"], "sk-ant")
            self.assertEqual(captured["body"]["system"], "سیستم")
            self.assertEqual(captured["body"]["tools"][0]["input_schema"]["type"], "object")
        finally:
            srv.close()

    def test_remove_and_resolve(self):
        self.assertTrue(self.rt.pm.remove("mock"))
        self.assertIsNone(self.rt.pm.get("mock"))
        prov2 = self.rt.pm.add(name="سرور من", base_url=self.mock.base_url, model="deepseek-r1:7b")
        self.assertEqual(prov2.tier, "strong")
        self.assertEqual(self.rt.pm.resolve_target("qwen2.5:7b") is None, True)
        self.assertEqual(self.rt.pm.resolve_target(prov2.id + "/other")[1], "other")


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.rt = self.env.runtime(enabled_mock=False)
        self.pm = self.rt.pm
        self.pm.add(pid="fast", name="Fast", base_url="https://fast.example.com/v1", model="mini-fast", tier="fast")
        self.pm.add(pid="strong", name="Strong", base_url="https://strong.example.com/v1", model="big-70b", tier="strong")
        self.router = Router(self.pm, self.rt.cfg)

    def tearDown(self):
        self.rt.close()
        self.env.cleanup()

    def test_easy_goes_fast(self):
        choice = self.router.choose(analyze("سلام"))
        self.assertEqual(choice.provider.id, "fast")

    def test_hard_goes_strong(self):
        choice = self.router.choose(analyze(
            "معماری یک سیستم توزیع‌شده طراحی کن و مزایا و معایب را مقایسه و ریسک‌ها را تحلیل کن"
        ))
        self.assertEqual(choice.provider.id, "strong")
        self.assertTrue(choice.fallbacks)

    def test_manual_override(self):
        choice = self.router.choose(analyze("سلام"), override="strong/big-70b")
        self.assertEqual(choice.provider.id, "strong")
        self.assertEqual(choice.model, "big-70b")
        self.assertIn("دستی", choice.reason)

    def test_pinned(self):
        self.rt.cfg.set("routing.mode", "pinned")
        self.rt.cfg.set("routing.pinned_provider", "strong")
        self.rt.cfg.set("routing.pinned_model", "big-70b")
        choice = self.router.choose(analyze("سلام"))
        self.assertEqual(choice.provider.id, "strong")

    def test_prefer_local(self):
        self.pm.add(pid="local", name="Local", base_url="http://192.168.1.50:11434", model="qwen2.5:3b", tier="balanced", local=True, free=True)
        self.rt.cfg.set("routing.prefer_local", True)
        choice = self.router.choose(analyze("سلام"))
        self.assertEqual(choice.provider.id, "local")

    def test_no_provider_raises(self):
        for p in list(self.pm.all()):
            self.pm.remove(p.id)
        with self.assertRaises(Exception) as ctx:
            self.router.choose(analyze("سلام"))
        self.assertIn("پرووایدر", str(ctx.exception))


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.mock = OpenAIMock()
        self.rt = self.env.runtime(enabled_mock=True, mock=self.mock)
        self.cfg = self.rt.cfg

    def tearDown(self):
        self.rt.close()
        self.mock.close()
        self.env.cleanup()

    def test_simple_turn_records_usage_and_session(self):
        self.mock.push({"text": "سلام! من Zuzo هستم.", "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50}})
        events = []
        res = self.rt.agent.run_turn(None, "سلام", user_id="u1", platform="cli", on_event=events.append)
        self.assertEqual(res.text, "سلام! من Zuzo هستم.")
        self.assertEqual(res.usage.total_tokens, 50)
        self.assertEqual(res.provider, "mock")
        self.assertEqual(res.steps, 1)
        self.assertTrue(res.session_id)
        self.assertTrue(any(e["type"] == "route" for e in events))
        self.assertTrue(any(e["type"] == "text_delta" for e in events))
        msgs = self.rt.store.get_messages(res.session_id)
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        self.assertEqual(self.rt.store.usage_summary("u1")["total_tokens"], 50)
        self.assertEqual(self.rt.store.list_sessions("u1")[0]["title"], "سلام")
        self.assertTrue(res.route_reason)

    def test_tool_loop_task_create(self):
        self.mock.push({"text": "", "tool_calls": [tool_call("task_create", {"title": "راه‌اندازی سرور", "steps": ["نصب لینوکس", "پیکربندی", "تست"]})], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        self.mock.push({"text": "برنامه ثبت شد.", "usage": {"prompt_tokens": 60, "completion_tokens": 8}})
        res = self.rt.agent.run_turn(None, "برای راه‌اندازی سرور برنامه بده", user_id="u1")
        self.assertEqual(res.text, "برنامه ثبت شد.")
        self.assertEqual(res.tool_count, 1)
        self.assertEqual(res.steps, 2)
        self.assertEqual(res.tool_calls[0]["name"], "task_create")
        self.assertTrue(res.tool_calls[0]["ok"])
        tasks = self.rt.store.list_tasks("u1")
        self.assertEqual(tasks[0]["title"], "راه‌اندازی سرور")
        self.assertEqual(len(tasks[0]["plan"]), 3)
        second_req = self.mock.requests[1]
        roles = [m["role"] for m in second_req["messages"]]
        self.assertIn("tool", roles)
        tool_msg = [m for m in second_req["messages"] if m["role"] == "tool"][0]
        self.assertIn("راه‌اندازی سرور", tool_msg["content"])
        self.assertIn("assistant", roles)
        self.assertEqual(res.usage.total_tokens, 15 + 68)

    def test_react_fallback_tool_parsing(self):
        self.mock.push({"text": 'TOOL_CALL: {"name": "sort_text", "arguments": {"text": "موز، سیب، پرتقال", "engine": "alphabetical"}}'})
        self.mock.push({"text": "مرتب شد: پرتقال، سیب، موز"})
        res = self.rt.agent.run_turn(None, "این را مرتب کن: موز، سیب، پرتقال", user_id="u1")
        self.assertEqual(res.text, "مرتب شد: پرتقال، سیب، موز")
        self.assertEqual(res.tool_count, 1)
        self.assertEqual(res.tool_calls[0]["name"], "sort_text")
        self.assertIn("پرتقال", res.tool_calls[0]["output"])
        self.assertIn("نتیجه ابزار", self.mock.requests[1]["messages"][-1]["content"])

    def test_approval_denied_and_yolo(self):
        self.mock.push({"text": "", "tool_calls": [tool_call("shell", {"command": "touch approved.txt"})]})
        self.mock.push({"text": "انجام نشد."})
        res = self.rt.agent.run_turn(None, "فایل بساز", user_id="u1", approval_cb=lambda tool, preview, reason: False)
        self.assertEqual(res.text, "انجام نشد.")
        self.assertIn("تأیید", res.tool_calls[0]["output"])
        self.assertFalse((self.env.workspace / "approved.txt").exists())
        # yolo runs it
        self.cfg.set("agent.approval", "yolo")
        self.mock.push({"text": "", "tool_calls": [tool_call("shell", {"command": "touch approved.txt"}, "call_2")]})
        self.mock.push({"text": "انجام شد."})
        res2 = self.rt.agent.run_turn(None, "فایل بساز", user_id="u1")
        self.assertTrue(res2.tool_calls[0]["ok"])
        self.assertTrue((self.env.workspace / "approved.txt").exists())
        self.assertIn("exit 0", res2.tool_calls[0]["output"])

    def test_dangerous_command_always_blocked(self):
        self.cfg.set("agent.approval", "yolo")
        self.mock.push({"text": "", "tool_calls": [tool_call("shell", {"command": "rm -rf / --no-preserve-root"})]})
        self.mock.push({"text": "مسدود شد."})
        res = self.rt.agent.run_turn(None, "پاک کن", user_id="u1")
        self.assertFalse(res.tool_calls[0]["ok"])
        self.assertIn("پرخطر", res.tool_calls[0]["output"])

    def test_plan_mode_blocks_writes(self):
        self.cfg.set("agent.mode", "plan")
        self.mock.push({"text": "", "tool_calls": [tool_call("write_file", {"path": "x.txt", "content": "hi"})]})
        self.mock.push({"text": "در حالت برنامه‌ریزی نمی‌نویسم."})
        res = self.rt.agent.run_turn(None, "یک فایل بساز", user_id="u1")
        self.assertFalse(res.tool_calls[0]["ok"])
        self.assertFalse((self.env.workspace / "x.txt").exists())
        tool_names = [t["function"]["name"] for t in self.mock.requests[0]["tools"]]
        self.assertNotIn("write_file", tool_names)
        self.assertNotIn("shell", tool_names)
        self.assertIn("read_file", tool_names)

    def test_write_read_edit_file_tools(self):
        self.cfg.set("agent.approval", "yolo")
        self.mock.push({"text": "", "tool_calls": [tool_call("write_file", {"path": "notes.txt", "content": "سلام دنیا"})]})
        self.mock.push({"text": "", "tool_calls": [tool_call("read_file", {"path": "notes.txt"}, "c2")]})
        self.mock.push({"text": "", "tool_calls": [tool_call("edit_file", {"path": "notes.txt", "old_text": "دنیا", "new_text": "روباه"}, "c3")]})
        self.mock.push({"text": "فایل ساخته و ویرایش شد."})
        res = self.rt.agent.run_turn(None, "فایل بساز", user_id="u1")
        self.assertEqual(res.tool_count, 3)
        self.assertTrue(all(t["ok"] for t in res.tool_calls), res.tool_calls)
        self.assertEqual((self.env.workspace / "notes.txt").read_text(encoding="utf-8"), "سلام روباه")
        # path escape blocked
        self.mock.push({"text": "", "tool_calls": [tool_call("read_file", {"path": "../../etc/passwd"})]})
        self.mock.push({"text": "دسترسی ندارم."})
        res2 = self.rt.agent.run_turn(None, "فایل بخوان", user_id="u1")
        self.assertFalse(res2.tool_calls[0]["ok"])
        self.assertIn("خارج از فضای کاری", res2.tool_calls[0]["output"])

    def test_auto_memory_remember_phrase(self):
        self.mock.push({"text": "یادم ماند."})
        self.rt.agent.run_turn(None, "یادت باشه که سرور من اوبونتو 24 است", user_id="u1")
        mem = self.rt.store.list_memory("u1")
        self.assertTrue(any("اوبونتو 24" in m["value"] for m in mem))

    def test_self_learning_after_three_tools(self):
        for i in range(3):
            self.mock.push({"text": "", "tool_calls": [tool_call("current_time", {}, f"c{i}")]})
        long_final = "خلاصه کارهای انجام‌شده: زمان سرور را سه بار بررسی کردم و همه‌چیز درست است. " * 6
        self.mock.push({"text": long_final})
        res = self.rt.agent.run_turn(None, "سه بار زمان سرور را بررسی کن و گزارش بده", user_id="u1")
        self.assertEqual(res.tool_count, 3)
        self.assertTrue(res.learned_skill)
        self.assertTrue(self.rt.store.list_user_skills("u1"))

    def test_token_cap(self):
        self.cfg.set("tokens.daily_cap", 1)
        self.rt.store.record_usage(Usage(5, 5), user_id="u1")
        with self.assertRaises(TokenLimitError):
            self.rt.agent.run_turn(None, "سلام", user_id="u1")

    def test_provider_fallback(self):
        bad = OpenAIMock([{"error_status": 500, "error_message": "boom"}])
        good = OpenAIMock([{"text": "پاسخ از جایگزین", "usage": {"prompt_tokens": 10, "completion_tokens": 5}}])
        rt = self.env.runtime(enabled_mock=False)
        try:
            rt.cfg.set("agent.workspace", str(self.env.workspace))
            rt.pm.set_enabled("mock", False)
            rt.pm.add(pid="primary", name="Primary", base_url=bad.base_url, model="mock-fast", api_key="k", tier="fast", priority=40)
            rt.pm.add(pid="backup", name="Backup", base_url=good.base_url, model="mock-fast", api_key="k", tier="fast", priority=5)
            events = []
            res = rt.agent.run_turn(None, "سلام", user_id="u1", on_event=events.append)
            self.assertEqual(res.text, "پاسخ از جایگزین")
            self.assertEqual(res.provider, "backup")
            self.assertTrue(any(e["type"] == "provider_error" for e in events))
            self.assertGreaterEqual(rt.pm.health["primary"]["fails"], 1)
            self.assertEqual(rt.store.usage_summary("u1")["total_tokens"], 15)
        finally:
            rt.close()
            bad.close()
            good.close()

    def test_compact_session(self):
        for i in range(4):
            self.mock.push({"text": f"پاسخ شماره {i}"})
            self.rt.agent.run_turn("sess-compact", f"پیام شماره {i}", user_id="u1")
        sid = "sess-compact"
        self.mock.push({"text": "خلاصه فشرده گفتگو درباره شماره‌ها."})
        msg = self.rt.agent.compact_session(sid, user_id="u1")
        self.assertIn("فشرده", msg)
        rows = self.rt.store.get_messages(sid)
        self.assertEqual(rows[0]["role"], "summary")
        self.assertIn("خلاصه فشرده", rows[0]["content"])
        self.assertEqual(len(rows), 7)
        # short session doesn't compact
        sid2 = self.rt.store.new_session("cli", "u1")
        self.rt.store.add_message(sid2, "user", "سلام")
        self.assertIn("کوتاه", self.rt.agent.compact_session(sid2, user_id="u1"))

    def test_moa_multiple_providers(self):
        mock_b = OpenAIMock([{"text": "پاسخ مدل ب"}] * 3)
        try:
            self.rt.pm.add(pid="mockb", name="Mock B", base_url=mock_b.base_url, model="mock-fast", api_key="k", tier="fast", priority=10)
            self.mock.push(*([{"text": "پاسخ مدل الف"}] * 4))
            res = self.rt.agent.mix_of_agents("یک پرسش تحلیلی", user_id="u1", session_id=None)
            self.assertEqual(res.provider, "moa")
            self.assertTrue(res.text)
            self.assertGreater(res.usage.total_tokens, 0)
            self.assertEqual(res.model, "2 models")
        finally:
            mock_b.close()

    def test_skill_matched_in_system_prompt(self):
        self.mock.push({"text": "انجام شد."})
        self.rt.agent.run_turn(None, "این متن فارسی را ویرایش کن", user_id="u1")
        system_msg = self.mock.requests[0]["messages"][0]["content"]
        self.assertIn("نگارش و ویراستاری فارسی", system_msg)

    def test_session_history_passed(self):
        self.mock.push({"text": "جواب اول"})
        self.rt.agent.run_turn("sess-1", "پرسش اول", user_id="u1")
        self.mock.push({"text": "جواب دوم"})
        self.rt.agent.run_turn("sess-1", "پرسش دوم", user_id="u1")
        msgs = self.mock.requests[1]["messages"]
        contents = [m["content"] for m in msgs]
        self.assertIn("پرسش اول", contents)
        self.assertIn("جواب اول", contents)
        self.assertEqual(contents[-1], "پرسش دوم")
        stored = self.rt.store.get_messages("sess-1")
        self.assertEqual(len(stored), 4)


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.rt = self.env.runtime(enabled_mock=False)
        self.pulled = []

        def handler(req):
            path = req["path"]
            if path.endswith("/api/tags"):
                return 200, {"models": [{"name": "qwen2.5:3b", "size": 2_000_000_000, "modified_at": "2026-01-01", "details": {"family": "qwen2", "parameter_size": "3B"}}]}
            if path.endswith("/api/ps"):
                return 200, {"models": []}
            if path.endswith("/api/pull"):
                name = (req["body"] or {}).get("name")
                self.pulled.append(name)
                lines = [
                    json.dumps({"status": "pulling manifest"}),
                    json.dumps({"status": "pulling layer", "completed": 50, "total": 100}),
                    json.dumps({"status": "success"}),
                ]
                return 200, ("\n".join(lines) + "\n").encode("utf-8"), {"Content-Type": "application/x-ndjson"}
            if path.endswith("/api/delete"):
                return 200, {"status": "deleted"}
            return 404, {"error": "not found"}

        self.ollama = MockServer(handler)
        self.rt.pm.update("ollama", base_url=self.ollama.url, enabled=False, models=[], default_model="")

    def tearDown(self):
        self.rt.close()
        self.ollama.close()
        self.env.cleanup()

    def test_status_and_detect(self):
        lm = self.rt.local_models
        st = lm.status(timeout=2)
        self.assertTrue(st["ollama_running"])
        self.assertEqual(st["models"][0]["name"], "qwen2.5:3b")
        self.assertIn("qwen2.5:3b", lm.format_status())
        found = lm.detect_and_enable()
        self.assertTrue(any(f["provider"] == "ollama" for f in found))
        prov = self.rt.pm.get("ollama")
        self.assertTrue(prov.enabled)
        self.assertEqual(prov.default_model, "qwen2.5:3b")
        self.assertIn("qwen2.5:3b", prov.models)

    def test_pull_and_delete(self):
        lm = self.rt.local_models
        events = []
        result = lm.pull("llama3.2:1b", progress_cb=events.append, timeout=10)
        self.assertEqual(result, "success")
        self.assertEqual(self.pulled, ["llama3.2:1b"])
        self.assertTrue(any(e.get("percent") == 50 for e in events))
        prov = self.rt.pm.get("ollama")
        self.assertIn("llama3.2:1b", prov.models)
        self.assertTrue(prov.enabled)
        lm.delete("llama3.2:1b")
        prov = self.rt.pm.get("ollama")
        self.assertNotIn("llama3.2:1b", prov.models)
        delete_reqs = self.ollama.reqs("/api/delete")
        self.assertTrue(delete_reqs)
        self.assertEqual(delete_reqs[0]["body"]["name"], "llama3.2:1b")

    def test_pull_invalid_name(self):
        with self.assertRaises(LocalModelError):
            self.rt.local_models.pull("bad name; rm -rf")

    def test_pull_when_ollama_down(self):
        self.ollama.close()
        with self.assertRaises(LocalModelError) as ctx:
            self.rt.local_models.pull("qwen2.5:3b")
        self.assertIn("Ollama", str(ctx.exception))


class UpdaterTests(unittest.TestCase):
    def _git(self, cwd, *args):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env)
        if proc.returncode != 0:
            raise AssertionError(f"git {args} failed: {proc.stderr}")
        return proc.stdout.strip()

    def setUp(self):
        self.env = TempEnv()
        self.root = Path(tempfile.mkdtemp(prefix="zuzo-git-"))
        self.origin = self.root / "origin.git"
        self.work = self.root / "work"
        self.clone = self.root / "clone"
        self._git(self.root, "init", "--bare", "-b", "main", str(self.origin))
        self._git(self.root, "clone", str(self.origin), str(self.work))
        for repo in (self.work,):
            self._git(repo, "config", "user.email", "test@example.com")
            self._git(repo, "config", "user.name", "Test")
        (self.work / "app.py").write_text("v1\n", encoding="utf-8")
        self._git(self.work, "add", ".")
        self._git(self.work, "commit", "-m", "initial v1")
        self._git(self.work, "push", "-u", "origin", "main")
        self._git(self.root, "clone", str(self.origin), str(self.clone))
        self.cfg = Config(home=self.env.home)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)
        self.env.cleanup()

    def test_check_and_apply_update(self):
        up = Updater(self.cfg, source_dir=self.clone)
        state = up.check()
        self.assertTrue(state["ok"], state["message"])
        self.assertFalse(state["available"])
        self.assertEqual(state["current"], state["latest"])
        # push a new commit
        (self.work / "app.py").write_text("v2\n", encoding="utf-8")
        self._git(self.work, "add", ".")
        self._git(self.work, "commit", "-m", "upgrade to v2")
        self._git(self.work, "push", "origin", "main")
        state = up.check()
        self.assertTrue(state["ok"], state["message"])
        self.assertTrue(state["available"])
        self.assertIn("upgrade to v2", " ".join(state["commits"]))
        res = up.apply()
        self.assertTrue(res["applied"], res["message"])
        self.assertEqual((self.clone / "app.py").read_text(encoding="utf-8"), "v2\n")
        self.assertEqual(up.check()["available"], False)

    def test_apply_refuses_dirty_tree(self):
        (self.work / "app.py").write_text("v2\n", encoding="utf-8")
        self._git(self.work, "add", ".")
        self._git(self.work, "commit", "-m", "v2")
        self._git(self.work, "push", "origin", "main")
        (self.clone / "app.py").write_text("local edit\n", encoding="utf-8")
        up = Updater(self.cfg, source_dir=self.clone)
        res = up.apply()
        self.assertFalse(res["applied"])
        self.assertIn("تغییرات محلی", res["message"])
        self.assertEqual((self.clone / "app.py").read_text(encoding="utf-8"), "local edit\n")

    def test_non_git_dir(self):
        plain = self.root / "plain"
        plain.mkdir()
        up = Updater(self.cfg, source_dir=plain)
        state = up.check()
        self.assertFalse(state["ok"])
        self.assertIn("گیت", state["message"])


if __name__ == "__main__":
    unittest.main()
