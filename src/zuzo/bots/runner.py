"""Run Telegram and Bale bots, alone or together from one command."""
from __future__ import annotations

import sys
import threading
import time

from ..ui import banner, c
from .api import BotAPI
from .handlers import BotApp


def bot_ready(rt, platform: str) -> bool:
    bot = rt.cfg.get(f"bots.{platform}", {}) or {}
    return bool(bot.get("token"))


def build_bot_app(rt, platform: str) -> BotApp:
    token = str(rt.cfg.get(f"bots.{platform}.token", "") or "").strip()
    if not token:
        raise RuntimeError(
            f"توکن بات {platform} تنظیم نشده است. "
            f"با `./zuzo login {platform}` یا `./zuzo login` آن را مرحله‌به‌مرحله وصل کن."
        )
    base = rt.cfg.get(f"bots.{platform}.api_base") or None
    api = BotAPI(platform, token, base_url=base)
    return BotApp(rt, platform, api)


def run_bot(rt, platform: str) -> int:
    try:
        app = build_bot_app(rt, platform)
    except RuntimeError as exc:
        print(c(f"❌ {exc}", "red"))
        return 1
    print(banner())
    print(c(f"  🤖 اجرای بات {platform} — خروج: Ctrl+C", "green"))
    try:
        app.run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
    print(c("\n🦊 بات متوقف شد.", "gold"))
    return 0


def serve_all(rt) -> int:
    platforms = [p for p in ("telegram", "bale") if bot_ready(rt, p) and (rt.cfg.get(f"bots.{p}.enabled", True) or bot_ready(rt, p))]
    if not platforms:
        print(c("⚠️ هیچ بات متصلی وجود ندارد.", "gold"))
        print("۱) با دستور زیر بات تلگرام یا بله را وصل کن:")
        print(c("   ./zuzo login telegram   |   ./zuzo login bale", "ice"))
        print("۲) بعد دوباره اجرا کن:")
        print(c("   ./zuzo serve", "ice"))
        print(c("\n🦊 یا همین حالا در ترمینال چت کن: ./zuzo", "dim"))
        return 1

    print(banner())
    apps: list[BotApp] = []
    threads: list[threading.Thread] = []
    for p in platforms:
        try:
            app = build_bot_app(rt, p)
        except Exception as exc:
            print(c(f"  ❌ {p}: {exc}", "red"))
            continue
        apps.append(app)
        t = threading.Thread(target=app.run_forever, name=f"zuzo-{p}", daemon=True)
        t.start()
        threads.append(t)
        icon = "✈️" if p == "telegram" else "💬"
        print(c(f"  {icon} سرویس بات {p} در حال اجراست", "green"))
    if not apps:
        return 1
    print(c("  🦊 Zuzo آماده است. برای توقف Ctrl+C را بزن.", "white"))
    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.5)
    except KeyboardInterrupt:
        print(c("\n⏹ در حال توقف سرویس‌ها…", "gold"))
        for app in apps:
            app.stop()
        for t in threads:
            t.join(timeout=3)
    print(c("🦊 Zuzo متوقف شد.", "orange"))
    return 0
