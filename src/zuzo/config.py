"""Configuration and paths for Zuzo.

Everything lives under ~/.zuzo (or $ZUZO_HOME):
  config.json   settings, providers, bot tokens
  zuzo.db       sessions, memory, tasks, token usage, skills
  skills/       user-created skills
  accounts/     messenger account sessions
  logs/         service logs
"""
from __future__ import annotations

import copy
import json
import os
import stat
from pathlib import Path
from typing import Any

from . import REPO_DEFAULT

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "language": "fa",
    "thinking": "auto",  # auto | on | off
    "providers": {
        "pollinations": {
            "id": "pollinations",
            "name": "Pollinations (رایگان)",
            "type": "pollinations",
            "base_url": "https://text.pollinations.ai/openai",
            "api_key": "",
            "models": ["openai", "openai-fast"],
            "default_model": "openai",
            "enabled": True,
            "free": True,
            "local": False,
            "tier": "fast",
            "priority": 20,
        },
        "ollama": {
            "id": "ollama",
            "name": "Ollama (مدل لوکال)",
            "type": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "api_key": "",
            "models": [],
            "default_model": "",
            "enabled": False,
            "free": True,
            "local": True,
            "tier": "strong",
            "priority": 18,
        },
        "lmstudio": {
            "id": "lmstudio",
            "name": "LM Studio (لوکال)",
            "type": "openai",
            "base_url": "http://127.0.0.1:1234/v1",
            "api_key": "lm-studio",
            "models": [],
            "default_model": "",
            "enabled": False,
            "free": True,
            "local": True,
            "tier": "balanced",
            "priority": 14,
        },
        "llamacpp": {
            "id": "llamacpp",
            "name": "llama.cpp (لوکال)",
            "type": "openai",
            "base_url": "http://127.0.0.1:8080/v1",
            "api_key": "llama",
            "models": [],
            "default_model": "",
            "enabled": False,
            "free": True,
            "local": True,
            "tier": "balanced",
            "priority": 12,
        },
        "vllm": {
            "id": "vllm",
            "name": "vLLM (لوکال)",
            "type": "openai",
            "base_url": "http://127.0.0.1:8000/v1",
            "api_key": "vllm",
            "models": [],
            "default_model": "",
            "enabled": False,
            "free": True,
            "local": True,
            "tier": "strong",
            "priority": 12,
        },
    },
    "routing": {
        "mode": "auto",  # auto | pinned
        "pinned_provider": "",
        "pinned_model": "",
        "prefer_local": False,
        "fallback": True,
    },
    "search": {
        "engines": ["duckduckgo", "wikipedia", "mojeek"],
        "max_results": 8,
        "timeout": 10,
    },
    "agent": {
        "max_steps": 12,
        "approval": "smart",  # smart | always | yolo
        "mode": "build",  # build | plan
        "auto_memory": True,
        "auto_skills": True,
        "history_limit": 24,
        "workspace": "",
    },
    "tokens": {
        "daily_cap": 0,  # 0 = unlimited
    },
    "bots": {
        "telegram": {"enabled": False, "token": "", "owner_ids": [], "allow_groups": False},
        "bale": {"enabled": False, "token": "", "owner_ids": [], "allow_groups": False},
    },
    "accounts": {
        "telegram_user": {"api_id": "", "api_hash": "", "phone": "", "session": "telegram_user"},
        "bale_safir": {"api_key": "", "bot_id": ""},
    },
    "update": {"repo": REPO_DEFAULT, "branch": "main"},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def resolve_home(home: str | os.PathLike | None = None) -> Path:
    if home:
        return Path(home).expanduser().resolve()
    env = os.environ.get("ZUZO_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".zuzo").resolve()


class Config:
    def __init__(self, home: str | os.PathLike | None = None, create: bool = True):
        self.home = resolve_home(home)
        self.path = self.home / "config.json"
        self.data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.first_run = not self.path.exists()
        self._ensure_dirs(create)
        self.load(create=create)
        self._apply_env()

    def _ensure_dirs(self, create: bool = True) -> None:
        if not create:
            return
        for sub in ("", "skills", "accounts", "logs"):
            d = self.home / sub if sub else self.home
            d.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass

    def load(self, create: bool = True) -> None:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = _deep_merge(DEFAULT_CONFIG, raw)
            except Exception:
                self.data = copy.deepcopy(DEFAULT_CONFIG)
        else:
            self.data = copy.deepcopy(DEFAULT_CONFIG)
            if create:
                self.save()

    def _apply_env(self) -> None:
        env = os.environ
        tg = env.get("ZUZO_TELEGRAM_TOKEN")
        if tg:
            self.data["bots"]["telegram"]["token"] = tg.strip()
            self.data["bots"]["telegram"]["enabled"] = True
        bale = env.get("ZUZO_BALE_TOKEN")
        if bale:
            self.data["bots"]["bale"]["token"] = bale.strip()
            self.data["bots"]["bale"]["enabled"] = True
        work = env.get("ZUZO_WORKSPACE")
        if work:
            self.data["agent"]["workspace"] = work
        if env.get("ZUZO_LANG"):
            self.data["language"] = env["ZUZO_LANG"].strip() or "fa"

    def save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def set(self, dotted: str, value: Any, save: bool = True) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                node[part] = nxt
            node = nxt
        node[parts[-1]] = value
        if save:
            self.save()

    def update(self, values: dict, save: bool = True) -> None:
        for key, value in values.items():
            self.set(key, value, save=False)
        if save:
            self.save()

    @property
    def workspace(self) -> Path:
        raw = self.get("agent.workspace") or ""
        p = Path(raw).expanduser() if raw else Path.cwd()
        try:
            return p.resolve()
        except Exception:
            return p.absolute()

    @property
    def lang(self) -> str:
        return "en" if str(self.get("language", "fa")).lower().startswith("en") else "fa"

    @property
    def db_path(self) -> Path:
        return self.home / "zuzo.db"

    @property
    def skills_dir(self) -> Path:
        return self.home / "skills"

    @property
    def accounts_dir(self) -> Path:
        return self.home / "accounts"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    def redacted(self) -> dict:
        data = copy.deepcopy(self.data)
        for prov in data.get("providers", {}).values():
            if isinstance(prov, dict) and prov.get("api_key"):
                prov["api_key"] = "***"
        for bot in data.get("bots", {}).values():
            if isinstance(bot, dict) and bot.get("token"):
                bot["token"] = "***"
        safir = data.get("accounts", {}).get("bale_safir", {})
        if isinstance(safir, dict) and safir.get("api_key"):
            safir["api_key"] = "***"
        return data


def load_config(home: str | os.PathLike | None = None) -> Config:
    return Config(home)
