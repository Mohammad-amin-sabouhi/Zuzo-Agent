"""Shared test helpers: temp homes, mock HTTP servers, mock model providers and bot APIs."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from zuzo.bots.api import BotAPI
from zuzo.bots.handlers import BotApp
from zuzo.config import Config
from zuzo.runtime import ZuzoRuntime


class MockServer:
    """Threaded local HTTP server driven by a handler function."""

    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = None
                if raw:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except Exception:
                        body = raw.decode("utf-8", errors="replace")
                req = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                    "raw": raw,
                }
                with outer.lock:
                    outer.requests.append(req)
                res = outer.handler_fn(req)
                if res is None:
                    res = (200, {"ok": True})
                if len(res) == 3:
                    status, payload, extra = res
                else:
                    status, payload = res
                    extra = {}
                if isinstance(payload, (dict, list)):
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    ctype = "application/json"
                elif isinstance(payload, bytes):
                    data = payload
                    ctype = "application/octet-stream"
                else:
                    data = str(payload).encode("utf-8")
                    ctype = "text/plain; charset=utf-8"
                self.send_response(int(status))
                self.send_header("Content-Type", extra.get("Content-Type", ctype))
                self.send_header("Content-Length", str(len(data)))
                for k, v in extra.items():
                    if k.lower() != "content-type":
                        self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(data)
                except BrokenPipeError:
                    pass

            do_GET = _handle
            do_POST = _handle
            do_DELETE = _handle
            do_PUT = _handle

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass

    def reqs(self, contains: str | None = None) -> list[dict]:
        with self.lock:
            if contains is None:
                return list(self.requests)
            return [r for r in self.requests if contains in r["path"]]


class OpenAIMock:
    """Mock OpenAI-compatible model endpoint with scripted responses."""

    def __init__(self, script: list | None = None):
        self.script = list(script or [])
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        self.models = ["mock-fast", "mock-strong"]
        self.server = MockServer(self.handle)

    @property
    def base_url(self) -> str:
        return self.server.url + "/v1"

    def push(self, *items):
        with self.lock:
            self.script.extend(items)

    def handle(self, req: dict):
        path = req["path"].split("?")[0]
        if path.endswith("/models"):
            return 200, {"object": "list", "data": [{"id": m} for m in self.models]}
        if path.endswith("/chat/completions") or path.endswith("/openai"):
            payload = req["body"] or {}
            with self.lock:
                self.requests.append(payload)
                item = self.script.pop(0) if self.script else {"text": "پاسخ آزمایشی پیش‌فرض"}
            if callable(item):
                item = item(payload)
            if isinstance(item, tuple):
                return item
            if isinstance(item, str):
                item = {"text": item}
            if item.get("error_status"):
                return item["error_status"], {"error": {"message": item.get("error_message", "mock error")}}
            if payload.get("stream"):
                if item.get("stream_error"):
                    return 400, {"error": {"message": "streaming not supported"}}
                chunks = item.get("chunks")
                if not chunks:
                    chunks = []
                    if item.get("text"):
                        chunks.append({"delta": {"content": item["text"]}})
                    for tc_index, tc in enumerate(item.get("tool_calls") or []):
                        fn = tc.get("function") or {}
                        chunks.append({"delta": {"tool_calls": [{
                            "index": tc_index, "id": tc.get("id") or f"call_{tc_index}", "type": "function",
                            "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments", "")},
                        }]}})
                    if not chunks:
                        chunks = [{"delta": {"content": ""}}]
                lines = []
                for ch in chunks:
                    if isinstance(ch, str):
                        ch = {"delta": {"content": ch}}
                    obj = {
                        "choices": [{
                            "index": 0,
                            "delta": ch.get("delta", {}),
                            "finish_reason": ch.get("finish_reason"),
                        }],
                    }
                    if item.get("usage"):
                        obj["usage"] = item["usage"]
                    lines.append("data: " + json.dumps(obj, ensure_ascii=False))
                lines.append("data: [DONE]")
                return 200, ("\n\n".join(lines) + "\n\n").encode("utf-8"), {"Content-Type": "text/event-stream"}
            msg = {"role": "assistant", "content": item.get("text", "")}
            if item.get("thinking"):
                msg["reasoning_content"] = item["thinking"]
            if item.get("tool_calls"):
                msg["tool_calls"] = item["tool_calls"]
            usage = item.get("usage") or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
            return 200, {
                "id": "mock-" + str(len(self.requests)),
                "object": "chat.completion",
                "model": item.get("model") or payload.get("model") or "mock-fast",
                "choices": [{"index": 0, "message": msg, "finish_reason": item.get("finish_reason", "stop")}],
                "usage": usage,
            }
        return 404, {"error": {"message": "not found: " + path}}

    def close(self):
        self.server.close()


def tool_call(name: str, arguments: dict, call_id: str = "call_1") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


class TempEnv:
    """Isolated home + workspace for a test."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="zuzo-test-"))
        self.home = self.root / "home"
        self.workspace = self.root / "work"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)

    def runtime(self, enabled_mock: bool = True, mock: OpenAIMock | None = None) -> ZuzoRuntime:
        rt = ZuzoRuntime.create(home=self.home)
        rt.cfg.set("agent.workspace", str(self.workspace))
        rt.pm.set_enabled("pollinations", False)
        if enabled_mock and mock is not None:
            rt.pm.add(
                pid="mock", name="Mock Provider", base_url=mock.base_url, model="mock-fast",
                api_key="test-key", type="openai", tier="fast", priority=20,
            )
        return rt

    def cleanup(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)


class TelegramMockServer:
    """Mock Telegram/Bale Bot API server capturing all calls."""

    TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUV"

    def __init__(self):
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.raw: list[dict] = []
        self.lock = threading.Lock()
        self.next_id = 100
        self.next_update_id = 0
        self.fail_html = False
        self.reject_parse_mode = False
        self.server = MockServer(self.handle)
        self.url = self.server.url

    def handle(self, req: dict):
        path = req["path"].split("?")[0]
        method = path.rsplit("/", 1)[-1]
        body = req["body"] or {}
        with self.lock:
            self.raw.append({"method": method, "body": body, "path": path})
        if method == "getMe":
            return 200, {"ok": True, "result": {"id": 999, "is_bot": True, "username": "zuzo_test_bot", "first_name": "Zuzo"}}
        if method == "getUpdates":
            with self.lock:
                ups = list(self.updates)
                self.updates.clear()
            return 200, {"ok": True, "result": ups}
        if method == "sendMessage":
            if body.get("text") == "__fail__":
                return 400, {"ok": False, "description": "bad request"}
            if self.reject_parse_mode and body.get("parse_mode"):
                return 400, {"ok": False, "description": "unknown field parse_mode", "error_code": 400}
            with self.lock:
                self.next_id += 1
                mid = self.next_id
                rec = {"method": "sendMessage", "body": body, "message_id": mid, "text": body.get("text", ""), "reply_markup": body.get("reply_markup")}
                self.sent.append(rec)
            return 200, {"ok": True, "result": {"message_id": mid, "chat": {"id": body.get("chat_id")}, "text": body.get("text", "")}}
        if method == "editMessageText":
            if self.reject_parse_mode and body.get("parse_mode"):
                return 400, {"ok": False, "description": "unknown field parse_mode", "error_code": 400}
            with self.lock:
                rec = {"method": "editMessageText", "body": body, "message_id": body.get("message_id"), "text": body.get("text", ""), "reply_markup": body.get("reply_markup")}
                self.sent.append(rec)
            return 200, {"ok": True, "result": {"message_id": body.get("message_id"), "text": body.get("text", "")}}
        if method in ("answerCallbackQuery", "sendChatAction", "setMyCommands", "deleteMessage", "setWebhook"):
            with self.lock:
                self.sent.append({"method": method, "body": body})
            return 200, {"ok": True, "result": True}
        return 200, {"ok": True, "result": True}

    def _next_uid(self) -> int:
        self.next_update_id += 1
        return self.next_update_id

    def message_update(self, text: str, *, user_id: int = 1001, chat_id: int = 5001, chat_type: str = "private", first_name: str = "علی", message_id: int | None = None) -> dict:
        uid = self._next_uid()
        return {
            "update_id": uid,
            "message": {
                "message_id": message_id or uid,
                "from": {"id": user_id, "first_name": first_name, "is_bot": False},
                "chat": {"id": chat_id, "type": chat_type},
                "date": int(time.time()),
                "text": text,
            },
        }

    def callback_update(self, data: str, *, user_id: int = 1001, chat_id: int = 5001, message_id: int = 100, text: str = "menu", first_name: str = "علی") -> dict:
        uid = self._next_uid()
        return {
            "update_id": uid,
            "callback_query": {
                "id": f"cb{uid}",
                "from": {"id": user_id, "first_name": first_name, "is_bot": False},
                "data": data,
                "message": {
                    "message_id": message_id,
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": 999, "is_bot": True, "username": "zuzo_test_bot"},
                    "text": text,
                },
            },
        }

    def sent_texts(self, method: str | None = None) -> list[str]:
        with self.lock:
            return [r.get("text", "") for r in self.sent if method is None or r["method"] == method]

    def clear_sent(self):
        with self.lock:
            self.sent.clear()

    def close(self):
        self.server.close()


def wait_for(predicate, timeout: float = 8.0, interval: float = 0.05):
    """Poll until predicate() is truthy; returns its value or raises AssertionError."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"wait_for timed out after {timeout}s (last={last!r})")


def make_bot_env(tmp: TempEnv, mock: OpenAIMock, script: list | None = None, platform: str = "telegram"):
    """Create runtime + bot app wired to a mock messenger server."""
    if script:
        mock.push(*script)
    rt = tmp.runtime(enabled_mock=True, mock=mock)
    rt.cfg.set("agent.workspace", str(tmp.workspace))
    tg = TelegramMockServer()
    rt.cfg.set(f"bots.{platform}.api_base", tg.url)
    rt.cfg.set(f"bots.{platform}.token", TelegramMockServer.TOKEN, save=False)
    api = BotAPI(platform, TelegramMockServer.TOKEN, base_url=tg.url, timeout=10)
    app = BotApp(rt, platform, api)
    app.bot_username = "zuzo_test_bot"
    app.bot_id = 999
    return rt, tg, app
