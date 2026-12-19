"""Smart routing: match message difficulty and task type to the best provider."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .difficulty import Difficulty
from .providers import NoProviderError, Provider, ProviderManager

TIER_PREF = {
    "easy": {"fast": 32, "balanced": 22, "strong": 14},
    "medium": {"fast": 18, "balanced": 28, "strong": 24},
    "hard": {"fast": 8, "balanced": 18, "strong": 32},
    "expert": {"fast": 4, "balanced": 12, "strong": 34},
}

CATEGORY_LABEL = {
    "chat": "گفتگو",
    "code": "کدنویسی",
    "research": "پژوهش",
    "reasoning": "تحلیل و استدلال",
    "planning": "برنامه‌ریزی",
    "creative": "نگارش",
    "translation": "ترجمه",
}


@dataclass
class RouteChoice:
    provider: Provider
    model: str
    reason: str
    fallbacks: list[tuple[Provider, str]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.provider.id}/{self.model}"


class Router:
    def __init__(self, pm: ProviderManager, cfg):
        self.pm = pm
        self.cfg = cfg

    def _override_choice(self, override: Optional[str]) -> Optional[tuple[Provider, str]]:
        if not override:
            return None
        resolved = self.pm.resolve_target(override)
        if not resolved:
            return None
        prov, model = resolved
        if not prov.base_url:
            return None
        return prov, model

    def _score(self, prov: Provider, diff: Difficulty) -> tuple[float, list[str]]:
        notes: list[str] = []
        tier_score = TIER_PREF.get(diff.level, TIER_PREF["medium"]).get(prov.tier, 15)
        score = float(tier_score)
        if diff.level in ("hard", "expert") and prov.tier == "strong":
            notes.append("مدل قوی برای پیام سخت")
        elif diff.level == "easy" and prov.tier == "fast":
            notes.append("مدل سریع برای پیام آسان")
        score += min(12, max(0, prov.priority)) * 0.5
        if prov.free:
            score += 4
        if prov.local:
            score += 15 if self.cfg.get("routing.prefer_local", False) else 3
            if self.cfg.get("routing.prefer_local", False):
                notes.append("ترجیح مدل لوکال")
        if diff.needs_tools and prov.type in ("openai", "ollama", "pollinations", "anthropic"):
            score += 2
        health = self.pm.health.get(prov.id) or {}
        fails = int(health.get("fails", 0) or 0)
        if fails:
            score -= 8 * fails
            notes.append(f"خطاهای اخیر: {fails}")
        if not self.pm.is_available(prov.id):
            score -= 100
            notes.append("در دوره خنک‌شدن")
        latency = float(health.get("latency", 0) or 0)
        if latency:
            score += max(-4.0, min(4.0, 6.0 - latency * 1.5))
        return score, notes

    def candidates(self, diff: Difficulty, override: Optional[str] = None) -> list[tuple[Provider, str, str]]:
        out: list[tuple[Provider, str, str]] = []
        seen: set[tuple[str, str]] = set()

        def push(prov: Provider, model: str, reason: str) -> None:
            model = (model or prov.pick_model() or "").strip()
            if not prov or not model or not prov.base_url:
                return
            key = (prov.id, model)
            if key in seen:
                return
            seen.add(key)
            out.append((prov, model, reason))

        # 1) explicit override
        ov = self._override_choice(override)
        if ov:
            push(ov[0], ov[1], "انتخاب دستی کاربر")

        # 2) pinned provider/model
        if self.cfg.get("routing.mode") == "pinned":
            pinned_pid = self.cfg.get("routing.pinned_provider", "")
            pinned_model = self.cfg.get("routing.pinned_model", "")
            prov = self.pm.get(pinned_pid) if pinned_pid else None
            if prov:
                push(prov, pinned_model or prov.pick_model(), "پرووایدر ثابت‌شده در تنظیمات")

        # 3) scored enabled providers
        scored: list[tuple[float, Provider, str, str]] = []
        for prov in self.pm.enabled():
            if not prov.model_list():
                continue
            score, notes = self._score(prov, diff)
            reason_bits = notes[:2]
            if not reason_bits:
                reason_bits = [f"سطح {diff.label_fa} · {CATEGORY_LABEL.get(diff.category, diff.category)}"]
            scored.append((score, prov, prov.pick_model(), " · ".join(reason_bits)))
        scored.sort(key=lambda x: (-x[0], -x[1].priority, x[1].id))
        for _, prov, model, reason in scored:
            push(prov, model, reason)
            # extra configured models of the same provider as later fallbacks
            for extra in prov.model_list():
                if extra != model:
                    push(prov, extra, reason + " (مدل جایگزین)")

        # 4) disabled providers as last resort when auto routing has nothing enabled
        if not out:
            for prov in self.pm.all():
                if prov.model_list() and prov.base_url:
                    push(prov, prov.pick_model(), "پرووایدر غیرفعال — فعال‌سازی خودکار")
        return out

    def choose(self, diff: Difficulty, override: Optional[str] = None) -> RouteChoice:
        cands = self.candidates(diff, override=override)
        if not cands:
            raise NoProviderError(
                "هیچ پرووایدر فعالی با مدل مشخص وجود ندارد. "
                "از /providers یک پرووایدر اضافه کن (مثلاً Pollinations رایگان) یا یک مدل لوکال نصب کن."
            )
        primary = cands[0]
        fallbacks = [(p, m) for p, m, _ in cands[1:8] if (p.id, m) != (primary[0].id, primary[1])]
        return RouteChoice(provider=primary[0], model=primary[1], reason=primary[2], fallbacks=fallbacks)
