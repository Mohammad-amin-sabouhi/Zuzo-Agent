"""Model providers: free, local and custom OpenAI-compatible services.

Supported provider types:
  openai / ollama   OpenAI Chat Completions compatible (most services + local servers)
  pollinations      free keyless hosted endpoint
  anthropic         Anthropic Messages API
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from . import http
from .tokens import Usage, estimate_messages_tokens, estimate_tokens, usage_from_openai


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = True, status: Optional[int] = None):
        self.message = message
        self.retryable = retryable
        self.status = status
        super().__init__(message)


class NoProviderError(Exception):
    pass


@dataclass
class Provider:
    id: str
    name: str
    type: str = "openai"
    base_url: str = ""
    api_key: str = ""
    models: list[str] = field(default_factory=list)
    default_model: str = ""
    enabled: bool = True
    free: bool = False
    local: bool = False
    tier: str = "balanced"
    priority: int = 10

    def model_list(self) -> list[str]:
        models = [m for m in (self.models or []) if m]
        if self.default_model and self.default_model not in models:
            models.insert(0, self.default_model)
        return models

    def pick_model(self, requested: Optional[str] = None) -> str:
        if requested:
            return requested
        if self.default_model:
            return self.default_model
        models = self.model_list()
        return models[0] if models else ""

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "type": self.type, "base_url": self.base_url,
            "api_key": self.api_key, "models": list(self.models), "default_model": self.default_model,
            "enabled": self.enabled, "free": self.free, "local": self.local,
            "tier": self.tier, "priority": self.priority,
        }


@dataclass
class ChatResult:
    text: str = ""
    thinking: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    provider: str = ""
    finish_reason: str = ""

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


THINK_RE = re.compile(r"^\s*<think>(.*?)(?:</think>|$)(.*)$", re.S | re.I)


def split_thinking(content: str, thinking: str = "") -> tuple[str, str]:
    """Separate inline <think> blocks (common in reasoning models) from the answer."""
    content = content or ""
    thinking = thinking or ""
    m = THINK_RE.match(content)
    if m:
        extra = (m.group(1) or "").strip()
        if extra:
            thinking = (thinking + "\n" + extra).strip()
        content = (m.group(2) or "").strip()
    return content, thinking


def _extract_error_body(text: str) -> str:
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or err.get("code") or err)[:300]
            if isinstance(err, str):
                return err[:300]
            if obj.get("message"):
                return str(obj["message"])[:300]
            if obj.get("detail"):
                return str(obj["detail"])[:300]
    except Exception:
        pass
    return (text or "").strip().replace("\n", " ")[:300]


def _normalize_tool_call(tc: dict, idx: int = 0) -> dict:
    """Normalize OpenAI-style or pre-parsed tool call to {id,name,arguments,raw}."""
    call_id = tc.get("id") or f"call_{uuid.uuid4().hex[:10]}"
    if "function" in tc:
        fn = tc.get("function") or {}
        name = fn.get("name") or tc.get("name") or ""
        args = fn.get("arguments", tc.get("arguments", {}))
    else:
        name = tc.get("name", "")
        args = tc.get("arguments", tc.get("input", {}))
    raw = args
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except Exception:
            args = {"_raw": args}
    if not isinstance(args, dict):
        args = {"value": args}
    return {"id": call_id, "name": name, "arguments": args, "raw_arguments": raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)}


def _prepare_usage(usage: Usage, messages: list[dict], completion: str) -> Usage:
    if usage.prompt_tokens == 0 and usage.completion_tokens == 0:
        usage = Usage(
            prompt_tokens=estimate_messages_tokens(messages),
            completion_tokens=estimate_tokens(completion),
            estimated=True,
        )
    return usage


def _openai_endpoint(provider: Provider) -> str:
    base = (provider.base_url or "").rstrip("/")
    if provider.type == "pollinations":
        return base
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _auth_headers(provider: Provider, messages: list[dict] | None = None) -> dict:
    headers: dict[str, str] = {}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    if provider.type == "pollinations":
        headers["Referer"] = "https://github.com/Mohammad-amin-sabouhi/Zuzo-Agent"
        headers["X-Title"] = "Zuzo Agent"
    return headers


def _chat_openai(
    provider: Provider,
    model: str,
    messages: list[dict],
    *,
    tools: Optional[list[dict]] = None,
    thinking: bool = False,
    stream_cb: Optional[Callable[[str, str], None]] = None,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    timeout: float = 120,
) -> ChatResult:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    url = _openai_endpoint(provider)
    headers = _auth_headers(provider, messages)

    use_stream = bool(stream_cb) and provider.type != "pollinations"
    if use_stream:
        payload["stream"] = True
        try:
            return _chat_openai_stream(provider, model, url, headers, payload, messages, stream_cb, timeout)
        except ProviderError as exc:
            # Some endpoints reject streaming (or a specific model does). Retry once without it.
            if exc.status in (400, 404, 422, 501) or "stream" in exc.message.lower():
                payload.pop("stream", None)
            else:
                raise
        except http.HTTPError as exc:
            payload.pop("stream", None)

    try:
        try:
            data = http.post_json(url, payload, headers=headers, timeout=timeout)
        except http.HTTPError as exc:
            # Pollinations occasionally breaks a model alias upstream; the "openai" alias stays valid.
            if provider.type == "pollinations" and "invalid model" in (exc.body or "").lower() and payload.get("model") != "openai":
                payload["model"] = "openai"
                data = http.post_json(url, payload, headers=headers, timeout=timeout)
            else:
                raise
    except http.HTTPError as exc:
        body = _extract_error_body(exc.body)
        friendly = body
        low = (exc.body or "").lower()
        if exc.status in (401, 403):
            friendly = f"کلید API نامعتبر است یا دسترسی رد شد ({body})"
        elif exc.status == 402 or "limit" in low or "quota" in low:
            friendly = f"سهمیه یا محدودیت رایگان پرووایدر پر شده است ({body})"
        elif exc.status == 429:
            friendly = f"محدودیت نرخ درخواست؛ کمی بعد دوباره تلاش کن ({body})"
        elif exc.status == 404:
            friendly = f"آدرس یا مدل پیدا نشد ({body})"
        raise ProviderError(friendly, retryable=exc.status in (402, 429, 500, 502, 503, 504), status=exc.status) from None
    except http.NetworkError as exc:
        raise ProviderError(str(exc), retryable=True) from None
    except Exception as exc:
        raise ProviderError(f"پاسخ نامعتبر از پرووایدر: {exc}", retryable=True) from None

    if not isinstance(data, dict):
        raise ProviderError("پاسخ پرووایدر JSON معتبر نبود")
    if data.get("error"):
        raise ProviderError(_extract_error_body(json.dumps(data, ensure_ascii=False)))
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("پرووایدر هیچ پاسخی برنگرداند")
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    content = content or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or msg.get("thinking") or ""
    if isinstance(reasoning, list):
        reasoning = "".join(str(x) for x in reasoning)
    content, reasoning = split_thinking(content, str(reasoning or ""))
    tool_calls = [_normalize_tool_call(tc, i) for i, tc in enumerate(msg.get("tool_calls") or [])]
    usage = usage_from_openai(data.get("usage"))
    completion_all = content + reasoning + json.dumps(msg.get("tool_calls") or [], ensure_ascii=False)
    usage = _prepare_usage(usage, messages, completion_all)
    if stream_cb:
        if reasoning:
            stream_cb("thinking", reasoning)
        if content:
            stream_cb("content", content)
    return ChatResult(
        text=content,
        thinking=reasoning,
        tool_calls=tool_calls,
        usage=usage,
        model=data.get("model") or model,
        provider=provider.id,
        finish_reason=choices[0].get("finish_reason") or "",
    )


def _chat_openai_stream(
    provider: Provider,
    model: str,
    url: str,
    headers: dict,
    payload: dict,
    messages: list[dict],
    stream_cb: Callable[[str, str], None],
    timeout: float,
) -> ChatResult:
    try:
        resp = http.open_stream("POST", url, headers=headers, json_body=payload, timeout=timeout)
    except http.HTTPError as exc:
        body = _extract_error_body(exc.body)
        raise ProviderError(f"خطای استریم: {body}", status=exc.status) from None
    except http.NetworkError as exc:
        raise ProviderError(str(exc)) from None

    content_parts: list[str] = []
    thinking_parts: list[str] = []
    tool_acc: dict[int, dict] = {}
    usage: Optional[Usage] = None
    finish = ""
    raw_usage = None
    try:
        for line in http.stream_lines(resp):
            line = line.strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data = line[5:].strip()
            else:
                data = line
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("error"):
                raise ProviderError(_extract_error_body(json.dumps(obj, ensure_ascii=False)))
            if obj.get("usage"):
                raw_usage = obj["usage"]
            choices = obj.get("choices") or []
            if not choices:
                continue
            ch = choices[0]
            if ch.get("finish_reason"):
                finish = ch["finish_reason"]
            delta = ch.get("delta") or ch.get("message") or {}
            rc = delta.get("reasoning_content") or delta.get("reasoning") or delta.get("thinking")
            if rc:
                if isinstance(rc, list):
                    rc = "".join(str(x) for x in rc)
                thinking_parts.append(str(rc))
                stream_cb("thinking", str(rc))
            c = delta.get("content")
            if isinstance(c, list):
                c = "".join(str(p.get("text", "")) for p in c if isinstance(p, dict))
            if c:
                content_parts.append(str(c))
                stream_cb("content", str(c))
            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", 0) or 0)
                slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] = fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(f"قطع استریم: {exc}") from None

    content_raw = "".join(content_parts)
    content, thinking = split_thinking(content_raw, "".join(thinking_parts))
    tool_calls = []
    for idx in sorted(tool_acc):
        slot = tool_acc[idx]
        if not slot.get("name"):
            continue
        tool_calls.append(_normalize_tool_call({
            "id": slot.get("id") or f"call_{uuid.uuid4().hex[:10]}",
            "name": slot["name"],
            "arguments": slot.get("arguments") or "{}",
        }, idx))
    if raw_usage:
        usage = usage_from_openai(raw_usage)
    else:
        usage = Usage(estimated=True)
    usage = _prepare_usage(usage, messages, content_raw + "".join(p["arguments"] for p in tool_acc.values()))
    return ChatResult(
        text=content, thinking=thinking, tool_calls=tool_calls, usage=usage,
        model=model, provider=provider.id, finish_reason=finish,
    )


def _chat_anthropic(
    provider: Provider,
    model: str,
    messages: list[dict],
    *,
    tools: Optional[list[dict]] = None,
    thinking: bool = False,
    stream_cb: Optional[Callable[[str, str], None]] = None,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    timeout: float = 120,
) -> ChatResult:
    system_parts = []
    converted: list[dict] = []
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role == "system":
            if content:
                system_parts.append(str(content))
            continue
        if role == "tool":
            converted.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": msg.get("tool_call_id") or "",
                    "content": str(content or ""),
                }],
            })
            continue
        if role == "assistant" and msg.get("tool_calls"):
            blocks: list[dict] = []
            if content:
                blocks.append({"type": "text", "text": str(content)})
            for tc in msg["tool_calls"]:
                fn = tc.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                blocks.append({"type": "tool_use", "id": tc.get("id") or "", "name": fn.get("name") or "", "input": args})
            converted.append({"role": "assistant", "content": blocks})
            continue
        converted.append({"role": "assistant" if role == "assistant" else "user", "content": content or ""})

    base = (provider.base_url or "https://api.anthropic.com/v1").rstrip("/")
    url = base + "/messages"
    headers = {
        "x-api-key": provider.api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": int(max_tokens or 4096),
        "messages": converted,
        "temperature": temperature,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    if tools:
        payload["tools"] = [
            {
                "name": t.get("function", {}).get("name") or t.get("name"),
                "description": t.get("function", {}).get("description") or t.get("description", ""),
                "input_schema": t.get("function", {}).get("parameters") or t.get("parameters") or {"type": "object", "properties": {}},
            }
            for t in tools
        ]
    try:
        data = http.post_json(url, payload, headers=headers, timeout=timeout)
    except http.HTTPError as exc:
        raise ProviderError(_extract_error_body(exc.body), status=exc.status) from None
    except http.NetworkError as exc:
        raise ProviderError(str(exc)) from None
    blocks = data.get("content") or []
    texts, thinks, calls = [], [], []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            texts.append(b.get("text") or "")
        elif b.get("type") == "thinking":
            thinks.append(b.get("thinking") or "")
        elif b.get("type") == "tool_use":
            calls.append(_normalize_tool_call({"id": b.get("id"), "name": b.get("name"), "arguments": b.get("input") or {}}))
    content = "".join(texts)
    reasoning = "\n".join(t for t in thinks if t)
    content, reasoning = split_thinking(content, reasoning)
    usage_obj = data.get("usage") or {}
    usage = Usage(
        prompt_tokens=int(usage_obj.get("input_tokens", 0) or 0),
        completion_tokens=int(usage_obj.get("output_tokens", 0) or 0),
        estimated=not bool(usage_obj),
    )
    usage = _prepare_usage(usage, messages, content + reasoning)
    if stream_cb:
        if reasoning:
            stream_cb("thinking", reasoning)
        if content:
            stream_cb("content", content)
    return ChatResult(text=content, thinking=reasoning, tool_calls=calls, usage=usage, model=data.get("model") or model, provider=provider.id)


def chat(
    provider: Provider,
    model: str,
    messages: list[dict],
    *,
    tools: Optional[list[dict]] = None,
    thinking: bool = False,
    stream_cb: Optional[Callable[[str, str], None]] = None,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    timeout: float = 120,
) -> ChatResult:
    if not provider.base_url:
        raise ProviderError("آدرس پرووایدر تنظیم نشده است", retryable=False)
    if not model:
        raise ProviderError("مدلی برای این پرووایدر انتخاب نشده است", retryable=False)
    if provider.type == "anthropic":
        return _chat_anthropic(
            provider, model, messages, tools=tools, thinking=thinking,
            stream_cb=stream_cb, temperature=temperature, max_tokens=max_tokens, timeout=timeout,
        )
    return _chat_openai(
        provider, model, messages, tools=tools, thinking=thinking,
        stream_cb=stream_cb, temperature=temperature, max_tokens=max_tokens, timeout=timeout,
    )


def infer_type(base_url: str, explicit: str = "") -> str:
    t = (explicit or "").lower().strip()
    if t in ("openai", "ollama", "pollinations", "anthropic"):
        return t
    low = (base_url or "").lower()
    if "anthropic.com" in low:
        return "anthropic"
    if "pollinations.ai" in low:
        return "pollinations"
    if "11434" in low or t == "ollama":
        return "ollama"
    return "openai"


def infer_tier(model: str, explicit: str = "") -> str:
    if explicit in ("fast", "balanced", "strong"):
        return explicit
    low = (model or "").lower()
    strong_markers = ["70b", "72b", "405b", "671b", "r1", "reason", "opus", "sonnet", "gpt-5", "gpt-4", "o3", "o1", "pro", "large", "deepseek", "qwen3", "gemini"]
    fast_markers = ["mini", "flash", "haiku", "small", "tiny", "1b", "3b", "8b", "fast", "instant", "nano"]
    if any(m in low for m in fast_markers) and not any(m in low for m in ("70b", "405b", "qwen3", "r1")):
        return "fast"
    if any(m in low for m in strong_markers):
        return "strong"
    return "balanced"


class ProviderManager:
    def __init__(self, cfg):
        self.cfg = cfg
        self.health: dict[str, dict] = {}

    # ------------------------------------------------------------ reading
    def raw(self) -> dict:
        return self.cfg.get("providers", {}) or {}

    def get(self, pid: str) -> Optional[Provider]:
        data = self.raw().get(pid)
        if not data:
            # allow lookup by name
            for key, val in self.raw().items():
                if str(val.get("name", "")).strip().lower() == str(pid).strip().lower():
                    data = val
                    break
        if not isinstance(data, dict):
            return None
        return Provider(
            id=data.get("id") or pid,
            name=data.get("name") or pid,
            type=data.get("type") or infer_type(data.get("base_url", "")),
            base_url=data.get("base_url", ""),
            api_key=data.get("api_key", ""),
            models=list(data.get("models") or []),
            default_model=data.get("default_model") or "",
            enabled=bool(data.get("enabled", True)),
            free=bool(data.get("free", False)),
            local=bool(data.get("local", False)),
            tier=data.get("tier") or "balanced",
            priority=int(data.get("priority", 10) or 10),
        )

    def all(self) -> list[Provider]:
        out = []
        for pid in self.raw():
            p = self.get(pid)
            if p:
                out.append(p)
        return out

    def enabled(self) -> list[Provider]:
        return [p for p in self.all() if p.enabled]

    # ------------------------------------------------------------ writing
    def _slug(self, name: str) -> str:
        slug = re.sub(r"[^a-z0-9_-]+", "-", (name or "").strip().lower()).strip("-")
        if not slug:
            slug = "provider"
        existing = set(self.raw().keys())
        base = slug
        i = 2
        while slug in existing:
            slug = f"{base}-{i}"
            i += 1
        return slug

    def add(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str = "",
        type: str = "",
        *,
        pid: Optional[str] = None,
        models: Optional[list[str]] = None,
        tier: str = "",
        enabled: bool = True,
        free: bool = False,
        local: bool = False,
        priority: int = 15,
        save: bool = True,
    ) -> Provider:
        base_url = (base_url or "").strip().rstrip("/")
        model = (model or "").strip()
        if not base_url or not model:
            raise ValueError("آدرس پرووایدر و نام مدل لازم است")
        if not re.match(r"^https?://", base_url):
            raise ValueError("آدرس پرووایدر باید با http:// یا https:// شروع شود")
        ptype = infer_type(base_url, type)
        pid = pid or self._slug(name or ptype)
        if ptype == "ollama" and base_url.endswith("/v1"):
            base_url = base_url[:-3]
        all_models = []
        for m in [model] + list(models or []):
            if m and m not in all_models:
                all_models.append(m)
        is_local = local or ptype == "ollama" or "127.0.0.1" in base_url or "localhost" in base_url
        data = {
            "id": pid,
            "name": name or pid,
            "type": ptype,
            "base_url": base_url,
            "api_key": api_key or "",
            "models": all_models,
            "default_model": model,
            "enabled": enabled,
            "free": bool(free or not api_key or is_local or ptype == "pollinations"),
            "local": bool(is_local),
            "tier": infer_tier(model, tier),
            "priority": int(priority),
        }
        self.cfg.data.setdefault("providers", {})[pid] = data
        if save:
            self.cfg.save()
        return self.get(pid)

    def remove(self, pid: str) -> bool:
        if pid in self.raw():
            del self.cfg.data["providers"][pid]
            if self.cfg.get("routing.pinned_provider") == pid:
                self.cfg.set("routing.pinned_provider", "", save=False)
                self.cfg.set("routing.mode", "auto", save=False)
            self.cfg.save()
            return True
        return False

    def update(self, pid: str, **fields) -> Optional[Provider]:
        data = self.raw().get(pid)
        if not isinstance(data, dict):
            return None
        for key, value in fields.items():
            if value is not None:
                data[key] = value
        self.cfg.save()
        return self.get(pid)

    def set_enabled(self, pid: str, enabled: bool) -> None:
        self.update(pid, enabled=bool(enabled))

    # ------------------------------------------------------------- health
    def record_success(self, pid: str, latency: float = 0.0) -> None:
        h = self.health.setdefault(pid, {"fails": 0, "latency": latency, "cooldown": 0.0})
        h["fails"] = 0
        h["latency"] = latency if h["latency"] == 0 else (h["latency"] * 0.7 + latency * 0.3)
        h["cooldown"] = 0.0

    def record_failure(self, pid: str) -> None:
        h = self.health.setdefault(pid, {"fails": 0, "latency": 0.0, "cooldown": 0.0})
        h["fails"] = int(h.get("fails", 0)) + 1
        if h["fails"] >= 2:
            h["cooldown"] = time.time() + min(120, 15 * h["fails"])

    def is_available(self, pid: str) -> bool:
        h = self.health.get(pid) or {}
        return time.time() >= float(h.get("cooldown", 0) or 0)

    # ---------------------------------------------------------- operations
    def detect_local(self, timeout: float = 1.5) -> list[dict]:
        """Detect running local model servers and enable them."""
        found = []
        # Ollama
        p = self.get("ollama")
        if p:
            base = p.base_url.rstrip("/")
            if base.endswith("/v1"):
                base = base[:-3]
            try:
                data = http.get_json(base + "/api/tags", timeout=timeout)
                names = [m.get("name") for m in (data.get("models") or []) if m.get("name")]
                if names:
                    fields: dict[str, Any] = {"enabled": True, "models": names}
                    if not p.default_model or p.default_model not in names:
                        fields["default_model"] = names[0]
                    self.update("ollama", **fields)
                    found.append({"provider": "ollama", "models": names})
            except Exception:
                pass
        # OpenAI-compatible local servers
        for pid in ("lmstudio", "llamacpp", "vllm"):
            p = self.get(pid)
            if not p:
                continue
            try:
                data = http.get_json(p.base_url.rstrip("/") + "/models", timeout=timeout, headers={"Authorization": f"Bearer {p.api_key}"} if p.api_key else None)
                names = [m.get("id") for m in (data.get("data") or []) if m.get("id")]
                if names:
                    fields = {"enabled": True, "models": names, "default_model": names[0]}
                    self.update(pid, **fields)
                    found.append({"provider": pid, "models": names})
            except Exception:
                continue
        return found

    def test(self, pid: str, timeout: float = 20) -> tuple[bool, str]:
        p = self.get(pid)
        if not p:
            return False, f"پرووایدر «{pid}» پیدا نشد"
        if not p.base_url:
            return False, "آدرس پرووایدر خالی است"
        try:
            if p.type == "ollama":
                base = p.base_url.rstrip("/")
                if base.endswith("/v1"):
                    base = base[:-3]
                data = http.get_json(base + "/api/tags", timeout=timeout)
                names = [m.get("name") for m in (data.get("models") or []) if m.get("name")]
                return True, f"Ollama در دسترس است — {len(names)} مدل: {', '.join(names[:5]) or 'بدون مدل'}"
            if p.type == "pollinations":
                models = self.list_models(pid, timeout=timeout)
                return True, f"پرووایدر رایگان در دسترس است — مدل‌ها: {', '.join(models[:6]) or p.default_model}"
            if p.type == "anthropic":
                headers = {"x-api-key": p.api_key, "anthropic-version": "2023-06-01"}
                url = p.base_url.rstrip("/") + "/models"
                data = http.get_json(url, headers=headers, timeout=timeout)
                n = len((data.get("data") or []) if isinstance(data, dict) else [])
                return True, f"اتصال موفق — {n} مدل"
            headers = {"Authorization": f"Bearer {p.api_key}"} if p.api_key else None
            url = p.base_url.rstrip("/")
            if url.endswith("/chat/completions"):
                url = url[: -len("/chat/completions")]
            data = http.get_json(url + "/models", headers=headers, timeout=timeout)
            names = [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")] if isinstance(data, dict) else []
            return True, f"اتصال موفق — {len(names)} مدل در دسترس" + (f": {', '.join(names[:4])}" if names else "")
        except http.HTTPError as exc:
            return False, f"خطای {exc.status}: {_extract_error_body(exc.body)}"
        except Exception as exc:
            return False, f"اتصال برقرار نشد: {exc}"

    def list_models(self, pid: str, timeout: float = 10) -> list[str]:
        p = self.get(pid)
        if not p:
            return []
        try:
            if p.type == "ollama":
                base = p.base_url.rstrip("/")
                if base.endswith("/v1"):
                    base = base[:-3]
                data = http.get_json(base + "/api/tags", timeout=timeout)
                names = [m.get("name") for m in (data.get("models") or []) if m.get("name")]
                return names or p.model_list()
            if p.type == "pollinations":
                models = http.get_json("https://text.pollinations.ai/models", timeout=timeout)
                if isinstance(models, list):
                    names = [m.get("name") for m in models if isinstance(m, dict) and m.get("name")]
                    if names:
                        return names
                return p.model_list()
            if p.type == "anthropic":
                headers = {"x-api-key": p.api_key, "anthropic-version": "2023-06-01"}
                data = http.get_json(p.base_url.rstrip("/") + "/models", headers=headers, timeout=timeout)
                return [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")] or p.model_list()
            headers = {"Authorization": f"Bearer {p.api_key}"} if p.api_key else None
            base = p.base_url.rstrip("/")
            if base.endswith("/chat/completions"):
                base = base[: -len("/chat/completions")]
            data = http.get_json(base + "/models", headers=headers, timeout=timeout)
            names = [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
            return names or p.model_list()
        except Exception:
            return p.model_list()

    def resolve_target(self, target: str) -> Optional[tuple[Provider, str]]:
        """Resolve 'provider/model' or 'provider' or bare 'model' to (provider, model)."""
        target = (target or "").strip()
        if not target:
            return None
        if "/" in target:
            left, right = target.split("/", 1)
            p = self.get(left)
            if p:
                return p, right
        p = self.get(target)
        if p:
            return p, p.pick_model()
        for prov in self.all():
            if target in prov.model_list():
                return prov, target
        return None
