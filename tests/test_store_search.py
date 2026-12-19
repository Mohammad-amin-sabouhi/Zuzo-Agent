import json
import unittest
from unittest.mock import patch

from helpers import TempEnv

from zuzo import http
from zuzo.accounts import (
    AccountManager, BaleSafirWizard, BotLoginWizard, TelegramUserWizard,
    normalize_bale_phone,
)
from zuzo.bots.api import BotAPI, split_text
from zuzo.search import (
    SearchResponse, SearchResult, fetch_url, format_results, search_duckduckgo,
    search_wikipedia, search_mojeek, web_search,
)
from zuzo.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.store = Store(self.env.home / "test.db")

    def tearDown(self):
        self.store.close()
        self.env.cleanup()

    def test_sessions_and_messages(self):
        sid = self.store.new_session("telegram", "u1")
        self.assertTrue(sid)
        self.store.add_message(sid, "user", "سلام روباه سفید")
        self.store.add_message(sid, "assistant", "سلام! در خدمتم", thinking="فکر کردم", provider="p", model="m", tokens_prompt=10, tokens_completion=5)
        self.store.set_session_title(sid, "گفتگوی آزمایشی")
        msgs = self.store.get_messages(sid)
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        self.assertEqual(msgs[1]["thinking"], "فکر کردم")
        sessions = self.store.list_sessions("u1")
        self.assertEqual(sessions[0]["id"], sid)
        self.assertEqual(sessions[0]["message_count"], 2)
        self.assertEqual(sessions[0]["title"], "گفتگوی آزمایشی")
        self.store.clear_session(sid)
        self.assertEqual(self.store.get_messages(sid), [])

    def test_session_search_fts_and_fallback(self):
        s1 = self.store.new_session("cli", "u1")
        s2 = self.store.new_session("cli", "u2")
        self.store.add_message(s1, "user", "دستور نصب روباه سفید روی سرور اوبونتو چیست")
        self.store.add_message(s2, "user", "دستور پخت قورمه سبزی")
        results = self.store.session_search("روباه سفید", user_id="u1", limit=5)
        self.assertTrue(any("روباه" in r["snippet"] for r in results))
        self.assertTrue(all(r["session_id"] == s1 for r in results))
        self.assertEqual(self.store.session_search(""), [])
        # No results for unrelated query
        self.assertEqual(self.store.session_search("zzzznonexistent", user_id="u1"), [])

    def test_memory_crud(self):
        self.store.set_memory("u1", "نام", "علی", "manual")
        self.store.set_memory("u1", "نام", "علی رضایی", "manual")
        self.assertEqual(self.store.get_memory("u1", "نام"), "علی رضایی")
        self.assertEqual(len(self.store.list_memory("u1")), 1)
        self.assertIsNone(self.store.get_memory("u2", "نام"))
        self.assertTrue(self.store.delete_memory("u1", "نام"))
        self.assertFalse(self.store.delete_memory("u1", "نام"))

    def test_tasks_and_steps(self):
        tid = self.store.create_task("u1", "راه‌اندازی سرور", steps=["خرید سرور", "۲. نصب لینوکس", "- پیکربندی"], priority=1)
        task = self.store.get_task(tid)
        self.assertEqual(len(task["plan"]), 3)
        self.assertEqual(task["status"], "open")
        task = self.store.set_task_step(tid, 0, True)
        self.assertEqual(task["status"], "in_progress")
        self.assertTrue(task["plan"][0]["done"])
        self.store.set_task_step(tid, 1, True)
        task = self.store.set_task_step(tid, 2, True)
        self.assertEqual(task["status"], "done")
        self.assertEqual(len(self.store.list_tasks("u1", status="done")), 1)
        updated = self.store.update_task(tid, title="عنوان جدید", priority=5)
        self.assertEqual(updated["title"], "عنوان جدید")
        self.assertTrue(self.store.delete_task(tid))
        self.assertIsNone(self.store.get_task(tid))

    def test_usage_summary(self):
        from zuzo.tokens import Usage
        self.store.record_usage(Usage(100, 20, 5), user_id="u1", platform="cli", provider="p1", model="m1")
        self.store.record_usage(Usage(50, 10), user_id="u1", platform="telegram", provider="p2", model="m2")
        self.store.record_usage(Usage(10, 5), user_id="u2", platform="cli", provider="p1", model="m1")
        s = self.store.usage_summary("u1", hours=24)
        self.assertEqual(s["calls"], 2)
        self.assertEqual(s["total_tokens"], 180)
        self.assertEqual(s["prompt_tokens"], 150)
        self.assertEqual(s["completion_tokens"], 30)
        self.assertEqual(s["all_time_tokens"], 195)
        self.assertEqual(len(s["by_provider"]), 2)
        self.assertEqual(self.store.tokens_last_24h("u1"), 180)

    def test_user_skills(self):
        self.store.save_user_skill("u1", "مهارت تست", "توضیح", "وقتی تست", ["تست"], "متن")
        rows = self.store.list_user_skills("u1")
        self.assertEqual(rows[0]["title"], "مهارت تست")
        self.assertEqual(rows[0]["keywords"], ["تست"])
        self.assertTrue(self.store.delete_user_skill(rows[0]["id"]))

    def test_kv(self):
        self.store.kv_set("key", "value")
        self.assertEqual(self.store.kv_get("key"), "value")
        self.assertEqual(self.store.kv_get("missing", "def"), "def")


class SearchTests(unittest.TestCase):
    DDG_HTML = """
    <html><body>
    <div class="result results_links web-result">
      <h2 class="result__title"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Ffox&rut=abc">White Fox Guide</a></h2>
      <a class="result__snippet" href="#">All about the <b>white fox</b> animal.</a>
    </div>
    <div class="result results_links web-result">
      <h2 class="result__title"><a rel="nofollow" class="result__a" href="https://example.org/arctic">Arctic Fox Facts</a></h2>
      <a class="result__snippet" href="#">Arctic fox in snow.</a>
    </div>
    </body></html>
    """
    WIKI_JSON = {
        "query": {"search": [
            {"title": "Arctic fox", "snippet": "<span class=\"searchmatch\">White fox</span> is a morph of the Arctic fox."},
            {"title": "White Fox (company)", "snippet": "A company."},
        ]}
    }
    MOJEEK_HTML = """
    <ul><li>
    <a class="ob" href="https://www.example.com/fox" title="x">White fox - Example</a>
    <p class="s">Facts about the white fox.</p>
    </li><li>
    <a class="ob" href="https://www.mojeek.com/result2" title="x">Another Fox Result</a>
    <p class="s">More about fox.</p>
    </li></ul>
    """

    def test_engine_parsers(self):
        def fake_request(method, url, **kwargs):
            if "duckduckgo.com/html" in url:
                return http.Response(200, {}, self.DDG_HTML.encode(), url)
            if "mojeek.com" in url:
                return http.Response(200, {}, self.MOJEEK_HTML.encode(), url)
            return http.Response(404, {}, b"", url)

        def fake_get_json(url, **kwargs):
            if "wikipedia.org" in url:
                return self.WIKI_JSON
            raise AssertionError("unexpected url " + url)

        with patch("zuzo.http.request", side_effect=fake_request), patch("zuzo.http.get_json", side_effect=fake_get_json):
            ddg = search_duckduckgo("white fox")
            self.assertEqual(len(ddg), 2)
            self.assertEqual(ddg[0].url, "https://example.com/fox")
            self.assertEqual(ddg[0].title, "White Fox Guide")
            self.assertIn("white fox", ddg[0].snippet)
            wiki = search_wikipedia("white fox")
            self.assertEqual(wiki[0].title, "Arctic fox")
            self.assertIn("en.wikipedia.org/wiki/Arctic_fox", wiki[0].url)
            self.assertNotIn("<span", wiki[0].snippet)
            moj = search_mojeek("white fox")
            self.assertEqual(moj[0].url, "https://www.example.com/fox")
            self.assertEqual(moj[1].title, "Another Fox Result")

    def test_aggregator_dedupes_and_ranks(self):
        def fake_request(method, url, **kwargs):
            if "duckduckgo.com/html" in url:
                return http.Response(200, {}, self.DDG_HTML.encode(), url)
            if "mojeek.com" in url:
                return http.Response(200, {}, self.MOJEEK_HTML.encode(), url)
            return http.Response(500, {}, b"err", url)

        def fake_get_json(url, **kwargs):
            if "wikipedia.org" in url:
                return self.WIKI_JSON
            raise RuntimeError("down")

        with patch("zuzo.http.request", side_effect=fake_request), patch("zuzo.http.get_json", side_effect=fake_get_json):
            resp = web_search("white fox", engines=["duckduckgo", "wikipedia", "mojeek"], max_results=8, timeout=3)
        self.assertIsInstance(resp, SearchResponse)
        self.assertGreaterEqual(len(resp.results), 4)
        urls = [r.url for r in resp.results]
        # example.com/fox appears in DDG and Mojeek → deduped
        self.assertEqual(sum(1 for u in urls if "example.com/fox" in u), 1)
        self.assertTrue(resp.engines_used)
        txt = format_results(resp)
        self.assertIn("🔍", txt)
        self.assertIn("White Fox Guide", txt)

    def test_aggregator_handles_all_failures(self):
        with patch("zuzo.http.request", side_effect=http.NetworkError("offline")), patch("zuzo.http.get_json", side_effect=http.NetworkError("offline")):
            resp = web_search("test", engines=["duckduckgo", "wikipedia"], timeout=1)
        self.assertEqual(resp.results, [])
        self.assertTrue(resp.errors)
        self.assertIn("نتیجه‌ای نداشت", format_results(resp))

    def test_empty_query(self):
        resp = web_search("   ")
        self.assertEqual(resp.results, [])
        self.assertTrue(resp.errors)

    def test_ssrf_guard(self):
        ok, reason = http.is_public_url("http://127.0.0.1:8080/secret")
        self.assertFalse(ok)
        self.assertTrue(reason)
        self.assertFalse(http.is_public_url("file:///etc/passwd")[0])
        self.assertFalse(http.is_public_url("http://localhost/admin")[0])
        with self.assertRaises(ValueError):
            fetch_url("http://127.0.0.1/secret")

    def test_fetch_url_extracts_text(self):
        page = "<html><head><title>صفحه تست</title><style>.x{color:red}</style></head><body><h1>سلام</h1><p>متن اصلی صفحه درباره روباه سفید.</p><script>alert(1)</script></body></html>"
        with patch("zuzo.http.is_public_url", return_value=(True, "")), patch("zuzo.http.request", return_value=http.Response(200, {"content-type": "text/html"}, page.encode(), "https://example.com/a")):
            out = fetch_url("https://example.com/a", max_chars=1000)
        self.assertEqual(out["title"], "صفحه تست")
        self.assertIn("متن اصلی صفحه", out["text"])
        self.assertNotIn("alert(1)", out["text"])
        self.assertNotIn("color:red", out["text"])


class HelperTests(unittest.TestCase):
    def test_split_text(self):
        chunks = split_text("line\n" * 2000, 100)
        self.assertTrue(all(len(c) <= 100 for c in chunks))
        self.assertGreater(len(chunks), 1)
        self.assertIn("line", "".join(chunks))

    def test_normalize_bale_phone(self):
        self.assertEqual(normalize_bale_phone("09121234567"), "989121234567")
        self.assertEqual(normalize_bale_phone("+98 912 123 4567"), "989121234567")
        self.assertEqual(normalize_bale_phone("9121234567"), "989121234567")
        self.assertEqual(normalize_bale_phone("989121234567"), "989121234567")

    def test_bot_api_rejects_missing_token(self):
        api = BotAPI("telegram", "")
        with self.assertRaises(Exception):
            api.get_me()


class FakeTelegramBackend:
    def __init__(self):
        self.calls = []
        self.need_password = True
        self.fail_code = False

    def send_code(self, api_id, api_hash, phone):
        self.calls.append(("send_code", api_id, api_hash, phone))

    def sign_in(self, code):
        self.calls.append(("sign_in", code))
        if code != "12345":
            from zuzo.accounts import AccountError
            raise AccountError("کد اشتباه")
        return not self.need_password

    def check_password(self, password):
        self.calls.append(("password", password))
        if password != "secret":
            from zuzo.accounts import AccountError
            raise AccountError("رمز اشتباه")


class AccountWizardTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        from zuzo.config import Config
        self.cfg = Config(home=self.env.home)

    def tearDown(self):
        self.env.cleanup()

    def test_bot_login_wizard(self):
        wizard = BotLoginWizard("telegram", self.cfg, verify_fn=lambda platform, token: (True, "@zuzo_bot"))
        self.assertIn("BotFather", wizard.first_prompt())
        msg = wizard.submit("123:abc")
        self.assertTrue(wizard.done)
        self.assertIn("@zuzo_bot", msg)
        self.assertEqual(self.cfg.get("bots.telegram.token"), "123:abc")
        self.assertTrue(self.cfg.get("bots.telegram.enabled"))

    def test_bot_login_wizard_rejects(self):
        wizard = BotLoginWizard("bale", self.cfg, verify_fn=lambda p, t: (False, "توکن نامعتبر"))
        msg = wizard.submit("bad")
        self.assertFalse(wizard.done)
        self.assertIn("توکن نامعتبر", msg)

    def test_telegram_user_wizard_with_fake_backend(self):
        backend = FakeTelegramBackend()
        wizard = TelegramUserWizard(self.cfg, backend=backend)
        self.assertIn("api_id", wizard.first_prompt())
        self.assertIn("عدد", wizard.submit("abc"))  # invalid
        self.assertIn("api_hash", wizard.submit("12345"))
        self.assertIn("شماره", wizard.submit("hash1234567890abcdef"))
        self.assertIn("کد", wizard.submit("+989121234567"))
        self.assertIn("رمز دو مرحله", wizard.submit("12345"))
        self.assertIn("رمز اشتباه", wizard.submit("wrong"))
        msg = wizard.submit("secret")
        self.assertTrue(wizard.done)
        self.assertIn("کامل شد", msg)
        saved = self.cfg.get("accounts.telegram_user")
        self.assertEqual(saved["api_id"], "12345")
        self.assertEqual(saved["phone"], "+989121234567")
        status = AccountManager(self.cfg, telegram_backend=backend).status("telegram")
        self.assertEqual(status["kind"], "user")

    def test_telegram_login_without_code(self):
        backend = FakeTelegramBackend()
        backend.need_password = False
        wizard = TelegramUserWizard(self.cfg, backend=backend)
        wizard.submit("12345")
        wizard.submit("hash1234567890abcdef")
        wizard.submit("+989121234567")
        msg = wizard.submit("12345")
        self.assertTrue(wizard.done)
        self.assertIn("کامل شد", msg)

    def test_bale_safir_wizard(self):
        wizard = BaleSafirWizard(self.cfg)
        wizard.submit("my-api-key-1234")
        msg = wizard.submit("98765")
        self.assertTrue(wizard.done)
        self.assertIn("سفیر", msg)
        self.assertEqual(self.cfg.get("accounts.bale_safir.bot_id"), "98765")
        status = AccountManager(self.cfg).status("bale")
        self.assertTrue(status["logged_in"])

    def test_send_bale_safir(self):
        self.cfg.set("accounts.bale_safir", {"api_key": "key123456", "bot_id": "555"})
        mgr = AccountManager(self.cfg, telegram_backend=FakeTelegramBackend())
        captured = {}

        def fake_post(url, payload, headers=None, timeout=25):
            captured.update({"url": url, "payload": payload, "headers": headers})
            return {"status": "ok"}

        with patch("zuzo.http.post_json", side_effect=fake_post):
            msg = mgr.send("bale", "09121234567", "سلام از Zuzo")
        self.assertIn("ارسال شد", msg)
        self.assertEqual(captured["url"], "https://safir.bale.ai/api/v3/send_message")
        self.assertEqual(captured["headers"]["api-access-key"], "key123456")
        self.assertEqual(captured["payload"]["phone_number"], "989121234567")
        self.assertEqual(captured["payload"]["bot_id"], 555)
        self.assertEqual(captured["payload"]["message_data"]["message"]["text"], "سلام از Zuzo")

    def test_send_bale_without_login_errors(self):
        mgr = AccountManager(self.cfg, telegram_backend=FakeTelegramBackend())
        with self.assertRaises(Exception):
            mgr.send("bale", "09121234567", "hi")


if __name__ == "__main__":
    unittest.main()
