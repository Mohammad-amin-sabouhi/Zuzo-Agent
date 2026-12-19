"""Zuzo agent runtime: classify → route → think → act with tools → answer."""
from __future__ import annotations

import concurrent.futures
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from . import __version__
from .difficulty import Difficulty, analyze as analyze_difficulty
from .providers import (
    NoProviderError, Provider, ProviderError, ProviderManager, chat as provider_chat,
)
from .router import RouteChoice, Router
from .tokens import Usage, estimate_messages_tokens
from .tools import (
    READONLY_TOOLS, TOOL_DEFS, ToolContext, run_tool, tool_schemas,
)

PERSONA = (
    "تو «Zuzo» هستی؛ یک ایجنت هوش مصنوعی سروری با شخصیت روباه سفید: تیز، وفادار و سریع. "
    "پاسخ‌ها را دقیق، صریح و کاربردی بده و از تعارف و مقدمه‌چینی اضافه پرهیز کن. "
    "زبان پیش‌فرض فارسی است؛ اگر کاربر زبان دیگری بنویسد با همان زبان پاسخ بده. "
    "هرگز ادعای انجام کاری را که انجام نداده‌ای نکن. اگر ابزار لازم است از ابزارها استفاده کن و "
    "نتیجه ابزار را بررسی کن. اگر اطلاعات کافی نیست صادقانه بگو یا بپرس. "
    "برای پاسخ‌های کوتاه، کوتاه بنویس؛ برای کارهای پیچیده ساختارمند باش."
)

TOOL_GUIDE = (
    "ابزارها: برای جستجوی وب، خواندن/نوشتن فایل، اجرای دستور یا کد، برنامه‌ریزی کارها، حافظه و مهارت‌ها "
    "از ابزارهای موجود استفاده کن. دستورها را کوتاه و امن نگه دار. اگر مدل ابزار بومی را صدا نزند، "
    "می‌توانی در یک بلوک دقیقاً به این شکل ابزار را درخواست کنی: "
    'TOOL_CALL: {"name": "web_search", "arguments": {"query": "..."}}'
)

REACT_RE = re.compile(
    r'(?:TOOL_CALL\s*:|<tool_call>)\s*(\{.*?\})\s*(?:</tool_call>)?',
    re.S,
)
REMEMBER_RE = re.compile(
    r"(?:یادت باشه|به یاد داشته باش|به خاطر بسپار|remember(?:\s+that)?)\s*[:،,]?\s*(.+)",
    re.I,
)


class AgentError(Exception):
    pass


class TokenLimitError(AgentError):
    pass


@dataclass
class TurnResult:
    text: str
    thinking: str = ""
    usage: Usage = field(default_factory=Usage)
    provider: str = ""
    model: str = ""
    difficulty: Optional[Difficulty] = None
    elapsed: float = 0.0
    steps: int = 0
    tool_calls: list[dict] = field(default_factory=list)
    route_reason: str = ""
    session_id: str = ""
    learned_skill: str = ""
    error: str = ""
    reasoning_effort: str = ""

    @property
    def tool_count(self) -> int:
        return len(self.tool_calls)


REACT_MARKER_RE = re.compile(r"TOOL_CALL\s*:|<tool_call>", re.I)


def _parse_react_calls(text: str) -> list[dict]:
    calls: list[dict] = []
    text = text or ""
    idx = 0
    decoder = json.JSONDecoder()
    while True:
        m = REACT_MARKER_RE.search(text, idx)
        if not m:
            break
        start = text.find("{", m.end())
        if start < 0:
            break
        try:
            obj, end = decoder.raw_decode(text[start:])
        except Exception:
            idx = m.end()
            continue
        idx = start + max(1, end)
        if not isinstance(obj, dict):
            continue
        name = obj.get("name")
        if name not in TOOL_DEFS:
            continue
        args = obj.get("arguments", obj.get("parameters", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if not isinstance(args, dict):
            args = {}
        calls.append({
            "id": "react_" + uuid.uuid4().hex[:10],
            "name": name,
            "arguments": args,
            "raw_arguments": json.dumps(obj, ensure_ascii=False),
        })
    return calls


class Agent:
    def __init__(
        self,
        cfg,
        store,
        pm: ProviderManager,
        skills,
        local_models=None,
        accounts=None,
        updater=None,
    ):
        self.cfg = cfg
        self.store = store
        self.pm = pm
        self.skills = skills
        self.local_models = local_models
        self.accounts = accounts
        self.updater = updater
        self.router = Router(pm, cfg)

    # ------------------------------------------------------------ prompts
    def _system_prompt(
        self,
        *,
        user_id: str,
        diff: Difficulty,
        skills: list,
        mode: str,
        thinking: bool,
        platform: str,
        extra: str = "",
    ) -> str:
        parts = [PERSONA, TOOL_GUIDE]
        parts.append(
            f"سطح پیام: {diff.label_fa} ({diff.level}) · دسته: {diff.category}. "
            f"حالت اجرا: {'برنامه‌ریزی (فقط خواندن؛ تغییر فایل و اجرای دستور ممنوع)' if mode == 'plan' else 'ساخت و اجرا'}."
        )
        if thinking:
            parts.append("حالت تفکر عمیق فعال است: پیش از پاسخ نهایی، مسئله را دقیق تحلیل کن و مراحل را بسنج.")
        parts.append(f"پلتفرم: {platform} · نسخه Zuzo: {__version__} · زمان سرور: {time.strftime('%Y-%m-%d %H:%M')}")
        mem = self.store.list_memory(user_id, limit=20)
        if mem:
            lines = [f"- {m['key']}: {str(m['value'])[:300]}" for m in mem]
            parts.append("حافظه بلندمدت کاربر:\n" + "\n".join(lines))
        if skills:
            for skill in skills[:2]:
                parts.append(f"مهارت فعال «{skill.title}»:\n{skill.body[:1200]}")
        if extra:
            parts.append(extra)
        return "\n\n".join(parts)

    def _history_messages(self, session_id: str, limit: int) -> list[dict]:
        rows = self.store.get_messages(session_id, limit=limit, ascending=True)
        out: list[dict] = []
        for row in rows:
            role = row.get("role")
            content = row.get("content") or ""
            if not content.strip():
                continue
            if role == "user":
                out.append({"role": "user", "content": content})
            elif role == "assistant":
                out.append({"role": "assistant", "content": content})
            elif role == "summary":
                out.append({"role": "system", "content": "خلاصه گفتگوی قبلی:\n" + content})
        # Never start with an assistant message
        while out and out[0]["role"] == "assistant":
            out.pop(0)
        return out

    def _make_ctx(
        self,
        *,
        user_id: str,
        platform: str,
        session_id: str,
        mode: str,
        approval: str,
        approval_cb,
        on_event,
    ) -> ToolContext:
        return ToolContext(
            cfg=self.cfg,
            store=self.store,
            skills=self.skills,
            pm=self.pm,
            local_models=self.local_models,
            accounts=self.accounts,
            updater=self.updater,
            user_id=str(user_id),
            platform=platform,
            session_id=session_id,
            mode=mode,
            approval=approval,
            approval_cb=approval_cb,
            emit=on_event,
        )

    # --------------------------------------------------------------- chat
    def _call_with_fallback(
        self,
        choice: RouteChoice,
        messages: list[dict],
        tools: Optional[list[dict]],
        use_thinking: bool,
        on_event: Callable[[dict], None],
        stream_enabled: bool = True,
    ) -> tuple[Any, Provider, str]:
        attempts: list[tuple[Provider, str]] = [(choice.provider, choice.model)] + list(choice.fallbacks)
        errors: list[str] = []
        emitted_content = False

        def stream_cb(kind: str, text: str) -> None:
            nonlocal emitted_content
            if not stream_enabled:
                return
            if kind == "content" and text:
                emitted_content = True
            on_event({"type": "thinking_delta" if kind == "thinking" else "text_delta", "text": text})

        fallback_allowed = bool(self.cfg.get("routing.fallback", True))
        for idx, (prov, model) in enumerate(attempts):
            if idx > 0:
                if not fallback_allowed:
                    break
                if not self.pm.is_available(prov.id) and idx < len(attempts) - 1:
                    continue
                on_event({"type": "status", "text": f"🔁 تلاش با پرووایدر جایگزین: {prov.id}/{model}"})
            started = time.time()
            try:
                result = provider_chat(
                    prov, model, messages, tools=tools, thinking=use_thinking,
                    stream_cb=stream_cb if stream_enabled else None, timeout=150,
                )
                self.pm.record_success(prov.id, time.time() - started)
                if idx > 0:
                    on_event({"type": "route_switch", "provider": prov.id, "model": model})
                return result, prov, model
            except ProviderError as exc:
                self.pm.record_failure(prov.id)
                errors.append(f"{prov.id}/{model}: {exc.message}")
                on_event({"type": "provider_error", "provider": prov.id, "model": model, "message": exc.message})
                if emitted_content or not exc.retryable:
                    break
                continue
            except Exception as exc:
                errors.append(f"{prov.id}/{model}: {exc}")
                on_event({"type": "provider_error", "provider": prov.id, "model": model, "message": str(exc)})
                if emitted_content:
                    break
                continue
        raise AgentError("پاسخی از پرووایدرها دریافت نشد. " + (" | ".join(errors[-3:]) if errors else ""))

    def run_turn(
        self,
        session_id: Optional[str],
        user_text: str,
        *,
        user_id: str = "local",
        platform: str = "cli",
        on_event: Optional[Callable[[dict], None]] = None,
        override: Optional[str] = None,
        thinking: Optional[str] = None,
        max_steps: Optional[int] = None,
        approval_cb: Optional[Callable[[str, str, str], bool]] = None,
        mode: Optional[str] = None,
        approval: Optional[str] = None,
        save_user_message: bool = True,
        stream_enabled: bool = True,
        extra_system: str = "",
    ) -> TurnResult:
        t_start = time.time()
        emit = on_event or (lambda evt: None)
        user_text = (user_text or "").strip()
        if not user_text:
            raise AgentError("پیام خالی است")

        # Daily token cap
        cap = int(self.cfg.get("tokens.daily_cap", 0) or 0)
        if cap > 0:
            used = self.store.tokens_last_24h(user_id=str(user_id))
            if used >= cap:
                raise TokenLimitError(
                    f"سقف مصرف توکن ۲۴ ساعته پر شد ({used:,} از {cap:,}). "
                    "از /tokens وضعیت را ببین یا در تنظیمات سقف را تغییر بده."
                )

        session_id = self.store.ensure_session(session_id, platform=platform, user_id=str(user_id))
        if save_user_message:
            self.store.add_message(session_id, "user", user_text)
            self.store.set_session_title(session_id, user_text[:70])

        diff = analyze_difficulty(user_text)
        mode = mode or self.cfg.get("agent.mode", "build")
        approval = approval or self.cfg.get("agent.approval", "smart")
        max_steps = int(max_steps or self.cfg.get("agent.max_steps", 12) or 12)

        think_mode = (thinking or self.cfg.get("thinking", "auto") or "auto").lower()
        if think_mode == "on":
            use_thinking = True
        elif think_mode == "off":
            use_thinking = False
        else:
            use_thinking = diff.wants_thinking

        try:
            choice = self.router.choose(diff, override=override)
        except NoProviderError as exc:
            raise AgentError(str(exc)) from None

        matched_skills = self.skills.match(user_text, user_id=str(user_id), limit=2)
        system_prompt = self._system_prompt(
            user_id=str(user_id), diff=diff, skills=matched_skills, mode=mode,
            thinking=use_thinking, platform=platform, extra=extra_system,
        )

        history_limit = max(4, int(self.cfg.get("agent.history_limit", 24) or 24))
        messages: list[dict] = [{"role": "system", "content": system_prompt}]
        messages.extend(self._history_messages(session_id, history_limit))
        if not save_user_message:
            messages.append({"role": "user", "content": user_text})
        # Make sure latest user message is the current one
        if messages[-1].get("content") != user_text:
            messages.append({"role": "user", "content": user_text})

        # Trim old history if prompt grows too large
        while len(messages) > 3 and estimate_messages_tokens(messages) > 24000:
            idx = 1
            if messages[idx]["role"] == "system":
                break
            messages.pop(idx)

        blocked_in_plan = {"write_file", "edit_file", "shell", "run_python", "account_send"}
        tool_names = [n for n in TOOL_DEFS if not (mode == "plan" and n in blocked_in_plan)]
        schemas = tool_schemas(tool_names)

        ctx = self._make_ctx(
            user_id=str(user_id), platform=platform, session_id=session_id, mode=mode,
            approval=approval, approval_cb=approval_cb, on_event=emit,
        )

        emit({
            "type": "route",
            "provider": choice.provider.id,
            "model": choice.model,
            "reason": choice.reason,
            "difficulty": diff.to_dict(),
            "thinking": use_thinking,
            "skills": [s.title for s in matched_skills],
        })

        total_usage = Usage()
        all_thinking: list[str] = []
        tool_events: list[dict] = []
        final_text = ""
        final_thinking = ""
        final_provider = choice.provider
        final_model = choice.model
        steps = 0

        for step in range(max_steps):
            steps = step + 1
            last_step = step == max_steps - 1
            step_tools = schemas if not last_step else None
            if last_step and step > 0:
                messages.append({
                    "role": "user",
                    "content": "سقف مراحل ابزار پر شد. بدون فراخوانی ابزار، پاسخ نهایی و کامل را بده.",
                })
            result, prov_used, model_used = self._call_with_fallback(
                choice, messages, step_tools, use_thinking, emit, stream_enabled=stream_enabled,
            )
            final_provider, final_model = prov_used, model_used
            total_usage.add(result.usage)
            if result.thinking:
                all_thinking.append(result.thinking)
                if not stream_enabled:
                    emit({"type": "thinking_delta", "text": result.thinking})
            # Native tool calls
            calls = list(result.tool_calls)
            if not calls and result.text:
                calls = _parse_react_calls(result.text)
            if calls:
                # Record assistant turn that requested tools
                if result.tool_calls:
                    assistant_msg = {
                        "role": "assistant",
                        "content": result.text or "",
                        "tool_calls": [
                            {
                                "id": c["id"],
                                "type": "function",
                                "function": {"name": c["name"], "arguments": c.get("raw_arguments") or json.dumps(c.get("arguments") or {}, ensure_ascii=False)},
                            }
                            for c in result.tool_calls
                        ],
                    }
                    messages.append(assistant_msg)
                else:
                    # ReAct fallback: keep assistant text, answer with user tool results
                    messages.append({"role": "assistant", "content": result.text or ""})
                tool_outputs: list[str] = []
                for call in calls:
                    name = call["name"]
                    args = call.get("arguments") or {}
                    emit({"type": "tool_call", "tool": name, "arguments": args})
                    tool_result = run_tool(ctx, name, args)
                    tool_events.append({
                        "id": call["id"], "name": name, "arguments": args,
                        "ok": tool_result.ok, "output": tool_result.output[:1500], "denied": tool_result.denied,
                    })
                    emit({"type": "tool_result", "tool": name, "ok": tool_result.ok, "output": tool_result.output[:500]})
                    if result.tool_calls:
                        messages.append({
                            "role": "tool", "tool_call_id": call["id"], "name": name,
                            "content": tool_result.output,
                        })
                    else:
                        tool_outputs.append(f"[{name}] {'موفق' if tool_result.ok else 'خطا'}:\n{tool_result.output}")
                if not result.tool_calls:
                    messages.append({
                        "role": "user",
                        "content": "نتیجه ابزار:\n" + "\n\n".join(tool_outputs) + "\n\nحالا بر اساس نتیجه، ادامه بده یا پاسخ نهایی را بده.",
                    })
                continue
            final_text = (result.text or "").strip()
            final_thinking = "\n\n".join(t for t in all_thinking if t).strip()
            break

        if not final_text:
            if final_thinking:
                final_text = "پاسخ نهایی به‌صورت متن برنگشت. لطفاً پرسش را دقیق‌تر بپرس یا مدل دیگری را امتحان کن."
            else:
                final_text = "(پاسخی دریافت نشد)"

        # Save assistant message
        self.store.add_message(
            session_id, "assistant", final_text, thinking=final_thinking,
            provider=final_provider.id, model=final_model,
            tokens_prompt=total_usage.prompt_tokens, tokens_completion=total_usage.completion_tokens,
            meta={"difficulty": diff.to_dict(), "steps": steps, "tools": [e["name"] for e in tool_events]},
        )
        self.store.record_usage(
            total_usage, user_id=str(user_id), platform=platform,
            provider=final_provider.id, model=final_model,
        )

        # Auto memory (explicit remember phrases)
        if self.cfg.get("agent.auto_memory", True):
            m = REMEMBER_RE.search(user_text)
            if m:
                fact = m.group(1).strip().strip(".!؟?")
                if 2 <= len(fact) <= 500:
                    key = fact[:48]
                    try:
                        self.store.set_memory(str(user_id), key, fact, "auto")
                    except Exception:
                        pass

        # Self-improving skills
        learned = ""
        if self.cfg.get("agent.auto_skills", True) and len(tool_events) >= 3:
            try:
                skill = self.skills.maybe_learn(str(user_id), user_text, final_text, len(tool_events), diff)
                if skill:
                    learned = skill.title
                    emit({"type": "learned", "title": skill.title, "id": skill.id})
            except Exception:
                pass

        elapsed = time.time() - t_start
        return TurnResult(
            text=final_text,
            thinking=final_thinking,
            usage=total_usage,
            provider=final_provider.id,
            model=final_model,
            difficulty=diff,
            elapsed=elapsed,
            steps=steps,
            tool_calls=tool_events,
            route_reason=choice.reason,
            session_id=session_id,
            learned_skill=learned,
        )

    # ---------------------------------------------------------------- MoA
    def mix_of_agents(
        self,
        user_text: str,
        *,
        user_id: str = "local",
        platform: str = "cli",
        session_id: Optional[str] = None,
        on_event: Optional[Callable[[dict], None]] = None,
        max_models: int = 3,
    ) -> TurnResult:
        """Ask several providers in parallel, then let a judge synthesize one answer."""
        started = time.time()
        emit = on_event or (lambda e: None)
        user_text = (user_text or "").strip()
        if not user_text:
            raise AgentError("پیام خالی است")
        diff = analyze_difficulty(user_text)
        providers: list[tuple[Provider, str]] = []
        for prov in self.pm.enabled():
            if prov.model_list() and prov.base_url:
                providers.append((prov, prov.pick_model()))
        if not providers:
            raise NoProviderError("هیچ پرووایدر فعالی وجود ندارد.")
        providers = providers[:max_models]
        if len(providers) == 1:
            return self.run_turn(
                session_id, user_text, user_id=user_id, platform=platform,
                on_event=on_event, extra_system="این پاسخ در حالت ترکیبی (MoA) است.",
            )

        emit({"type": "status", "text": f"🧠 رأی‌گیری موازی از {len(providers)} مدل..."})
        sys_msg = {"role": "system", "content": PERSONA[:400] + " پاسخ را دقیق و نسبتاً کوتاه بده."}
        msgs = [sys_msg, {"role": "user", "content": user_text}]
        answers: list[tuple[str, str, Usage]] = []
        errors: list[str] = []

        def ask(prov: Provider, model: str):
            started_one = time.time()
            try:
                res = provider_chat(prov, model, msgs, tools=None, stream_cb=None, timeout=120)
                self.pm.record_success(prov.id, time.time() - started_one)
                return f"{prov.id}/{model}", res.text.strip(), res.usage
            except Exception as exc:
                self.pm.record_failure(prov.id)
                return f"{prov.id}/{model}", f"__ERROR__ {exc}", Usage()

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(providers)) as pool:
            futs = [pool.submit(ask, p, m) for p, m in providers]
            for fut in concurrent.futures.as_completed(futs):
                label, text, usage = fut.result()
                if text.startswith("__ERROR__"):
                    errors.append(f"{label}: {text[10:]}")
                elif text:
                    answers.append((label, text, usage))
                    emit({"type": "status", "text": f"✅ پاسخ از {label} دریافت شد"})
        total = Usage()
        for _, _, u in answers:
            total.add(u)
        if not answers:
            raise AgentError("هیچ مدلی در حالت ترکیبی پاسخ نداد. " + " | ".join(errors[-2:]))
        if len(answers) == 1:
            text = answers[0][1]
        else:
            choice = self.router.choose(diff)
            judge_msgs = [
                {"role": "system", "content": (
                    "تو داور نهایی Zuzo هستی. چند پاسخ از مدل‌های مختلف داری. "
                    "بهترین بخش‌ها را ترکیب کن، تناقض‌ها را با تحلیل خودت حل کن و یک پاسخ نهایی "
                    "منسجم، دقیق و کامل به زبان کاربر بنویس. نام مدل‌ها را در پاسخ نیاور."
                )},
                {"role": "user", "content": "پرسش کاربر:\n" + user_text + "\n\nپاسخ‌های کاندید:\n" + "\n\n".join(
                    f"--- کاندید {i + 1} ({label}) ---\n{text}" for i, (label, text, _) in enumerate(answers)
                )},
            ]
            try:
                judge = provider_chat(choice.provider, choice.model, judge_msgs, tools=None, stream_cb=None, timeout=150)
                text = judge.text.strip()
                total.add(judge.usage)
                emit({"type": "route", "provider": choice.provider.id, "model": choice.model, "reason": "داور نهایی MoA"})
            except Exception as exc:
                text = "\n\n".join(f"### {label}\n{t}" for label, t, _ in answers)
                errors.append(f"داور: {exc}")
        if session_id:
            self.store.add_message(session_id, "user", user_text)
            self.store.add_message(
                session_id, "assistant", text, provider="moa", model=f"{len(answers)} models",
                tokens_prompt=total.prompt_tokens, tokens_completion=total.completion_tokens,
            )
        self.store.record_usage(total, user_id=str(user_id), platform=platform, provider="moa", model=f"{len(answers)} models")
        return TurnResult(
            text=text, usage=total, provider="moa", model=f"{len(answers)} models", difficulty=diff,
            elapsed=time.time() - started, steps=len(answers) + 1, session_id=session_id or "",
            route_reason="ترکیب چند مدل (MoA)",
        )

    # ------------------------------------------------------------ compact
    def compact_session(self, session_id: str, user_id: str = "local") -> str:
        rows = self.store.get_messages(session_id, ascending=True)
        if len(rows) < 6:
            return "گفتگو به‌اندازه کافی کوتاه است و نیازی به فشرده‌سازی ندارد."
        keep_n = 6
        old, recent = rows[:-keep_n], rows[-keep_n:]
        transcript = "\n".join(
            f"{'کاربر' if r['role'] == 'user' else 'دستیار'}: {(r['content'] or '')[:1200]}"
            for r in old if r["role"] in ("user", "assistant")
        )[:14000]
        diff = Difficulty("medium", 30, "chat")
        prov = self.router.choose(diff).provider
        model = prov.pick_model()
        try:
            res = provider_chat(prov, model, [
                {"role": "system", "content": "این گفتگو را در حداکثر ۳۰۰ کلمه به فارسی خلاصه کن. حقایق مهم، تصمیم‌ها، کدها و کارهای باقی‌مانده را نگه دار."},
                {"role": "user", "content": transcript},
            ], timeout=120)
            summary = res.text.strip()
            self.store.record_usage(res.usage, user_id=str(user_id), platform="cli", provider=prov.id, model=model)
        except Exception as exc:
            return f"فشرده‌سازی ناموفق بود: {exc}"
        if not summary:
            return "خلاصه‌ای ساخته نشد."
        self.store.clear_session(session_id)
        self.store.add_message(session_id, "summary", summary)
        for r in recent:
            if r["role"] in ("user", "assistant"):
                self.store.add_message(session_id, r["role"], r["content"] or "", thinking=r.get("thinking") or "")
        return f"🗜 گفتگو فشرده شد؛ {len(old)} پیام قدیمی با یک خلاصه جایگزین شد."
