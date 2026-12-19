"""Token accounting helpers."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field


def estimate_tokens(text: str) -> int:
    """Cheap but reasonable token estimate (used when a provider omits usage)."""
    if not text:
        return 0
    text = str(text)
    words = len(re.findall(r"\S+", text))
    by_chars = math.ceil(len(text) / 3.6)
    by_words = int(words * 1.5) + 1
    return max(1, by_chars, by_words)


def estimate_messages_tokens(messages: list[dict]) -> int:
    total = 0
    for msg in messages:
        total += 4
        content = msg.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif content:
            total += estimate_tokens(str(content))
        if msg.get("tool_calls"):
            total += estimate_tokens(str(msg["tool_calls"]))
        total += estimate_tokens(str(msg.get("name", "")))
    return total + 3


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    estimated: bool = False

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: "Usage") -> "Usage":
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.reasoning_tokens += other.reasoning_tokens
        self.estimated = self.estimated or other.estimated
        return self

    def to_dict(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "estimated": self.estimated,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "Usage":
        data = data or {}
        return cls(
            prompt_tokens=int(data.get("prompt_tokens", 0) or 0),
            completion_tokens=int(data.get("completion_tokens", 0) or 0),
            reasoning_tokens=int(data.get("reasoning_tokens", 0) or 0),
            estimated=bool(data.get("estimated", False)),
        )


def usage_from_openai(usage: dict | None) -> Usage:
    if not isinstance(usage, dict):
        return Usage(estimated=True)
    prompt = int(usage.get("prompt_tokens", 0) or 0)
    completion = int(usage.get("completion_tokens", 0) or 0)
    details = usage.get("completion_tokens_details") or {}
    reasoning = int(details.get("reasoning_tokens", 0) or 0) if isinstance(details, dict) else 0
    if reasoning == 0:
        reasoning = int(usage.get("reasoning_tokens", 0) or 0)
    return Usage(prompt, completion, reasoning, estimated=(prompt == 0 and completion == 0))


def fmt_tokens(n: int) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n / 1000:.1f}k"
    if n >= 1000:
        num = f"{n / 1000:.2f}".rstrip("0").rstrip(".")
        return num + "k"
    return str(n)
