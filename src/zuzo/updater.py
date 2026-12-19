"""One-click source updates from GitHub (git fast-forward only)."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Optional


class Updater:
    def __init__(self, cfg, source_dir: Optional[str | Path] = None):
        self.cfg = cfg
        self.repo = cfg.get("update.repo", "Mohammad-amin-sabouhi/Zuzo-Agent")
        self.branch = cfg.get("update.branch", "main")
        self.source_dir = Path(source_dir) if source_dir else Path(__file__).resolve().parents[2]

    def _git(self, args: list[str], timeout: int = 45) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_ASKPASS"] = "echo"
        return subprocess.run(
            ["git", *args], cwd=str(self.source_dir), capture_output=True, text=True,
            timeout=timeout, env=env,
        )

    def is_git_repo(self) -> bool:
        return (self.source_dir / ".git").exists()

    def current_commit(self) -> str:
        if not self.is_git_repo():
            return ""
        try:
            proc = self._git(["rev-parse", "--short", "HEAD"], timeout=10)
            return proc.stdout.strip() if proc.returncode == 0 else ""
        except Exception:
            return ""

    def _dirty_files(self) -> list[str]:
        try:
            proc = self._git(["status", "--porcelain"], timeout=10)
        except Exception:
            return []
        if proc.returncode != 0:
            return []
        ignored_prefixes = (".zuzo/",)
        files = []
        for line in proc.stdout.splitlines():
            if len(line) < 4:
                continue
            path = line[3:].strip()
            if path.startswith(ignored_prefixes):
                continue
            files.append(path)
        return files

    def check(self) -> dict:
        """Fetch remote and report whether a new version is available."""
        result = {
            "ok": False, "available": False, "current": "", "latest": "",
            "commits": [], "message": "",
        }
        if not self.is_git_repo():
            result["message"] = (
                "این نصب از گیت‌کلون نیست، پس بروزرسانی خودکار git در دسترس نیست. "
                "پروژه را با git clone دوباره بگیر یا سورس را دستی جایگزین کن."
            )
            return result
        if not self.repo:
            result["message"] = "مخزن بروزرسانی در تنظیمات مشخص نشده است."
            return result
        result["current"] = self.current_commit()
        try:
            fetch = self._git(["fetch", "--quiet", "origin", self.branch], timeout=45)
        except subprocess.TimeoutExpired:
            result["message"] = "اتصال به GitHub برای بررسی بروزرسانی طول کشید (timeout)."
            return result
        except Exception as exc:
            result["message"] = f"خطا در اجرای git: {exc}"
            return result
        if fetch.returncode != 0:
            result["message"] = "دریافت اطلاعات از GitHub ناموفق بود: " + (fetch.stderr or fetch.stdout).strip()[:300]
            return result
        remote_ref = f"origin/{self.branch}"
        rev = self._git(["rev-parse", "--short", remote_ref], timeout=10)
        if rev.returncode != 0:
            result["message"] = f"شاخه «{self.branch}» روی مخزن پیدا نشد."
            return result
        latest = rev.stdout.strip()
        result["latest"] = latest
        result["ok"] = True
        if latest == result["current"]:
            result["message"] = "✅ آخرین نسخه نصب است؛ بروزرسانی جدیدی وجود ندارد."
            return result
        log = self._git(["log", "--oneline", f"HEAD..{remote_ref}", "-n", "10"], timeout=10)
        result["commits"] = [ln.strip() for ln in log.stdout.splitlines() if ln.strip()]
        result["available"] = True
        result["message"] = f"🔄 نسخه جدید موجود است: {result['current']} ← {latest} ({len(result['commits'])} تغییر)"
        return result

    def apply(self) -> dict:
        """Pull the latest source with fast-forward only; never discard local changes."""
        state = self.check()
        if not state.get("ok"):
            state.update({"applied": False})
            return state
        if not state.get("available"):
            state.update({"applied": False})
            return state
        dirty = self._dirty_files()
        if dirty:
            state.update({
                "ok": False, "applied": False,
                "message": "⚠️ تغییرات محلی ذخیره‌نشده در سورس وجود دارد: "
                           + ", ".join(dirty[:6]) + ". برای جلوگیری از حذف کارت، بروزرسانی انجام نشد. "
                           "تغییرات را commit یا stash کن و دوباره تلاش کن.",
            })
            return state
        try:
            merge = self._git(["merge", "--ff-only", f"origin/{self.branch}"], timeout=60)
        except Exception as exc:
            state.update({"ok": False, "applied": False, "message": f"خطا در بروزرسانی: {exc}"})
            return state
        if merge.returncode != 0:
            state.update({
                "ok": False, "applied": False,
                "message": "بروزرسانی fast-forward ممکن نبود (شاخه محلی از مخزن جلوتر یا منشعب شده است). "
                           "با گیت دستی بررسی کن: " + (merge.stderr or merge.stdout).strip()[:200],
            })
            return state
        state["applied"] = True
        state["current"] = self.current_commit()
        state["message"] = (
            f"✅ سورس با موفقیت از GitHub بروزرسانی شد ({state['current']}). "
            "برای اعمال کامل، سرویس را دوباره اجرا کن: ./zuzo serve یا zuzo"
        )
        state["updated_at"] = time.time()
        return state
