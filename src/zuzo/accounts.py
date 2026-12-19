"""Step-by-step account connections for Telegram and Bale.

Bot accounts use a bot token from BotFather. User accounts:
  Telegram: personal account login with Telethon (optional dependency).
  Bale: organizational messaging via the official Safir API (api-access-key + bot_id).
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from . import http

TELEGRAM_API = "https://api.telegram.org"
BALE_API = "https://tapi.bale.ai"
SAFIR_URL = "https://safir.bale.ai/api/v3/send_message"


class AccountError(Exception):
    pass


class TelegramUserBackend:
    """Thin wrapper around Telethon, imported lazily so Zuzo has zero hard deps."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.client = None
        self._loop = None
        self._phone = ""
        self._phone_code_hash = ""
        self._needs_password = False
        self._pending_phone = ""

    def _run(self, coro):
        import asyncio
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
        return self._loop.run_until_complete(coro)

    def _import_telethon(self):
        try:
            from telethon import TelegramClient  # type: ignore
            from telethon.errors import SessionPasswordNeededError  # type: ignore
            return TelegramClient, SessionPasswordNeededError
        except Exception:
            raise AccountError(
                "برای ورود به اکانت شخصی تلگرام، پکیج telethon لازم است. "
                "روی سرور اجرا کن: pip install telethon"
            ) from None

    def _session_path(self) -> Path:
        acc = self.cfg.get("accounts.telegram_user", {}) or {}
        name = acc.get("session") or "telegram_user"
        self.cfg.accounts_dir.mkdir(parents=True, exist_ok=True)
        return self.cfg.accounts_dir / f"{name}"

    async def _connect(self, api_id: int, api_hash: str):
        TelegramClient, _ = self._import_telethon()
        client = TelegramClient(str(self._session_path()), int(api_id), str(api_hash))
        await client.connect()
        return client

    def send_code(self, api_id: str, api_hash: str, phone: str) -> None:
        async def _run():
            self.client = await self._connect(api_id, api_hash)
            sent = await self.client.send_code_request(phone)
            self._phone = phone
            self._phone_code_hash = getattr(sent, "phone_code_hash", "") or ""

        try:
            self._run(_run())
        except AccountError:
            raise
        except Exception as exc:
            raise AccountError(f"ارسال کد تأیید ناموفق بود: {exc}") from None

    def sign_in(self, code: str) -> bool:
        """Sign in with a code. Returns True when done, False when a 2FA password is needed."""
        _, SessionPasswordNeededError = self._import_telethon()

        async def _run():
            try:
                await self.client.sign_in(phone=self._phone, code=code, phone_code_hash=self._phone_code_hash)
                return True
            except SessionPasswordNeededError:
                return False

        try:
            return bool(self._run(_run()))
        except Exception as exc:
            msg = str(exc)
            if "password" in msg.lower():
                self._needs_password = True
                return False
            raise AccountError(f"کد تأیید پذیرفته نشد: {exc}") from None

    def check_password(self, password: str) -> None:
        async def _run():
            await self.client.sign_in(password=password)

        try:
            self._run(_run())
        except Exception as exc:
            raise AccountError(f"رمز دو مرحله‌ای پذیرفته نشد: {exc}") from None

    def disconnect(self) -> None:
        if self.client is not None:
            try:
                self._run(self.client.disconnect())
            except Exception:
                pass
            self.client = None

    def whoami(self, api_id: str, api_hash: str) -> str:
        async def _run():
            client = await self._connect(api_id, api_hash)
            try:
                me = await client.get_me()
                return f"@{me.username}" if getattr(me, "username", None) else str(getattr(me, "first_name", "user"))
            finally:
                await client.disconnect()

        try:
            return self._run(_run())
        except AccountError:
            raise
        except Exception as exc:
            raise AccountError(f"اتصال به اکانت تلگرام ناموفق بود: {exc}") from None

    def list_chats(self, api_id: str, api_hash: str, limit: int = 10) -> list[dict]:
        async def _run():
            client = await self._connect(api_id, api_hash)
            try:
                out = []
                async for dialog in client.iter_dialogs(limit=limit):
                    out.append({"id": dialog.id, "name": dialog.name, "username": getattr(dialog.entity, "username", "") or ""})
                return out
            finally:
                await client.disconnect()

        try:
            return self._run(_run())
        except AccountError:
            raise
        except Exception as exc:
            raise AccountError(f"دریافت گفتگوها ناموفق بود: {exc}") from None

    def send_message(self, api_id: str, api_hash: str, target: str, text: str) -> str:
        async def _run():
            client = await self._connect(api_id, api_hash)
            try:
                entity = target
                if re.fullmatch(r"-?\d+", str(target)):
                    entity = int(target)
                await client.send_message(entity, text)
                return f"✅ پیام از اکانت تلگرام به {target} ارسال شد."
            finally:
                await client.disconnect()

        try:
            return self._run(_run())
        except AccountError:
            raise
        except Exception as exc:
            raise AccountError(f"ارسال پیام تلگرام ناموفق بود: {exc}") from None


class AccountManager:
    def __init__(self, cfg, telegram_backend: Optional[TelegramUserBackend] = None):
        self.cfg = cfg
        self.telegram = telegram_backend or TelegramUserBackend(cfg)

    # ------------------------------------------------------------ status
    def status(self, platform: str = "telegram") -> dict:
        if platform == "telegram":
            acc = self.cfg.get("accounts.telegram_user", {}) or {}
            logged = bool(acc.get("phone") and acc.get("api_id") and (self.cfg.accounts_dir / f"{acc.get('session', 'telegram_user')}.session").exists())
            detail = f"{acc.get('phone', '')}" if logged else "متصل نیست"
            return {"platform": "telegram", "logged_in": logged, "detail": detail, "kind": "user"}
        acc = self.cfg.get("accounts.bale_safir", {}) or {}
        logged = bool(acc.get("api_key") and acc.get("bot_id"))
        return {"platform": "bale", "logged_in": logged, "detail": f"bot_id={acc.get('bot_id')}" if logged else "متصل نیست", "kind": "safir"}

    def all_status(self) -> list[dict]:
        bots = []
        for name in ("telegram", "bale"):
            b = self.cfg.get(f"bots.{name}", {}) or {}
            token = b.get("token", "")
            bots.append({
                "platform": name, "kind": "bot", "logged_in": bool(token),
                "detail": "توکن ثبت شده" if token else "توکن ثبت نشده", "enabled": bool(b.get("enabled")),
            })
        return bots + [self.status("telegram"), self.status("bale")]

    def _tg_user_cfg(self) -> dict:
        acc = self.cfg.get("accounts.telegram_user", {}) or {}
        if not acc.get("api_id") or not acc.get("api_hash"):
            raise AccountError("اکانت تلگرام متصل نیست. از /login → «اکانت شخصی تلگرام» وارد شو.")
        return acc

    def list_chats(self, platform: str = "telegram", limit: int = 10) -> list[dict]:
        if platform != "telegram":
            raise AccountError("فهرست گفتگوها فقط برای اکانت شخصی تلگرام پشتیبانی می‌شود.")
        acc = self._tg_user_cfg()
        return self.telegram.list_chats(acc["api_id"], acc["api_hash"], limit=limit)

    def send(self, platform: str, target: str, text: str) -> str:
        platform = (platform or "").lower()
        if not text:
            raise AccountError("متن پیام خالی است")
        if platform in ("telegram", "tg"):
            acc = self._tg_user_cfg()
            return self.telegram.send_message(acc["api_id"], acc["api_hash"], target, text)
        if platform in ("bale", "safir"):
            return self.send_bale_safir(target, text)
        raise AccountError("پلتفرم پشتیبانی‌نشده است. گزینه‌ها: telegram, bale")

    def send_bale_safir(self, phone: str, text: str) -> str:
        acc = self.cfg.get("accounts.bale_safir", {}) or {}
        if not acc.get("api_key") or not acc.get("bot_id"):
            raise AccountError("اکانت سفیر بله متصل نیست. از /login → «ارسال پیام بله (سفیر)» وارد شو.")
        phone = normalize_bale_phone(phone)
        payload = {
            "request_id": uuid.uuid4().hex[:16],
            "bot_id": int(acc["bot_id"]),
            "phone_number": phone,
            "message_data": {"message": {"text": text}},
        }
        try:
            data = http.post_json(SAFIR_URL, payload, headers={"api-access-key": str(acc["api_key"])}, timeout=25)
        except http.HTTPError as exc:
            raise AccountError(f"ارسال پیام بله ناموفق بود ({exc.status}): {exc.body[:200]}") from None
        except http.NetworkError as exc:
            raise AccountError(f"ارتباط با سرویس بله برقرار نشد: {exc}") from None
        if isinstance(data, dict) and data.get("error"):
            raise AccountError(f"سرویس بله خطا داد: {data.get('error')}")
        return f"✅ پیام از سرویس بله به {phone} ارسال شد."


def normalize_bale_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("0"):
        digits = "98" + digits[1:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "98" + digits
    elif not digits.startswith("98"):
        digits = "98" + digits
    return digits


# ------------------------------------------------------------------ wizards
class LoginWizard:
    """Generic step-by-step flow. submit(text) returns the next prompt or final message."""

    kind = "base"
    title = "ورود"

    def __init__(self):
        self.stage = 0
        self.data: dict[str, Any] = {}
        self.done = False
        self.error = ""

    def first_prompt(self) -> str:
        raise NotImplementedError

    def submit(self, text: str) -> str:
        raise NotImplementedError


def _verify_bot_token(platform: str, token: str) -> tuple[bool, str]:
    base = TELEGRAM_API if platform == "telegram" else BALE_API
    token = token.strip()
    if not re.match(r"^\d+:[A-Za-z0-9_-]{10,}$", token):
        return False, "فرمت توکن درست نیست. توکن از BotFather گرفته می‌شود (مثل 123456:ABC...)."
    try:
        data = http.get_json(f"{base}/bot{token}/getMe", timeout=20)
    except http.HTTPError as exc:
        return False, f"توکن رد شد ({exc.status}): {exc.body[:160]}"
    except http.NetworkError as exc:
        return False, f"اتصال به سرور {platform} برقرار نشد: {exc}"
    if isinstance(data, dict) and data.get("ok"):
        user = data.get("result") or {}
        return True, "@" + str(user.get("username") or user.get("first_name") or "bot")
    return False, "پاسخ نامعتبر از سرور پیام‌رسان."


class BotLoginWizard(LoginWizard):
    def __init__(self, platform: str, cfg, verify_fn: Optional[Callable[[str, str], tuple[bool, str]]] = None):
        super().__init__()
        self.platform = platform
        self.cfg = cfg
        self.verify_fn = verify_fn or _verify_bot_token
        self.kind = f"login_{platform}_bot"
        self.title = "اتصال بات " + ("تلگرام" if platform == "telegram" else "بله")
        self.username = ""

    def first_prompt(self) -> str:
        where = "BotFather@ در تلگرام" if self.platform == "telegram" else "BotFather@ در بله"
        return (
            "🤖 اتصال بات " + ("تلگرام" if self.platform == "telegram" else "بله") + "\n"
            f"۱) در {where} گفتگو کن و /newbot بفرست.\n"
            "۲) نام و نام کاربری بات را بساز.\n"
            "۳) توکنی که می‌دهد را همین‌جا بفرست.\n"
            "برای لغو /cancel را بفرست."
        )

    def submit(self, text: str) -> str:
        token = text.strip()
        ok, detail = self.verify_fn(self.platform, token)
        if not ok:
            self.error = detail
            return f"❌ {detail}\nدوباره توکن را بفرست یا /cancel بزن."
        self.username = detail
        self.cfg.set(f"bots.{self.platform}.token", token, save=False)
        self.cfg.set(f"bots.{self.platform}.enabled", True)
        self.cfg.save()
        self.done = True
        icon = "✈️" if self.platform == "telegram" else "💬"
        return (
            f"{icon} بات به‌خوبی متصل شد: {detail}\n"
            "توکن ذخیره شد و بات فعال گردید.\n"
            "اگر سرویس در حال اجراست با «./zuzo serve» بات شروع می‌شود.\n"
            "اولین پیامی که به بات بدهی، تو به‌عنوان مالک ثبت می‌شوی. برای تعیین مالک از قبل: /id"
        )


class TelegramUserWizard(LoginWizard):
    kind = "login_telegram_user"
    title = "ورود به اکانت شخصی تلگرام"

    def __init__(self, cfg, backend: Optional[TelegramUserBackend] = None):
        super().__init__()
        self.cfg = cfg
        self.backend = backend or TelegramUserBackend(cfg)

    def first_prompt(self) -> str:
        return (
            "👤 ورود به اکانت شخصی تلگرام (مرحله‌به‌مرحله)\n"
            "برای این کار به api_id و api_hash نیاز است:\n"
            "۱) به https://my.telegram.org برو و وارد شو.\n"
            "۲) API Development Tools را باز کن و یک اپ بساز.\n"
            "۳) عدد api_id را همین‌جا بفرست.\n"
            "برای لغو /cancel را بفرست."
        )

    def submit(self, text: str) -> str:
        val = text.strip()
        if self.stage == 0:
            if not re.fullmatch(r"\d{4,12}", val):
                self.error = "api_id باید عدد باشد."
                return "❌ api_id باید یک عدد ۴ تا ۱۲ رقمی باشد. دوباره بفرست."
            self.data["api_id"] = val
            self.stage = 1
            return "🔑 حالا api_hash (رشته ۳۲ کاراکتری) را بفرست."
        if self.stage == 1:
            if not re.fullmatch(r"[A-Za-z0-9]{16,64}", val):
                self.error = "api_hash معتبر نیست."
                return "❌ api_hash باید رشته حروف و عدد باشد. دوباره بفرست."
            self.data["api_hash"] = val
            self.stage = 2
            return "📱 شماره تلفن اکانت را با کد کشور بفرست. مثال: +989121234567"
        if self.stage == 2:
            phone = re.sub(r"[^\d+]", "", val)
            if not re.match(r"^\+\d{8,15}$", phone):
                self.error = "شماره تلفن درست نیست."
                return "❌ شماره را با + و کد کشور بفرست. مثال: +989121234567"
            self.data["phone"] = phone
            try:
                self.backend.send_code(self.data["api_id"], self.data["api_hash"], phone)
            except AccountError as exc:
                self.error = str(exc)
                return f"❌ {exc}"
            self.stage = 3
            return "📨 کد تأیید به تلگرام شما ارسال شد. کد را همین‌جا بفرست (فقط عدد)."
        if self.stage == 3:
            code = re.sub(r"\D", "", val)
            if not code:
                self.error = "کد تأیید نامعتبر است."
                return "❌ کد تأیید را به‌صورت عدد بفرست."
            try:
                done = self.backend.sign_in(code)
            except AccountError as exc:
                self.error = str(exc)
                return f"❌ {exc}\nدوباره کد را بفرست یا /cancel بزن."
            if done:
                return self._finish()
            self.stage = 4
            return "🔐 این اکانت رمز دو مرحله‌ای دارد. رمز را بفرست (پیام رمز را بعد از ورود حذف کن)."
        if self.stage == 4:
            try:
                self.backend.check_password(val)
            except AccountError as exc:
                self.error = str(exc)
                return f"❌ {exc}\nدوباره رمز را بفرست یا /cancel بزن."
            return self._finish()
        return self.first_prompt()

    def _finish(self) -> str:
        self.cfg.set("accounts.telegram_user", {
            "api_id": self.data["api_id"],
            "api_hash": self.data["api_hash"],
            "phone": self.data["phone"],
            "session": self.cfg.get("accounts.telegram_user.session", "telegram_user") or "telegram_user",
        })
        self.done = True
        return (
            "✅ ورود به اکانت شخصی تلگرام کامل شد و نشست ذخیره شد.\n"
            "حالا می‌توانی با دستور یا ابزار account_send از این اکانت پیام بفرستی و گفتگوها را ببینی."
        )


class BaleSafirWizard(LoginWizard):
    kind = "login_bale_safir"
    title = "اتصال پیام‌رسان بله (سفیر)"

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def first_prompt(self) -> str:
        return (
            "💬 اتصال به سرویس ارسال پیام بله (سفیر)\n"
            "۱) به https://business.bale.ai وارد شو.\n"
            "۲) در پنل، سرویس سفیر را بساز و api-access-key را بردار.\n"
            "۳) api-access-key را همین‌جا بفرست.\n"
            "برای لغو /cancel را بفرست."
        )

    def submit(self, text: str) -> str:
        val = text.strip()
        if self.stage == 0:
            if len(val) < 8:
                self.error = "کلید دسترسی معتبر نیست."
                return "❌ کلید دسترسی کوتاه است. دوباره بفرست."
            self.data["api_key"] = val
            self.stage = 1
            return "🤖 حالا bot_id (شناسه عددی بازوی سفیر در پنل بله) را بفرست."
        if self.stage == 1:
            if not re.fullmatch(r"\d{3,20}", val):
                self.error = "bot_id باید عدد باشد."
                return "❌ bot_id باید فقط عدد باشد. دوباره بفرست."
            self.data["bot_id"] = val
            self.cfg.set("accounts.bale_safir", {"api_key": self.data["api_key"], "bot_id": self.data["bot_id"]})
            self.done = True
            return (
                "✅ حساب بله (سفیر) ذخیره شد.\n"
                "حالا می‌توانی با ابزار account_send یا دستور ارسال، به شماره‌های بله پیام بفرستی."
            )
        return self.first_prompt()
