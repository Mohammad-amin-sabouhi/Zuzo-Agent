"""Local model installation and management (Ollama + local servers)."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from typing import Callable, Optional

from . import http
from .providers import ProviderManager


class LocalModelError(Exception):
    pass


class LocalModelManager:
    def __init__(self, cfg, pm: ProviderManager):
        self.cfg = cfg
        self.pm = pm

    def ollama_base(self) -> str:
        prov = self.pm.get("ollama")
        base = (prov.base_url if prov else "http://127.0.0.1:11434") or "http://127.0.0.1:11434"
        base = base.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        return base

    def ollama_installed(self) -> bool:
        return bool(shutil.which("ollama"))

    def status(self, timeout: float = 2.0) -> dict:
        info = {
            "ollama_binary": self.ollama_installed(),
            "ollama_url": self.ollama_base(),
            "ollama_running": False,
            "models": [],
            "running": [],
            "local_servers": [],
        }
        try:
            data = http.get_json(self.ollama_base() + "/api/tags", timeout=timeout)
            info["ollama_running"] = True
            info["models"] = [
                {
                    "name": m.get("name"),
                    "size": m.get("size", 0),
                    "modified": m.get("modified_at", ""),
                    "family": (m.get("details") or {}).get("family", ""),
                    "parameters": (m.get("details") or {}).get("parameter_size", ""),
                }
                for m in (data.get("models") or [])
            ]
            ps = http.get_json(self.ollama_base() + "/api/ps", timeout=timeout)
            info["running"] = [m.get("name") for m in (ps.get("models") or [])]
        except Exception:
            pass
        for pid in ("lmstudio", "llamacpp", "vllm"):
            prov = self.pm.get(pid)
            if not prov:
                continue
            try:
                data = http.get_json(prov.base_url.rstrip("/") + "/models", timeout=0.8)
                names = [m.get("id") for m in (data.get("data") or []) if m.get("id")]
                if names:
                    info["local_servers"].append({"provider": pid, "models": names, "url": prov.base_url})
            except Exception:
                continue
        return info

    def list_models(self) -> list[dict]:
        return self.status().get("models", [])

    def detect_and_enable(self) -> list[dict]:
        return self.pm.detect_local()

    def pull(self, name: str, progress_cb: Optional[Callable[[dict], None]] = None, timeout: float = 1800) -> str:
        name = (name or "").strip()
        if not name or not all(c.isalnum() or c in "._:/-" for c in name):
            raise LocalModelError("نام مدل معتبر نیست. مثال: qwen2.5:3b یا llama3.2:1b")
        base = self.ollama_base()
        if not self.status(timeout=1.5).get("ollama_running"):
            hint = (
                "Ollama نصب است ولی اجرا نشده. با دستور `ollama serve` اجرا کن."
                if self.ollama_installed()
                else "Ollama روی سرور پیدا نشد. برای نصب: curl -fsSL https://ollama.com/install.sh | sh"
            )
            raise LocalModelError(hint)
        payload = {"name": name, "stream": True}
        last_status = ""
        try:
            resp = http.open_stream("POST", base + "/api/pull", json_body=payload, timeout=timeout)
        except http.HTTPError as exc:
            raise LocalModelError(f"Ollama خطا داد ({exc.status}): {exc.body[:200]}") from None
        except http.NetworkError as exc:
            raise LocalModelError(str(exc)) from None
        try:
            for line in http.stream_lines(resp):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("error"):
                    raise LocalModelError(str(obj["error"]))
                last_status = obj.get("status") or last_status
                evt = {
                    "status": last_status,
                    "completed": obj.get("completed"),
                    "total": obj.get("total"),
                }
                if obj.get("completed") and obj.get("total"):
                    evt["percent"] = int(100 * obj["completed"] / obj["total"])
                if progress_cb:
                    progress_cb(evt)
        finally:
            try:
                resp.close()
            except Exception:
                pass
        # Register model in provider config
        prov = self.pm.get("ollama")
        if prov:
            models = prov.models
            if name not in models:
                models.append(name)
            self.pm.update("ollama", enabled=True, models=models, default_model=prov.default_model or name)
        return last_status or "success"

    def delete(self, name: str) -> None:
        name = (name or "").strip()
        if not name:
            raise LocalModelError("نام مدل را بده")
        base = self.ollama_base()
        try:
            http.request_json("DELETE", base + "/api/delete", json_body={"name": name}, timeout=30)
        except http.HTTPError as exc:
            raise LocalModelError(f"حذف مدل ناموفق بود ({exc.status}): {exc.body[:160]}") from None
        except http.NetworkError as exc:
            raise LocalModelError(str(exc)) from None
        prov = self.pm.get("ollama")
        if prov and name in prov.models:
            models = [m for m in prov.models if m != name]
            default = prov.default_model if prov.default_model in models else (models[0] if models else "")
            self.pm.update("ollama", models=models, default_model=default, enabled=bool(models))

    def install_ollama(self) -> tuple[bool, str]:
        """Install Ollama using its official script. Requires Linux and network."""
        if self.ollama_installed():
            return True, "Ollama از قبل نصب است."
        if not shutil.which("curl"):
            return False, "curl پیدا نشد. Ollama را دستی از https://ollama.com/download نصب کن."
        try:
            proc = subprocess.run(
                "curl -fsSL https://ollama.com/install.sh | sh",
                shell=True, capture_output=True, text=True, timeout=240,
            )
        except Exception as exc:
            return False, f"نصب ناموفق بود: {exc}"
        if proc.returncode == 0:
            return True, "Ollama نصب شد. اگر سرویس اجرا نشد: ollama serve"
        return False, f"نصب ناموفق بود (کد {proc.returncode}): {(proc.stderr or proc.stdout)[-300:]}"

    @staticmethod
    def format_size(size: int) -> str:
        try:
            size = float(size or 0)
        except Exception:
            return "?"
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if size < 1024 or unit == "TB":
                return f"{size:.1f}{unit}"
            size /= 1024
        return f"{size:.1f}TB"

    def format_status(self) -> str:
        s = self.status()
        lines = ["🤖 وضعیت مدل‌های لوکال", ""]
        if s["ollama_binary"]:
            lines.append("✅ برنامه Ollama روی سرور نصب است")
        else:
            lines.append("❌ برنامه Ollama نصب نیست — نصب: curl -fsSL https://ollama.com/install.sh | sh")
        if s["ollama_running"]:
            lines.append(f"🟢 سرویس Ollama در حال اجراست: {s['ollama_url']}")
        else:
            lines.append(f"🔴 سرویس Ollama در دسترس نیست ({s['ollama_url']}) — اجرا: ollama serve")
        if s["models"]:
            lines.append(f"\n📦 مدل‌های نصب‌شده ({len(s['models'])}):")
            for m in s["models"]:
                extra = " · ".join(x for x in (m.get("parameters"), m.get("family")) if x)
                lines.append(f"• {m['name']} — {self.format_size(m['size'])}" + (f" ({extra})" if extra else ""))
        else:
            lines.append("\n📭 هنوز مدل لوکالی نصب نشده است.")
        if s["running"]:
            lines.append("\n⚡ در حال اجرا: " + "، ".join(x for x in s["running"] if x))
        if s["local_servers"]:
            lines.append("\n🖥 سرورهای لوکال دیگر:")
            for srv in s["local_servers"]:
                lines.append(f"• {srv['provider']}: {', '.join(srv['models'][:4])}")
        return "\n".join(lines)
