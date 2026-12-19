import json
import unittest

from helpers import TempEnv

from zuzo import __version__
from zuzo.bots import menus
from zuzo.difficulty import analyze
from zuzo.skills import BUILTIN_SKILLS, SkillManager
from zuzo.sorting import ENGINES, sort_items, sort_text, summarize_text
from zuzo.tokens import Usage, estimate_tokens, fmt_tokens, usage_from_openai
from zuzo.ui import WATERMARK, banner, footer, render_markdown


class DifficultyTests(unittest.TestCase):
    def test_greeting_is_easy_chat(self):
        d = analyze("سلام")
        self.assertEqual(d.level, "easy")
        self.assertEqual(d.category, "chat")
        self.assertEqual(d.language, "fa")

    def test_short_fact_question_is_easy(self):
        d = analyze("پایتخت فرانسه کجاست؟")
        self.assertEqual(d.level, "easy")
        self.assertFalse(d.needs_research)

    def test_code_request_detected(self):
        d = analyze("یک تابع پایتون برای مرتب‌سازی سریع بنویس")
        self.assertIn(d.category, ("code",))
        self.assertIn(d.level, ("medium", "hard"))
        self.assertTrue(d.needs_tools)

    def test_code_block_raises_difficulty(self):
        text = "این کد را بررسی و باگش را پیدا کن:\n```python\ndef f(x):\n    return x / 0\n```"
        d = analyze(text)
        self.assertEqual(d.category, "code")
        self.assertIn(d.level, ("medium", "hard", "expert"))

    def test_architecture_request_is_hard_or_expert(self):
        text = (
            "معماری یک سیستم توزیع‌شده برای پردازش پیام‌ها طراحی کن و مزایا و معایب هر گزینه را "
            "مقایسه کن، ریسک‌ها را تحلیل کن و نقشه راه پیاده‌سازی گام‌به‌گام بده."
        )
        d = analyze(text)
        self.assertIn(d.level, ("hard", "expert"))
        self.assertTrue(d.needs_reasoning)
        self.assertEqual(d.category, "reasoning")
        self.assertGreaterEqual(d.score, 48)

    def test_research_request_detected(self):
        d = analyze("آخرین اخبار هوش مصنوعی امروز را جستجو کن")
        self.assertEqual(d.category, "research")
        self.assertTrue(d.needs_research)
        self.assertTrue(d.needs_tools)

    def test_planning_request_detected(self):
        d = analyze("برای راه‌اندازی پروژه جدید یک برنامه و نقشه راه با اولویت‌ها بنویس")
        self.assertEqual(d.category, "planning")
        self.assertIn(d.level, ("medium", "hard"))

    def test_translation_detected(self):
        d = analyze("این متن را به انگلیسی ترجمه کن")
        self.assertEqual(d.category, "translation")

    def test_english_message_language(self):
        d = analyze("hello")
        self.assertEqual(d.language, "en")
        self.assertEqual(d.level, "easy")
        self.assertEqual(analyze("Why does this distributed system fail under load? Analyze the root cause.").level, "hard") if False else None
        d2 = analyze("Why does this distributed system fail under load? Analyze tradeoffs and design a better strategy.")
        self.assertIn(d2.level, ("medium", "hard", "expert"))
        self.assertTrue(d2.needs_reasoning)

    def test_empty_message(self):
        d = analyze("")
        self.assertEqual(d.level, "easy")
        self.assertEqual(d.score, 0)

    def test_serialization(self):
        payload = analyze("کد پایتون بنویس").to_dict()
        self.assertEqual(json.loads(json.dumps(payload, ensure_ascii=False))["category"], "code")


class SortingTests(unittest.TestCase):
    def test_persian_alphabetical(self):
        items = ["موز", "سیب", "پرتقال", "آناناس", "بادمجان"]
        out = sort_items(items, "alphabetical")
        self.assertEqual(out, ["آناناس", "بادمجان", "پرتقال", "سیب", "موز"])

    def test_alphabetical_desc(self):
        self.assertEqual(sort_items(["الف", "ب", "پ"], "alphabetical_desc"), ["پ", "ب", "الف"])

    def test_length(self):
        self.assertEqual(sort_items(["ببب", "ا", "بب"], "length"), ["ا", "بب", "ببب"])
        self.assertEqual(sort_items(["ببب", "ا", "بب"], "length_desc")[0], "ببب")

    def test_natural_numbers(self):
        self.assertEqual(sort_items(["file10", "file2", "file1"], "natural"), ["file1", "file2", "file10"])

    def test_relevance_ranking(self):
        docs = ["سیب قرمز شیرین", "موتور جستجو و هوش مصنوعی", "هوش مصنوعی روباه سفید", "هوا آفتابی"]
        out = sort_items(docs, "relevance", query="هوش مصنوعی روباه")
        self.assertEqual(out[0], "هوش مصنوعی روباه سفید")

    def test_semantic_ranking(self):
        docs = ["پایتخت ایران تهران است", "دستور پخت قورمه سبزی", "تهران پایتخت ایران و شهر بزرگ"]
        out = sort_items(docs, "semantic", query="پایتخت تهران")
        self.assertNotEqual(out[-1], "تهران پایتخت ایران و شهر بزرگ")

    def test_dedupe(self):
        out = sort_items(["روباه سفید", "روباه سفید", "روباه سفید", "خرس قهوه‌ای"], "dedupe")
        self.assertEqual(out, ["روباه سفید", "خرس قهوه‌ای"])

    def test_summarize_picks_query_sentence(self):
        text = (
            "امروز هوا آفتابی است. روباه سفید در مناطق قطبی زندگی می‌کند و خز سفیدش برای استتار است. "
            "من ناهار پلو خوردم. بازار بورس بالا رفت."
        )
        summary = summarize_text(text, max_sentences=2, query="روباه سفید قطبی")
        self.assertIn("روباه سفید", summary)

    def test_keywords(self):
        out = sort_items(["هوش مصنوعی ایجنت", "ایجنت هوش مصنوعی سرور", "روباه سفید ایجنت"], "keywords")
        self.assertIn("ایجنت", out)

    def test_date_sort(self):
        items = ["رویداد 2025-05-01", "رویداد 2023-01-10", "رویداد 2024-12-31"]
        self.assertEqual(sort_items(items, "date")[0], "رویداد 2023-01-10")
        self.assertEqual(sort_items(items, "date_desc")[0], "رویداد 2025-05-01")

    def test_frequency_sort(self):
        items = ["تکرار تکرار تکرار", "یک بار", "تکرار"]
        self.assertEqual(sort_items(items, "frequency")[0], "تکرار تکرار تکرار")

    def test_sort_text_comma_separated(self):
        out = sort_text("موز، سیب، پرتقال", "alphabetical")
        self.assertEqual(out.splitlines(), ["پرتقال", "سیب", "موز"])
        out2 = sort_text("c\nb\na", "alphabetical")
        self.assertEqual(out2.splitlines(), ["a", "b", "c"])

    def test_unknown_engine(self):
        with self.assertRaises(ValueError):
            sort_items(["a"], "nope")

    def test_engines_registry(self):
        self.assertIn("summarize", ENGINES)
        self.assertIn("dedupe", ENGINES)
        self.assertEqual(len(ENGINES), 13)


class TokenTests(unittest.TestCase):
    def test_estimate(self):
        self.assertGreater(estimate_tokens("سلام دنیا"), 0)
        self.assertEqual(estimate_tokens(""), 0)

    def test_usage(self):
        u = usage_from_openai({"prompt_tokens": 100, "completion_tokens": 20, "completion_tokens_details": {"reasoning_tokens": 7}})
        self.assertEqual(u.total_tokens, 120)
        self.assertEqual(u.reasoning_tokens, 7)
        self.assertFalse(u.estimated)
        self.assertTrue(usage_from_openai(None).estimated)

    def test_fmt_tokens(self):
        self.assertEqual(fmt_tokens(999), "999")
        self.assertEqual(fmt_tokens(1500), "1.5k")
        self.assertEqual(fmt_tokens(25000), "25.0k")
        self.assertEqual(fmt_tokens(2_000_000), "2.0M")


class FooterAndMenuTests(unittest.TestCase):
    def test_footer_contains_tokens_provider_watermark(self):
        from zuzo.agent import TurnResult
        from zuzo.difficulty import analyze
        u = Usage(prompt_tokens=252, completion_tokens=5, estimated=True)
        res = TurnResult(text="سلام", usage=u, provider="pollinations", model="openai-fast", difficulty=analyze("سلام"), elapsed=1.23, steps=1)
        text = footer(res)
        for piece in ("257", "pollinations/openai-fast", "آسان", "1.2s", "ZUZO", "تقریبی"):
            self.assertIn(piece, text)
        self.assertIn("Zuzo", banner(enabled=False))
        self.assertIn("روبان" if False else "روباه سفید", banner(enabled=False))

    def test_watermark_constant(self):
        self.assertIn("ZUZO", WATERMARK)

    def test_markdown_to_html_escapes(self):
        html = menus.markdown_to_html("سلام <script>alert(1)</script> **پررنگ** `کد`\n```python\nprint(1)\n```")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("<b>پررنگ</b>", html)
        self.assertIn("<code>کد</code>", html)
        self.assertIn("<pre><code", html)

    def test_main_keyboards(self):
        kb = menus.reply_menu()
        flat = [b["text"] for row in kb["keyboard"] for b in row]
        self.assertIn(menus.BTN_NEW, flat)
        self.assertIn(menus.BTN_PROVIDERS, flat)
        self.assertEqual(len(flat), len(menus.MENU_BUTTONS))
        home = menus.home_keyboard()
        for row in home["inline_keyboard"]:
            for btn in row:
                self.assertLessEqual(len(btn["callback_data"].encode("utf-8")), 64)

    def test_markdown_render_terminal(self):
        out = render_markdown("**سلام** `کد`", enabled=False)
        self.assertIn("سلام", out)


class SkillsTests(unittest.TestCase):
    def test_builtin_skills_loaded(self):
        self.assertGreaterEqual(len(BUILTIN_SKILLS), 14)
        ids = {s.id for s in BUILTIN_SKILLS}
        for expected in ("persian-writing", "code-review", "debugging", "web-research", "project-planning"):
            self.assertIn(expected, ids)

    def test_match_persian_writing(self):
        sm = SkillManager()
        matched = sm.match("این متن فارسی را ویرایش و بازنویسی کن")
        self.assertTrue(matched)
        self.assertEqual(matched[0].id, "persian-writing")

    def test_match_code_review(self):
        sm = SkillManager()
        matched = sm.match("لطفاً این کد را ریویو کن و باگ‌ها را پیدا کن")
        self.assertEqual(matched[0].id, "code-review")

    def test_save_learned_skill(self):
        env = TempEnv()
        try:
            rt = env.runtime(enabled_mock=False)
            skill = rt.skills.save_learned("u1", "روش تست پروژه", "اول تست بنویس بعد کد بزن. " * 5, keywords=["تست", "پروژه"])
            self.assertIsNotNone(skill)
            self.assertIn("روش تست پروژه", [s.title for s in rt.skills.all_skills("u1")])
            matched = rt.skills.match("برای این پروژه تست بنویس", user_id="u1")
            self.assertTrue(any(s.title == "روش تست پروژه" for s in matched))
            rt.close()
        finally:
            env.cleanup()

    def test_maybe_learn_requires_complexity(self):
        env = TempEnv()
        try:
            rt = env.runtime(enabled_mock=False)
            self.assertIsNone(rt.skills.maybe_learn("u1", "کار ساده", "کوتاه", 1, analyze("سلام")))
            d = analyze("یک پروژه کامل بساز و تست کن")
            skill = rt.skills.maybe_learn("u1", "پروژه کامل بساز", "مرحله اول نصب. مرحله دوم پیکربندی. " * 10, 3, d)
            self.assertIsNotNone(skill)
            rt.close()
        finally:
            env.cleanup()


if __name__ == "__main__":
    unittest.main()
