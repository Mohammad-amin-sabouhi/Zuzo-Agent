"""Telegram / Bale Bot API client (long polling, HTML messages, inline buttons)."""
from __future__ import annotations

import time
from typing import Any, Optional

from .. import http

DEFAULT_BASES = {
    "telegram": "https://api.telegram.org",
    "bale": "https://tapi.bale.ai",
}

MAX_MESSAGE = 3900


class BotAPIError(Exception):
    def __init__(self, message: str, status: Optional[int] = None, method: str = ""):
        self.message = message
        self.status = status
        self.method = method
        super().__init__(message)


class BotAPI:
    def __init__(self, platform: str, token: str, base_url: Optional[str] = None, timeout: float = 30):
        self.platform = platform
        self.token = (token or "").strip()
        self.base = (base_url or DEFAULT_BASES.get(platform, "")).rstrip("/")
        self.timeout = timeout
        self.me: Optional[dict] = None

    @property
    def root(self) -> str:
        return f"{self.base}/bot{self.token}"

    def call(self, method: str, params: Optional[dict] = None, timeout: Optional[float] = None) -> Any:
        if not self.token:
            raise BotAPIError("توکن بات تنظیم نشده است", method=method)
        payload = params or {}
        try:
            data = http.post_json(f"{self.root}/{method}", payload, timeout=timeout or self.timeout)
        except http.HTTPError as exc:
            desc = ""
            try:
                body = exc.json() or {}
                desc = body.get("description") or body.get("message") or ""
                if isinstance(desc, dict):
                    desc = desc.get("message", str(desc))
            except Exception:
                desc = exc.body[:200] if exc.body else ""
            raise BotAPIError(desc or f"HTTP {exc.status}", status=exc.status, method=method) from None
        except http.NetworkError as exc:
            raise BotAPIError(str(exc), method=method) from None
        if isinstance(data, dict) and data.get("ok") is False:
            desc = data.get("description") or data.get("message") or "خطای نامشخص از سرور پیام‌رسان"
            raise BotAPIError(str(desc), status=int(data.get("error_code", 0) or 0), method=method)
        if isinstance(data, dict) and "ok" in data:
            return data.get("result")
        return data

    # ------------------------------------------------------------ methods
    def get_me(self) -> dict:
        self.me = self.call("getMe", {}) or {}
        return self.me

    def get_updates(self, offset: Optional[int] = None, limit: int = 50, timeout: int = 25) -> list[dict]:
        params: dict[str, Any] = {"limit": limit, "timeout": timeout}
        if offset is not None:
            params["offset"] = offset
        result = self.call("getUpdates", params, timeout=timeout + 10)
        return result or []

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        reply_markup: Optional[dict] = None,
        parse_mode: Optional[str] = None,
        reply_to: Optional[int] = None,
        disable_preview: bool = True,
    ) -> dict:
        params: dict[str, Any] = {"chat_id": chat_id, "text": str(text)[:4096]}
        if reply_markup:
            params["reply_markup"] = reply_markup
        if parse_mode:
            params["parse_mode"] = parse_mode
        if reply_to:
            params["reply_to_message_id"] = reply_to
            params["allow_sending_without_reply"] = True
        if disable_preview:
            params["disable_web_page_preview"] = True
        try:
            return self.call("sendMessage", params) or {}
        except BotAPIError as exc:
            # Graceful fallback when a messenger rejects HTML or optional fields
            if exc.status == 400:
                params.pop("parse_mode", None)
                params["text"] = _strip_html(str(text))[:4096]
                if "parse_mode" in str(exc.message or "").lower() or "html" in str(exc.message or "").lower():
                    return self.call("sendMessage", params) or {}
                try:
                    return self.call("sendMessage", params) or {}
                except BotAPIError:
                    minimal = {"chat_id": chat_id, "text": params["text"]}
                    if reply_markup:
                        minimal["reply_markup"] = reply_markup
                    try:
                        return self.call("sendMessage", minimal) or {}
                    except BotAPIError:
                        minimal.pop("reply_markup", None)
                        return self.call("sendMessage", minimal) or {}
            raise

    def edit_message_text(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        *,
        reply_markup: Optional[dict] = None,
        parse_mode: Optional[str] = None,
    ) -> Any:
        params: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": str(text)[:4096]}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        if parse_mode:
            params["parse_mode"] = parse_mode
        params["disable_web_page_preview"] = True
        try:
            return self.call("editMessageText", params)
        except BotAPIError as exc:
            low = (exc.message or "").lower()
            if "not modified" in low:
                return None
            if exc.status == 400:
                params.pop("parse_mode", None)
                params["text"] = _strip_html(str(text))[:4096]
                try:
                    return self.call("editMessageText", params)
                except BotAPIError as exc2:
                    if "not modified" in (exc2.message or "").lower():
                        return None
                    minimal = {"chat_id": chat_id, "message_id": message_id, "text": params["text"]}
                    if reply_markup is not None:
                        minimal["reply_markup"] = reply_markup
                    try:
                        return self.call("editMessageText", minimal)
                    except BotAPIError as exc3:
                        if "not modified" in (exc3.message or "").lower():
                            return None
                        raise
            raise

    def delete_message(self, chat_id: int | str, message_id: int) -> Any:
        return self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    def answer_callback_query(self, callback_query_id: str, text: str = "", show_alert: bool = False) -> Any:
        params: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            params["text"] = text[:200]
        if show_alert:
            params["show_alert"] = True
        return self.call("answerCallbackQuery", params)

    def send_chat_action(self, chat_id: int | str, action: str = "typing") -> Any:
        return self.call("sendChatAction", {"chat_id": chat_id, "action": action})

    def set_my_commands(self, commands: list[tuple[str, str]]) -> Any:
        payload = [{"command": c, "description": d[:256]} for c, d in commands]
        return self.call("setMyCommands", {"commands": payload})

    def send_long(self, chat_id: int | str, text: str, *, reply_markup: Optional[dict] = None,
                  parse_mode: Optional[str] = None) -> Optional[dict]:
        chunks = split_text(text, 3800)
        last = None
        for i, chunk in enumerate(chunks):
            markup = reply_markup if i == len(chunks) - 1 else None
            last = self.send_message(chat_id, chunk, reply_markup=markup, parse_mode=parse_mode)
        return last


def _strip_html(text: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", text)


def split_text(text: str, limit: int = 3800) -> list[str]:
    text = str(text or "")
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks or [""]


def sleep_backoff(seconds: float = 3.0) -> None:
    time.sleep(seconds)
