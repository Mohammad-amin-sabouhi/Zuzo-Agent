import os
import subprocess
import sys
import unittest

from helpers import ROOT, OpenAIMock, TempEnv

from zuzo.config import Config


class CliTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.mock = OpenAIMock()
        rt = self.env.runtime(enabled_mock=True, mock=self.mock)
        rt.close()

    def tearDown(self):
        self.mock.close()
        self.env.cleanup()

    def run_cli(self, *args, home=None, stdin_data=None, timeout=40):
        env = dict(os.environ)
        for key in list(env):
            if key.startswith("ZUZO_"):
                env.pop(key)
        env["PYTHONPATH"] = str(ROOT / "src")
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        cmd = [sys.executable, "-m", "zuzo", "--home", str(home or self.env.home), *args]
        return subprocess.run(
            cmd, cwd=str(ROOT), env=env, input=stdin_data, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )

    def test_launcher_script_version(self):
        env = dict(os.environ, NO_COLOR="1")
        proc = subprocess.run([str(ROOT / "zuzo"), "--version"], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Zuzo 1.0.0", proc.stdout)

    def test_ask_one_shot(self):
        self.mock.push({"text": "سلام از روباه سفید", "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42}})
        proc = self.run_cli("ask", "سلام")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("سلام از روباه سفید", proc.stdout)
        self.assertIn("42", proc.stdout)
        self.assertIn("mock/mock-fast", proc.stdout)
        self.assertIn("ZUZO", proc.stdout)
        self.assertIn("توکن", proc.stdout)
        self.assertEqual(len(self.mock.requests), 1)
        self.assertEqual(self.mock.requests[0]["messages"][-1]["content"], "سلام")

    def test_ask_with_thinking_flag(self):
        self.mock.push({"text": "<think>فکر مخفی</think>\nپاسخ عمیق", "usage": {"prompt_tokens": 5, "completion_tokens": 5}})
        proc = self.run_cli("ask", "--deep", "یک سوال سخت")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("پاسخ عمیق", proc.stdout)
        self.assertIn("دارای تفکر", proc.stdout)

    def test_ask_unknown_model_falls_back(self):
        self.mock.push({"text": "جواب"})
        proc = self.run_cli("ask", "--model", "mock/mock-strong", "سلام")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.mock.requests[0]["model"], "mock-strong")

    def test_ask_without_provider_fails_cleanly(self):
        home2 = self.env.root / "empty-home"
        cfg = Config(home=home2)
        cfg.set("providers.pollinations.enabled", False)
        proc = self.run_cli("ask", "سلام", home=home2)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("پرووایدر", proc.stderr)

    def test_interactive_chat_with_commands(self):
        self.mock.push({"text": "سلام! من Zuzo هستم.", "usage": {"prompt_tokens": 20, "completion_tokens": 10}})
        script = "سلام\n/think on\n/sort alphabetical | موز، سیب، پرتقال\n/status\n/exit\n"
        proc = self.run_cli(stdin_data=script)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("Z U Z O", out)
        self.assertIn("سلام! من Zuzo هستم.", out)
        self.assertIn("توکن", out)
        self.assertIn("RUZO" if False else "ZUZO", out)
        self.assertIn("حالت تفکر → on", out)
        self.assertIn("پرتقال", out)
        self.assertLess(out.index("پرتقال"), out.index("سیب"))
        self.assertIn("وضعیت Zuzo", out)
        self.assertIn("خداحافظ", out)
        # thinking mode persisted
        cfg = Config(home=self.env.home)
        self.assertEqual(cfg.get("thinking"), "on")

    def test_interactive_slash_commands_memory_and_tasks(self):
        script = "\n".join([
            "/remember سرور من اوبونتو است",
            "/memory",
            "/plan" if False else "/tasks",
            "/tokens",
            "/help",
            "/banner",
            "/model mock/mock-fast",
            "/model auto",
            "/providers",
            "/local status",
            "/about",
            "/exit",
        ]) + "\n"
        proc = self.run_cli(stdin_data=script, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("به حافظه بلندمدت سپرده شد", out)
        self.assertIn("سرور من اوبونتو است", out)
        self.assertIn("مصرف توکن", out)
        self.assertIn("راهنمای Zuzo", out)
        self.assertIn("مدل ثابت شد", out)
        self.assertIn("مسیریابی هوشمند فعال شد", out)
        self.assertIn("پرووایدرها", out)
        self.assertIn("Ollama", out)
        self.assertIn("Zuzo — ایجنت هوش مصنوعی سروری", out)
        self.assertIn("Z U Z O", out)
        cfg = Config(home=self.env.home)
        self.assertTrue(any("اوبونتو" in m["value"] for m in __import__("zuzo.store", fromlist=["Store"]).Store(self.env.home / "zuzo.db").list_memory("local")))

    def test_sort_cli(self):
        proc = self.run_cli("sort", "alphabetical", "موز، سیب، پرتقال")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines(), ["پرتقال", "سیب", "موز"])
        proc2 = self.run_cli("sort", "natural", "file10\\nfile2\\nfile1")
        self.assertEqual(proc2.stdout.strip().splitlines(), ["file1", "file2", "file10"])
        proc3 = self.run_cli("sort", "relevance", "سیب قرمز\\nموتور جستجو\\nهوش مصنوعی روباه سفید", "--query", "هوش مصنوعی روباه")
        self.assertEqual(proc3.stdout.strip().splitlines()[0], "هوش مصنوعی روباه سفید")
        proc4 = self.run_cli("sort", "list")
        self.assertIn("relevance", proc4.stdout)
        proc5 = self.run_cli("sort", "nope", "x")
        self.assertEqual(proc5.returncode, 2)

    def test_provider_management_cli(self):
        proc = self.run_cli("provider", "list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("mock", proc.stdout)
        self.assertIn("pollinations", proc.stdout)
        self.assertIn("هوشمند", proc.stdout)
        proc = self.run_cli("model", "mock/mock-fast")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ثابت شد", proc.stdout)
        cfg = Config(home=self.env.home)
        self.assertEqual(cfg.get("routing.mode"), "pinned")
        self.assertEqual(cfg.get("routing.pinned_provider"), "mock")
        proc = self.run_cli("provider", "list")
        self.assertIn("دستی", proc.stdout)
        proc = self.run_cli("model", "auto")
        self.assertIn("هوشمند", proc.stdout)
        proc = self.run_cli("provider", "add", "--name", "New Prov", "--url", self.mock.base_url, "--model", "m-x", "--key", "secret", "--type", "openai")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ساخته شد", proc.stdout)
        cfg = Config(home=self.env.home)
        self.assertEqual(cfg.get("providers.new-prov.default_model"), "m-x")
        proc = self.run_cli("provider", "test", "new-prov")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_cli("provider", "disable", "new-prov")
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(Config(home=self.env.home).get("providers.new-prov.enabled"))
        proc = self.run_cli("provider", "remove", "new-prov")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("حذف شد", proc.stdout)
        proc = self.run_cli("provider", "test", "does-not-exist")
        self.assertEqual(proc.returncode, 1)
        proc = self.run_cli("provider", "add", "--name", "bad", "--url", "ftp://x", "--model", "m")
        self.assertNotEqual(proc.returncode, 0)

    def test_models_cli(self):
        proc = self.run_cli("models", "status")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Ollama", proc.stdout)
        proc = self.run_cli("models", "pull", "some-model")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Ollama", proc.stderr + proc.stdout)

    def test_tasks_memory_skills_status_doctor_cli(self):
        proc = self.run_cli("tasks", "add", "--title", "پروژه تست", "--step", "گام اول", "--step", "گام دوم")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ساخته شد", proc.stdout)
        proc = self.run_cli("tasks", "list")
        self.assertIn("پروژه تست", proc.stdout)
        self.assertIn("گام اول", proc.stdout)
        proc = self.run_cli("tasks", "done", "--id", "1")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("انجام شد", proc.stdout)
        proc = self.run_cli("tasks", "list")
        self.assertIn("[done]", proc.stdout)
        proc = self.run_cli("tasks", "del", "--id", "1")
        self.assertIn("حذف شد", proc.stdout)
        proc = self.run_cli("memory", "add", "name", "Ali")
        self.assertIn("ذخیره شد", proc.stdout)
        proc = self.run_cli("memory", "list")
        self.assertIn("name: Ali", proc.stdout)
        proc = self.run_cli("memory", "del", "name")
        self.assertIn("حذف شد", proc.stdout)
        proc = self.run_cli("skills")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("persian-writing", proc.stdout)
        proc = self.run_cli("skills", "ویرایش", "متن", "فارسی")
        self.assertIn("persian-writing", proc.stdout)
        proc = self.run_cli("tokens")
        self.assertIn("مصرف", proc.stdout)
        proc = self.run_cli("status")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Zuzo", proc.stdout)
        self.assertIn("mock", proc.stdout)
        proc = self.run_cli("doctor")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("سلامت", proc.stdout)
        self.assertIn("mock", proc.stdout)
        self.assertIn("SQLite", proc.stdout)

    def test_setup_and_errors(self):
        proc = self.run_cli("setup", stdin_data="")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("راه‌اندازی", proc.stdout)
        proc = self.run_cli("serve")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("هیچ بات", proc.stdout)
        proc = self.run_cli("bot", "telegram")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("توکن", proc.stdout)
        proc = self.run_cli("login", stdin_data="")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("login telegram", proc.stderr)


if __name__ == "__main__":
    unittest.main()
