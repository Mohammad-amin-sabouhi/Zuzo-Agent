"""Command line interface for Zuzo."""
from __future__ import annotations

import argparse
import sys
import time

from . import __version__
from .accounts import BaleSafirWizard, BotLoginWizard, TelegramUserWizard
from .agent import AgentError, TokenLimitError
from .bots.runner import run_bot, serve_all
from .local_models import LocalModelError
from .runtime import ZuzoRuntime
from .search import format_results, web_search
from .sorting import ENGINES, engine_menu, sort_text
from .terminal import StreamRenderer, TerminalApp, run_agent_stream
from .tokens import fmt_tokens
from .ui import banner, c, footer, mask_secret, print_banner, color_enabled


def _fix_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _rt(args) -> ZuzoRuntime:
    return ZuzoRuntime.create(home=getattr(args, "home", None))


def cmd_ask(args) -> int:
    rt = _rt(args)
    text = " ".join(args.text).strip()
    if not text:
        print("❌ متن پرسش خالی است.", file=sys.stderr)
        return 2
    renderer = StreamRenderer(show_route=False)
    try:
        res = run_agent_stream(rt, None, text, override=args.model, thinking=args.thinking, renderer=renderer)
        print(footer(res))
        return 0
    except (AgentError, TokenLimitError) as exc:
        print(c(f"❌ {exc}", "red"), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n⏹ متوقف شد.", file=sys.stderr)
        return 130
    finally:
        rt.close()


def cmd_chat(args) -> int:
    rt = _rt(args)
    try:
        TerminalApp(rt).run()
        return 0
    finally:
        rt.close()


def cmd_bot(args) -> int:
    rt = _rt(args)
    try:
        return run_bot(rt, args.platform)
    finally:
        rt.close()


def cmd_serve(args) -> int:
    rt = _rt(args)
    try:
        return serve_all(rt)
    finally:
        rt.close()


def cmd_login(args) -> int:
    rt = _rt(args)
    which = args.platform
    if not which:
        print("🔐 کدام حساب را وصل می‌کنی؟")
        print("  telegram       بات تلگرام (توکن BotFather)")
        print("  bale           بات بله (توکن BotFather بله)")
        print("  telegram-user  اکانت شخصی تلگرام (نیازمند telethon)")
        print("  bale-safir     ارسال پیام بله با سرویس سفیر")
        if not sys.stdin.isatty():
            print("مثال: ./zuzo login telegram", file=sys.stderr)
            return 2
        which = input("انتخاب: ").strip()
    if which in ("telegram", "bale"):
        wizard = BotLoginWizard(which, rt.cfg)
    elif which in ("telegram-user", "tg-user", "telegram_user"):
        wizard = TelegramUserWizard(rt.cfg)
    elif which in ("bale-safir", "safir", "bale_safir"):
        wizard = BaleSafirWizard(rt.cfg)
    else:
        print("❌ گزینه نامعتبر است.", file=sys.stderr)
        return 2
    text = wizard.first_prompt()
    while not wizard.done:
        print(c("─" * 40, "dim"))
        print(c(text, "white"))
        try:
            answer = input(c("› ", "orange", bold=True)).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nلغو شد.")
            return 130
        if answer.lower() in ("/cancel", "cancel", "لغو"):
            print("لغو شد.")
            return 1
        text = wizard.submit(answer)
    print(c("─" * 40, "dim"))
    print(c(text, "green"))
    return 0


def cmd_setup(args) -> int:
    rt = _rt(args)
    print_banner()
    print(c("  🛠 راه‌اندازی سریع Zuzo", "orange", bold=True))
    print(c("  پرووایدر رایگان Pollinations از قبل فعال است؛ بدون کلید API می‌توانی شروع کنی.", "dim"))
    print(c("  برای افزودن پرووایدر کلیددار/کاستوم، بات، یا مدل لوکال این راهنما را کامل کن.\n", "dim"))
    if not sys.stdin.isatty():
        print("  حالت غیرتعاملی: همه‌چیز با پیش‌فرض آماده است. از `zuzo ask \"سلام\"` یا `zuzo` استفاده کن.")
        rt.close()
        return 0
    try:
        answer = input(c("  پرووایدر کاستوم اضافه شود؟ [y/N]: ", "ice")).strip().lower()
        if answer in ("y", "yes", "بله", "ب"):
            app = TerminalApp(rt)
            app._add_provider_wizard()
        for platform, title in (("telegram", "تلگرام"), ("bale", "بله")):
            answer = input(c(f"  بات {title} را همین حالا وصل کنیم؟ [y/N]: ", "ice")).strip().lower()
            if answer in ("y", "yes", "بله", "ب"):
                wizard = BotLoginWizard(platform, rt.cfg)
                text = wizard.first_prompt()
                while not wizard.done:
                    print(c(text, "white"))
                    ans = input(c("  › ", "orange", bold=True)).strip()
                    if ans.lower() in ("/cancel", "cancel", "لغو"):
                        break
                    text = wizard.submit(ans)
                print(c(text, "green" if wizard.done else "gold"))
        print(c("\n  ✅ راه‌اندازی تمام شد.", "green"))
        print(c("  شروع چت: ./zuzo    ·    اجرای بات‌ها: ./zuzo serve", "ice"))
        return 0
    finally:
        rt.close()


def cmd_provider(args) -> int:
    rt = _rt(args)
    pm = rt.pm
    try:
        if args.action in ("list", "ls") or not args.action:
            for p in pm.all():
                icon = "🟢" if p.enabled else "⚪️"
                print(f"{icon} {p.id} — {p.name} [{p.type}/{p.tier}] · مدل: {p.default_model or '—'} · کلید: {'دارد' if p.api_key else '—'}")
            mode = rt.cfg.get("routing.mode")
            print(f"\nمسیریابی: {'دستی ' + str(rt.cfg.get('routing.pinned_provider')) + '/' + str(rt.cfg.get('routing.pinned_model')) if mode == 'pinned' else 'هوشمند'}")
            return 0
        if args.action == "add":
            if not args.name or not args.url or not args.model:
                print("❌ برای add این‌ها لازم است: --name --url --model [--key] [--type]", file=sys.stderr)
                return 2
            prov = pm.add(name=args.name, base_url=args.url, model=args.model, api_key=args.key or "", type=args.type or "")
            print(c(f"✅ پرووایدر ساخته شد: {prov.id}", "green"))
            ok, msg = pm.test(prov.id)
            print(c(("✅ " if ok else "⚠️ ") + msg, "green" if ok else "gold"))
            return 0 if ok else 1
        if args.action == "test":
            if not args.id:
                print("شناسه پرووایدر را بده.", file=sys.stderr)
                return 2
            ok, msg = pm.test(args.id)
            print(c(("✅ " if ok else "❌ ") + msg, "green" if ok else "red"))
            return 0 if ok else 1
        if args.action in ("remove", "rm"):
            if not args.id:
                print("شناسه پرووایدر را بده.", file=sys.stderr)
                return 2
            ok = pm.remove(args.id)
            print("🗑 حذف شد." if ok else "❌ پیدا نشد.")
            return 0 if ok else 1
        if args.action == "use":
            target = args.target or args.id or "auto"
            if target == "auto":
                rt.cfg.set("routing.mode", "auto")
                print("🤖 مسیریابی هوشمند فعال شد.")
                return 0
            resolved = pm.resolve_target(target)
            if not resolved:
                print("❌ پرووایدر یا مدل پیدا نشد.", file=sys.stderr)
                return 1
            prov, model = resolved
            rt.cfg.set("routing.mode", "pinned")
            rt.cfg.set("routing.pinned_provider", prov.id, save=False)
            rt.cfg.set("routing.pinned_model", model)
            print(f"📌 مدل ثابت شد: {prov.id}/{model}")
            return 0
        if args.action in ("enable", "disable"):
            if not args.id:
                print("شناسه پرووایدر را بده.", file=sys.stderr)
                return 2
            pm.set_enabled(args.id, args.action == "enable")
            print(f"{args.id} → {args.action}")
            return 0
        print("زیردستور نامعتبر است.", file=sys.stderr)
        return 2
    finally:
        rt.close()


def cmd_models(args) -> int:
    rt = _rt(args)
    lm = rt.local_models
    try:
        if args.action in ("status", "list", None):
            print(lm.format_status())
            return 0
        if args.action == "detect":
            found = lm.detect_and_enable()
            if not found:
                print("سرور مدل لوکالی پیدا نشد.")
                return 1
            for f in found:
                print(f"✅ {f['provider']}: {', '.join(f['models'][:6])}")
            return 0
        if args.action == "install":
            ok, msg = lm.install_ollama()
            print(("✅ " if ok else "❌ ") + msg)
            return 0 if ok else 1
        if args.action == "pull":
            if not args.name:
                print("نام مدل را بده: zuzo models pull qwen2.5:3b", file=sys.stderr)
                return 2
            print(f"⏳ دریافت {args.name} ...")
            last = [0.0]

            def progress(evt):
                now = time.time()
                if now - last[0] < 0.8:
                    return
                last[0] = now
                if evt.get("percent") is not None:
                    print(f"\r{evt.get('status', '')}: {evt['percent']}%   ", end="", flush=True)
                else:
                    print(f"\r{evt.get('status', '')}                    ", end="", flush=True)

            try:
                result = lm.pull(args.name, progress_cb=progress)
                print(f"\n✅ مدل {args.name} نصب شد ({result}).")
                return 0
            except LocalModelError as exc:
                print(f"\n❌ {exc}", file=sys.stderr)
                return 1
        if args.action in ("rm", "remove", "delete"):
            if not args.name:
                print("نام مدل را بده.", file=sys.stderr)
                return 2
            lm.delete(args.name)
            print(f"🗑 مدل حذف شد: {args.name}")
            return 0
        print("زیردستور نامعتبر است.", file=sys.stderr)
        return 2
    finally:
        rt.close()


def cmd_search(args) -> int:
    engines = [e.strip() for e in args.engines.split(",") if e.strip()] if args.engines else None
    resp = web_search(" ".join(args.query), engines=engines, max_results=args.limit)
    print(format_results(resp, max_results=args.limit))
    return 0 if resp.results else 1


def cmd_sort(args) -> int:
    if args.engine in ("list", "engines"):
        print(engine_menu())
        return 0
    if args.engine not in ENGINES:
        print(f"❌ موتور ناشناخته. موتورها: {', '.join(ENGINES)}", file=sys.stderr)
        return 2
    text = " ".join(args.text).replace("\\n", "\n")
    print(sort_text(text, engine=args.engine, query=args.query or ""))
    return 0


def cmd_tasks(args) -> int:
    rt = _rt(args)
    try:
        if args.action == "list" or not args.action:
            tasks = rt.store.list_tasks("local", limit=30)
            if not tasks:
                print("📭 کاری ثبت نشده.")
                return 0
            for t in tasks:
                print(f"#{t['id']} [{t['status']}] {t['title']}")
                for i, step in enumerate(t["plan"]):
                    print(f"   {'✅' if step.get('done') else '☐'} {i + 1}. {step['title']}")
            return 0
        if args.action == "add":
            title = " ".join(args.title or args.args or [])
            if not title:
                print("عنوان کار را بده.", file=sys.stderr)
                return 2
            tid = rt.store.create_task("local", title, steps=args.step or [])
            print(f"🗂 کار #{tid} ساخته شد.")
            return 0
        if args.action == "done":
            tid = args.id or (int(args.args[0]) if args.args and args.args[0].isdigit() else 0)
            task = rt.store.update_task(tid, status="done")
            print(f"✅ کار #{tid} انجام شد." if task else "❌ پیدا نشد.")
            return 0 if task else 1
        if args.action == "del":
            tid = args.id or (int(args.args[0]) if args.args and args.args[0].isdigit() else 0)
            print("🗑 حذف شد." if rt.store.delete_task(tid) else "❌ پیدا نشد.")
            return 0
        return 2
    finally:
        rt.close()


def cmd_memory(args) -> int:
    rt = _rt(args)
    try:
        if args.action == "list" or not args.action:
            items = rt.store.list_memory("local")
            if not items:
                print("🧠 حافظه خالی است.")
            for m in items:
                print(f"• {m['key']}: {m['value']}")
            return 0
        if args.action == "add":
            if not args.key or not args.value:
                print("استفاده: zuzo memory add <کلید> <مقدار>", file=sys.stderr)
                return 2
            rt.store.set_memory("local", args.key, " ".join(args.value), "manual")
            print("🧠 ذخیره شد.")
            return 0
        if args.action == "del":
            print("حذف شد." if rt.store.delete_memory("local", args.key or "") else "پیدا نشد.")
            return 0
        return 2
    finally:
        rt.close()


def cmd_skills(args) -> int:
    rt = _rt(args)
    try:
        if args.query:
            for s in rt.skills.match(" ".join(args.query), user_id="local", limit=8):
                print(f"🧩 {s.id}: {s.title} — {s.description}")
            return 0
        for s in rt.skills.all_skills("local"):
            print(f"• {s.id}: {s.title} — {s.description}")
        return 0
    finally:
        rt.close()


def cmd_tokens(args) -> int:
    rt = _rt(args)
    try:
        u = rt.store.usage_summary("local", hours=args.hours)
        print(f"🪙 مصرف {args.hours} ساعت: {u['total_tokens']:,} توکن در {u['calls']} فراخوانی")
        print(f"   ورودی {fmt_tokens(u['prompt_tokens'])} · خروجی {fmt_tokens(u['completion_tokens'])} · تفکر {fmt_tokens(u['reasoning_tokens'])}")
        for row in u["by_provider"]:
            print(f"   • {row['provider']}/{row['model']} — {fmt_tokens(row['total'] or 0)} ({row['calls']})")
        return 0
    finally:
        rt.close()


def cmd_status(args) -> int:
    rt = _rt(args)
    try:
        print(c(f"🦊 Zuzo {__version__}", "orange", bold=True))
        print(f"پوشه داده: {rt.cfg.home}")
        print(f"پوشه کاری: {rt.cfg.workspace}")
        enabled = [p.id for p in rt.pm.enabled()]
        print(f"پرووایدرهای فعال: {', '.join(enabled) or '—'}")
        mode = rt.cfg.get("routing.mode", "auto")
        print(f"مسیریابی: {'دستی ' + str(rt.cfg.get('routing.pinned_provider')) + '/' + str(rt.cfg.get('routing.pinned_model')) if mode == 'pinned' else 'هوشمند'}")
        print(f"تفکر: {rt.cfg.get('thinking')} · حالت: {rt.cfg.get('agent.mode')} · تأیید: {rt.cfg.get('agent.approval')}")
        for p in ("telegram", "bale"):
            b = rt.cfg.get(f"bots.{p}", {}) or {}
            print(f"بات {p}: {'متصل' if b.get('token') else 'متصل نیست'} · مالکان: {len(b.get('owner_ids') or [])}")
        print(f"Ollama: {'در دسترس' if rt.local_models.status(timeout=1.0).get('ollama_running') else 'در دسترس نیست'}")
        print(f"کامیت گیت: {rt.updater.current_commit() or '—'}")
        return 0
    finally:
        rt.close()


def cmd_doctor(args) -> int:
    rt = _rt(args)
    try:
        TerminalApp(rt).cmd_doctor([], "")
        return 0
    finally:
        rt.close()


def cmd_update(args) -> int:
    rt = _rt(args)
    try:
        if args.apply:
            res = rt.updater.apply()
            color = "green" if res.get("applied") else "gold"
        else:
            res = rt.updater.check()
            color = "green" if res.get("ok") else "red"
        print(c(res.get("message", ""), color))
        for line in (res.get("commits") or [])[:10]:
            print("  •", line)
        if res.get("available") and not args.apply:
            print("برای اعمال: zuzo update --apply")
        return 0 if res.get("ok", True) else 1
    finally:
        rt.close()


def cmd_version(args) -> int:
    print(f"Zuzo {__version__} — White Fox AI Agent")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zuzo",
        description="Zuzo — روباه سفید هوش مصنوعی روی سرور تو (چت ترمینال، بات تلگرام و بله، مدل لوکال)",
    )
    parser.add_argument("--home", help="پوشه داده Zuzo (پیش‌فرض: ~/.zuzo)")
    parser.add_argument("--version", "-v", action="version", version=f"Zuzo {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_chat = sub.add_parser("chat", help="چت تعاملی در ترمینال")
    p_chat.set_defaults(func=cmd_chat)

    p_ask = sub.add_parser("ask", help="پرسش یک‌باره و چاپ پاسخ")
    p_ask.add_argument("text", nargs="+", help="متن پرسش")
    p_ask.add_argument("--model", "-m", help="پرووایدر/مدل دلخواه مثل pollinations/openai-fast")
    p_ask.add_argument("--thinking", choices=["auto", "on", "off"], default=None, help="حالت تفکر")
    p_ask.add_argument("--deep", dest="thinking", action="store_const", const="on", help="معادل --thinking on")
    p_ask.set_defaults(func=cmd_ask)

    p_bot = sub.add_parser("bot", help="اجرای یک بات در پیش‌زمینه")
    p_bot.add_argument("platform", choices=["telegram", "bale"])
    p_bot.set_defaults(func=cmd_bot)

    p_serve = sub.add_parser("serve", help="اجرای همه بات‌های متصل روی سرور")
    p_serve.set_defaults(func=cmd_serve)

    p_login = sub.add_parser("login", help="اتصال مرحله‌به‌مرحله بات یا حساب تلگرام/بله")
    p_login.add_argument("platform", nargs="?", choices=["telegram", "bale", "telegram-user", "bale-safir"], help="نوع حساب")
    p_login.set_defaults(func=cmd_login)

    p_setup = sub.add_parser("setup", help="راه‌اندازی سریع پرووایدر و بات")
    p_setup.set_defaults(func=cmd_setup)

    p_prov = sub.add_parser("provider", help="مدیریت پرووایدرها")
    p_prov.add_argument("action", nargs="?", choices=["list", "add", "remove", "test", "use", "enable", "disable"], default="list")
    p_prov.add_argument("id", nargs="?", help="شناسه پرووایدر")
    p_prov.add_argument("--name")
    p_prov.add_argument("--url")
    p_prov.add_argument("--model")
    p_prov.add_argument("--key", default="")
    p_prov.add_argument("--type", default="", choices=["", "openai", "ollama", "anthropic", "pollinations"])
    p_prov.add_argument("--target", help="برای use: provider/model یا auto")
    p_prov.set_defaults(func=cmd_provider)

    p_model = sub.add_parser("model", help="انتخاب مدل (میان‌بر provider use)")
    p_model.add_argument("target", nargs="?", default="list", help="provider/model یا auto یا list")
    p_model.add_argument("--name")
    p_model.add_argument("--url")
    p_model.add_argument("--model")
    p_model.add_argument("--key", default="")
    p_model.add_argument("--type", default="", choices=["", "openai", "ollama", "anthropic", "pollinations"])
    p_model.set_defaults(func=cmd_model_shortcut)

    p_models = sub.add_parser("models", help="مدیریت مدل‌های لوکال Ollama")
    p_models.add_argument("action", nargs="?", choices=["status", "list", "detect", "pull", "rm", "remove", "delete", "install"], default="status")
    p_models.add_argument("name", nargs="?", help="نام مدل برای pull/rm")
    p_models.set_defaults(func=cmd_models)

    p_search = sub.add_parser("search", help="جستجوی چندموتوره وب")
    p_search.add_argument("query", nargs="+")
    p_search.add_argument("--engines", help="لیست موتورها با کاما: duckduckgo,wikipedia,mojeek")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.set_defaults(func=cmd_search)

    p_sort = sub.add_parser("sort", help="مرتب‌سازی یا خلاصه‌سازی متن")
    p_sort.add_argument("engine", help="نام موتور یا list")
    p_sort.add_argument("text", nargs="*", help="متن (از \\n برای خط جدید استفاده کن)")
    p_sort.add_argument("--query", "-q", default="", help="پرسش برای موتورهای relevance/semantic/summarize")
    p_sort.set_defaults(func=cmd_sort)

    p_tasks = sub.add_parser("tasks", help="مدیریت کارها و برنامه‌ها")
    p_tasks.add_argument("action", nargs="?", choices=["list", "add", "done", "del"], default="list")
    p_tasks.add_argument("args", nargs="*")
    p_tasks.add_argument("--id", type=int, default=0)
    p_tasks.add_argument("--step", action="append")
    p_tasks.add_argument("--title", nargs="*", default=[])
    p_tasks.set_defaults(func=cmd_tasks)

    p_mem = sub.add_parser("memory", help="مدیریت حافظه بلندمدت")
    p_mem.add_argument("action", nargs="?", choices=["list", "add", "del"], default="list")
    p_mem.add_argument("key", nargs="?")
    p_mem.add_argument("value", nargs="*")
    p_mem.set_defaults(func=cmd_memory)

    p_skills = sub.add_parser("skills", help="فهرست یا جستجوی مهارت‌ها")
    p_skills.add_argument("query", nargs="*")
    p_skills.set_defaults(func=cmd_skills)

    p_tokens = sub.add_parser("tokens", help="خلاصه مصرف توکن")
    p_tokens.add_argument("--hours", type=float, default=24)
    p_tokens.set_defaults(func=cmd_tokens)

    p_status = sub.add_parser("status", help="وضعیت کلی Zuzo")
    p_status.set_defaults(func=cmd_status)

    p_doctor = sub.add_parser("doctor", help="بررسی سلامت نصب، پرووایدرها و سرویس‌ها")
    p_doctor.set_defaults(func=cmd_doctor)

    p_update = sub.add_parser("update", help="بروزرسانی سورس از GitHub")
    p_update.add_argument("--apply", action="store_true", help="اعمال بروزرسانی (git fast-forward)")
    p_update.set_defaults(func=cmd_update)

    p_ver = sub.add_parser("version", help="نمایش نسخه")
    p_ver.set_defaults(func=cmd_version)
    return parser


def cmd_model_shortcut(args) -> int:
    target = getattr(args, "target", "list")
    if target == "list":
        return cmd_provider(argparse.Namespace(home=args.home, action="list", id=None, name=None, url=None, model=None, key="", type="", target=None))
    ns = argparse.Namespace(home=args.home, action="use", id=None, name=None, url=None, model=None, key="", type="", target=target)
    return cmd_provider(ns)


def main(argv: list[str] | None = None) -> int:
    _fix_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        return cmd_chat(args)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
