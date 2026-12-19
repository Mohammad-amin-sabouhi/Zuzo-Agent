"""Fancy colored menus, keyboards and texts for Zuzo bots (Persian UI)."""
from __future__ import annotations

import re
import time
from typing import Any, Optional

from .. import __version__
from ..http import html_escape
from ..tokens import fmt_tokens

# Reply keyboard labels
BTN_NEW = "💬 چت جدید"
BTN_THINK = "🧠 حالت تفکر"
BTN_SEARCH = "🔍 جستجو"
BTN_PLAN = "🗂 برنامه‌ریزی"
BTN_TASKS = "📋 کارها"
BTN_PROVIDERS = "⚙️ پرووایدرها"
BTN_MODELS = "🤖 مدل‌های لوکال"
BTN_SKILLS = "🧩 مهارت‌ها"
BTN_MEMORY = "💾 حافظه"
BTN_MOA = "✨ ترکیب مدل‌ها"
BTN_ACCOUNT = "👤 حساب‌ها و ورود"
BTN_STATUS = "📊 وضعیت و مصرف"
BTN_UPDATE = "🔄 بروزرسانی"
BTN_SETTINGS = "🛠 تنظیمات"
BTN_HELP = "📖 راهنما"

MENU_BUTTONS = {
    BTN_NEW: "HOME_NEW", BTN_THINK: "HOME_THINK", BTN_SEARCH: "HOME_SEARCH",
    BTN_PLAN: "HOME_PLAN", BTN_TASKS: "HOME_TASKS", BTN_PROVIDERS: "HOME_PROVIDERS",
    BTN_MODELS: "HOME_MODELS", BTN_SKILLS: "HOME_SKILLS", BTN_MEMORY: "HOME_MEMORY",
    BTN_MOA: "HOME_MOA", BTN_ACCOUNT: "HOME_ACCOUNT", BTN_STATUS: "HOME_STATUS",
    BTN_UPDATE: "HOME_UPDATE", BTN_SETTINGS: "HOME_SETTINGS", BTN_HELP: "HOME_HELP",
}

LINE = "━━━━━━━━━━━━━━━━━━━━"
WATERMARK = "🦊 ZUZO · WHITE FOX AI AGENT"
STARS = "✦ ✧ ✦ ✧ ✦ ✧ ✦ ✧ ✦"

THINK_LABEL = {"auto": "🤖 خودکار (هوشمند)", "on": "🧠 همیشه روشن", "off": "⚡ خاموش"}
MODE_LABEL = {"build": "🛠 ساخت و اجرا", "plan": "📝 فقط برنامه‌ریزی"}
APPROVAL_LABEL = {"smart": "🛡 هوشمند (فقط پرخطر)", "always": "🔐 همیشه بپرس", "yolo": "⚡ بدون تأیید"}
TIER_LABEL = {"fast": "⚡ سریع", "balanced": "⚖️ متعادل", "strong": "🔥 قوی"}


def reply_menu() -> dict:
    """Persistent bottom keyboard with colorful emoji buttons."""
    return {
        "keyboard": [
            [{"text": BTN_NEW}, {"text": BTN_THINK}],
            [{"text": BTN_SEARCH}, {"text": BTN_MOA}],
            [{"text": BTN_PLAN}, {"text": BTN_TASKS}],
            [{"text": BTN_PROVIDERS}, {"text": BTN_MODELS}],
            [{"text": BTN_SKILLS}, {"text": BTN_MEMORY}],
            [{"text": BTN_ACCOUNT}, {"text": BTN_STATUS}],
            [{"text": BTN_UPDATE}, {"text": BTN_SETTINGS}],
            [{"text": BTN_HELP}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
        "input_field_placeholder": "پیامت را بنویس یا از منو انتخاب کن…",
    }


def remove_keyboard() -> dict:
    return {"remove_keyboard": True}


def ikb(rows: list[list[tuple[str, str]]]) -> dict:
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": data} for text, data in row]
            for row in rows
        ]
    }


def back_row(callback: str = "m:home", label: str = "🔙 بازگشت به منو") -> list[tuple[str, str]]:
    return [(label, callback)]


# ------------------------------------------------------------------- texts
def welcome_text(name: str = "", is_owner: bool = True) -> str:
    who = f" {html_escape(name)}" if name else ""
    return (
        f"🦊 <b>Zuzo — روباه سفید هوش مصنوعی</b>\n"
        f"{LINE}\n"
        f"سلام{who}! 👋\n"
        f"من ایجنت سروری توام؛ سریع، دقیق و همیشه بیدار.\n\n"
        f"{STARS}\n"
        f"<b>✨ چه کارهایی می‌توانم بکنم؟</b>\n"
        f"💬 <b>چت هوشمند</b> با مسیریابی خودکار مدل بر اساس سختی پیام\n"
        f"🧠 <b>حالت تفکر</b> و نمایش مصرف دقیق توکن زیر هر پاسخ\n"
        f"🔍 <b>جستجوی چندموتوره</b> وب + خواندن صفحات\n"
        f"🗂 <b>برنامه‌ریزی و مدیریت کارها</b> با گام‌های قابل پیگیری\n"
        f"🧩 <b>مهارت‌ها، حافظه بلندمدت و یادگیری از تجربه</b>\n"
        f"🤖 <b>مدل لوکال روی سرور</b> و پرووایدرهای رایگان و کاستوم\n"
        f"🔀 <b>مرتب‌سازی و خلاصه‌سازی متن</b> با ۱۳ موتور\n"
        f"✨ <b>ترکیب چند مدل (MoA)</b> برای پاسخ‌های دقیق‌تر\n"
        f"👤 <b>اتصال مرحله‌به‌مرحله</b> بات و اکانت تلگرام و بله\n"
        f"🔄 <b>بروزرسانی یک‌کلیکی</b> سورس از گیت‌هاب\n\n"
        f"از دکمه‌های پایین شروع کن 👇 یا فقط پیامت را بنویس.\n"
        f"<i>🦊 قابلت را بپرس؛ روباه سفید آماده است.</i>"
    )


def home_keyboard() -> dict:
    return ikb([
        [("💬 چت جدید", "m:new"), ("🧠 حالت تفکر", "m:think")],
        [("🔍 جستجو", "sr:menu"), ("✨ ترکیب مدل‌ها", "m:moa")],
        [("🗂 برنامه‌ریزی", "tk:new"), ("📋 کارها", "m:tasks")],
        [("⚙️ پرووایدرها", "m:prov"), ("🤖 مدل انتخاب", "m:models")],
        [("🧩 مهارت‌ها", "m:skills"), ("💾 حافظه", "m:memory")],
        [("👤 حساب‌ها و ورود", "m:login"), ("📊 وضعیت", "m:status")],
        [("🛠 تنظیمات", "m:settings"), ("🔄 بروزرسانی", "up:check")],
        [("📖 راهنما", "m:help")],
    ])


def help_text() -> str:
    return (
        f"📖 <b>راهنمای Zuzo</b>\n{LINE}\n"
        f"<b>💬 چت</b>\n"
        f"/new — گفتگوی تازه\n"
        f"/think auto|on|off — حالت تفکر\n"
        f"/mode build|plan — حالت اجرا\n"
        f"/model [auto|provider/model] — انتخاب مدل\n"
        f"/moa &lt;متن&gt; — ترکیب چند مدل\n\n"
        f"<b>🔍 ابزارها</b>\n"
        f"/search &lt;پرسش&gt; — جستجوی وب\n"
        f"/sort &lt;موتور&gt; | &lt;متن&gt; — مرتب‌سازی متن\n"
        f"/plan &lt;هدف&gt; — برنامه‌ریزی کار\n"
        f"/tasks — فهرست کارها\n"
        f"/remember &lt;متن&gt; · /memory · /forget &lt;کلید&gt;\n"
        f"/skills — مهارت‌ها\n\n"
        f"<b>⚙️ سامانه</b>\n"
        f"/providers — مدیریت پرووایدرها (رایگان، کاستوم، لوکال)\n"
        f"/local — مدل‌های لوکال Ollama\n"
        f"/login — اتصال بات یا حساب تلگرام و بله\n"
        f"/status · /tokens · /id\n"
        f"/update — بروزرسانی سورس از گیت‌هاب\n\n"
        f"<i>هر پیامی بفرستی، Zuzo سختی آن را می‌سنجد، بهترین مدل را انتخاب می‌کند، "
        f"در صورت نیاز ابزار به کار می‌برد و مصرف توکن را زیر پاسخ می‌نویسد.</i>"
    )


def think_text(cfg) -> str:
    cur = cfg.get("thinking", "auto")
    return (
        f"🧠 <b>حالت تفکر</b>\n{LINE}\n"
        f"وضعیت فعلی: <b>{THINK_LABEL.get(cur, cur)}</b>\n\n"
        f"🤖 <b>خودکار:</b> برای پیام‌های سخت و تحلیلی خودش عمیق فکر می‌کند.\n"
        f"🧠 <b>همیشه روشن:</b> برای همه پیام‌ها تفکر عمیق فعال است.\n"
        f"⚡ <b>خاموش:</b> همیشه سریع و کوتاه پاسخ می‌دهد.\n\n"
        f"<i>مصرف توکن هر پاسخ زیر همان پیام نمایش داده می‌شود.</i>"
    )


def think_keyboard(cfg) -> dict:
    cur = cfg.get("thinking", "auto")
    def mark(v):
        return "✅ " if cur == v else ""
    return ikb([
        [(mark("auto") + "🤖 خودکار", "th:auto"), (mark("on") + "🧠 همیشه روشن", "th:on"), (mark("off") + "⚡ خاموش", "th:off")],
        back_row(),
    ])


def providers_text(pm, cfg) -> str:
    lines = [f"⚙️ <b>پرووایدرهای هوش مصنوعی</b>", LINE]
    provs = pm.all()
    if not provs:
        lines.append("هنوز پرووایدری تعریف نشده.")
    pinned = cfg.get("routing.mode") == "pinned"
    for p in provs:
        icon = "🟢" if p.enabled else "⚪️"
        flags = []
        if p.free:
            flags.append("🎁 رایگان")
        if p.local:
            flags.append("🖥 لوکال")
        if not p.api_key and not p.local and p.type != "pollinations":
            flags.append("🔓 بدون کلید")
        pin = " 📌" if pinned and cfg.get("routing.pinned_provider") == p.id else ""
        lines.append(
            f"{icon} <b>{html_escape(p.id)}</b>{pin} — {html_escape(p.name)}\n"
            f"   ⚡ {p.type} · {TIER_LABEL.get(p.tier, p.tier)} · {' · '.join(flags) or '🔑 کلیددار'}\n"
            f"   🧠 مدل: <code>{html_escape(p.default_model or '—')}</code>"
        )
    lines.append("")
    lines.append("📌 مسیریابی: " + ("دستی روی " + html_escape(str(cfg.get('routing.pinned_provider'))) if pinned else "هوشمند بر اساس سختی پیام"))
    lines.append("")
    lines.append("<i>روی «استفاده» بزن تا مدل ثابت شود، «تست» اتصال را می‌سنجد و «➕» پرووایدر کاستوم می‌سازد.</i>")
    return "\n".join(lines)


def providers_keyboard(pm, cfg) -> dict:
    rows = []
    for p in pm.all():
        mark = "📌" if cfg.get("routing.mode") == "pinned" and cfg.get("routing.pinned_provider") == p.id else ""
        icon = "🟢" if p.enabled else "⚪️"
        rows.append([(f"{icon} {mark}{p.id} · {p.default_model or '—'}", f"pv:view:{p.id}")])
    rows.append([("➕ افزودن پرووایدر کاستوم", "pv:add"), ("🔍 تشخیص لوکال", "pv:detect")])
    rows.append([("📌 استفاده از مدل انتخابی", "pv:pick"), ("🤖 مسیریابی هوشمند", "md:auto")])
    rows.append(back_row())
    return ikb(rows)


def provider_detail_text(p) -> str:
    return (
        f"⚙️ <b>{html_escape(p.name)}</b>\n{LINE}\n"
        f"🆔 شناسه: <code>{html_escape(p.id)}</code>\n"
        f"🧩 نوع: {p.type} · سطح: {TIER_LABEL.get(p.tier, p.tier)}\n"
        f"🌐 آدرس: <code>{html_escape(p.base_url)}</code>\n"
        f"🧠 مدل‌ها: {html_escape(', '.join(p.model_list()[:8]) or '—')}\n"
        f"🔑 کلید: {'—' if not p.api_key else 'ذخیره شده ✅'}\n"
        f"🎁 رایگان: {'بله' if p.free else 'خیر'} · 🖥 لوکال: {'بله' if p.local else 'خیر'}\n"
        f"وضعیت: {'🟢 فعال' if p.enabled else '⚪️ غیرفعال'}"
    )


def provider_detail_keyboard(p) -> dict:
    toggle = ("⚪️ غیرفعال کن", f"pv:off:{p.id}") if p.enabled else ("🟢 فعال کن", f"pv:on:{p.id}")
    return ikb([
        [("📌 استفاده از این پرووایدر", f"pv:use:{p.id}"), ("🧪 تست اتصال", f"pv:test:{p.id}")],
        [toggle, ("🚫 حذف", f"pv:del:{p.id}")],
        [("🔙 پرووایدرها", "m:prov")],
    ])


def models_text(pm, cfg) -> str:
    lines = [f"🤖 <b>انتخاب مدل</b>", LINE]
    mode = cfg.get("routing.mode", "auto")
    if mode == "pinned":
        lines.append(f"📌 مدل ثابت: <code>{html_escape(str(cfg.get('routing.pinned_provider')))}/{html_escape(str(cfg.get('routing.pinned_model')))}</code>\n")
    else:
        lines.append("🤖 مسیریابی هوشمند فعال است؛ مدل مناسب هر پیام خودکار انتخاب می‌شود.\n")
    for p in pm.all():
        icon = "🟢" if p.enabled else "⚪️"
        lines.append(f"{icon} <b>{html_escape(p.id)}</b> — {html_escape(p.name)}")
        models = p.model_list()
        lines.append("   " + (html_escape(", ".join(models[:6])) or "بدون مدل"))
    lines.append("\n<i>با لمس هر مدل، همان مدل ثابت می‌شود. «هوشمند» مسیریابی خودکار را برمی‌گرداند.</i>")
    return "\n".join(lines)


def models_keyboard(pm, cfg) -> dict:
    rows = [[("🤖 مسیریابی هوشمند (خودکار)", "md:auto")]]
    for p in pm.all():
        if not p.enabled:
            continue
        for model in p.model_list()[:6]:
            label = f"⚡ {p.id}/{model}"
            data = f"md:set:{p.id}|{model}"
            if len(data.encode("utf-8")) > 64:
                data = f"md:set:{p.id}|{model}"[:60]
            rows.append([(label[:48], data)])
    rows.append(back_row())
    return ikb(rows)


def settings_text(cfg) -> str:
    return (
        f"🛠 <b>تنظیمات Zuzo</b>\n{LINE}\n"
        f"🧠 تفکر: <b>{THINK_LABEL.get(cfg.get('thinking'), cfg.get('thinking'))}</b>\n"
        f"🛠 حالت اجرا: <b>{MODE_LABEL.get(cfg.get('agent.mode'), cfg.get('agent.mode'))}</b>\n"
        f"🔐 تأیید ابزار: <b>{APPROVAL_LABEL.get(cfg.get('agent.approval'), cfg.get('agent.approval'))}</b>\n"
        f"🌐 زبان: <b>{'فارسی 🇮🇷' if cfg.get('language') == 'fa' else 'English 🇬🇧'}</b>\n"
        f"🖥 ترجیح مدل لوکال: <b>{'روشن' if cfg.get('routing.prefer_local') else 'خاموش'}</b>\n"
        f"🔁 جایگزینی خودکار پرووایدر: <b>{'روشن' if cfg.get('routing.fallback', True) else 'خاموش'}</b>\n"
        f"💾 حافظه خودکار: <b>{'روشن' if cfg.get('agent.auto_memory', True) else 'خاموش'}</b>\n"
        f"🧩 یادگیری مهارت: <b>{'روشن' if cfg.get('agent.auto_skills', True) else 'خاموش'}</b>\n"
        f"📊 سقف توکن ۲۴ساعته: <b>{cfg.get('tokens.daily_cap') or 'بدون محدودیت'}</b>"
    )


def settings_keyboard(cfg) -> dict:
    think = cfg.get("thinking", "auto")
    nxt_think = {"auto": "on", "on": "off", "off": "auto"}.get(think, "auto")
    mode = cfg.get("agent.mode", "build")
    appr = cfg.get("agent.approval", "smart")
    nxt_appr = {"smart": "always", "always": "yolo", "yolo": "smart"}.get(appr, "smart")
    rows = [
        [("🧠 تغییر تفکر", f"th:{nxt_think}"), ("🛠 حالت اجرا", f"st:mode:{'plan' if mode == 'build' else 'build'}")],
        [("🔐 تغییر سطح تأیید", f"st:appr:{nxt_appr}"), ("🌐 زبان", f"st:lang:{'en' if cfg.get('language') == 'fa' else 'fa'}")],
        [("🖥 ترجیح لوکال", f"st:local:{0 if cfg.get('routing.prefer_local') else 1}"), ("💾 حافظه خودکار", f"st:mem:{0 if cfg.get('agent.auto_memory', True) else 1}")],
        [("🧩 یادگیری مهارت", f"st:skill:{0 if cfg.get('agent.auto_skills', True) else 1}"), ("🔁 جایگزینی پرووایدر", f"st:fallback:{0 if cfg.get('routing.fallback', True) else 1}")],
        back_row(),
    ]
    return ikb(rows)


def tasks_text(tasks: list[dict]) -> str:
    if not tasks:
        return (
            f"📋 <b>کارها و برنامه‌ها</b>\n{LINE}\n"
            "📭 هنوز کاری ثبت نشده.\n\n"
            "با «➕ برنامه جدید» هدفی بفرست تا Zuzo آن را به گام‌های قابل اجرا تقسیم کند، "
            "یا در چت بنویس: «برای پروژه X برنامه بده»."
        )
    icons = {"open": "🔵", "in_progress": "🟠", "done": "✅", "cancelled": "⚫️"}
    names = {"open": "باز", "in_progress": "در جریان", "done": "انجام‌شده", "cancelled": "لغوشده"}
    lines = [f"📋 <b>کارها و برنامه‌ها</b> ({len(tasks)})", LINE]
    for t in tasks:
        plan = t.get("plan") or []
        done = sum(1 for s in plan if s.get("done"))
        progress = f" · {done}/{len(plan)} گام" if plan else ""
        lines.append(f"{icons.get(t['status'], '🔵')} <b>#{t['id']}</b> {html_escape(t['title'])}")
        lines.append(f"   └ {names.get(t['status'], t['status'])}{progress}" + (f" · 📝 {html_escape(t['description'][:80])}" if t.get("description") else ""))
    lines.append("\n<i>برای دیدن گام‌ها و تیک زدن روی کار بزن.</i>")
    return "\n".join(lines)


def tasks_keyboard(tasks: list[dict]) -> dict:
    rows = [[(f"#{t['id']} {'✅' if t['status'] == 'done' else '📌'} {t['title'][:28]}", f"tk:view:{t['id']}")] for t in tasks[:12]]
    rows.append([("➕ برنامه جدید", "tk:new"), ("📋 بروزرسانی", "m:tasks")])
    rows.append(back_row())
    return ikb(rows)


def task_detail(task: dict) -> tuple[str, dict]:
    plan = task.get("plan") or []
    names = {"open": "🔵 باز", "in_progress": "🟠 در جریان", "done": "✅ انجام‌شده", "cancelled": "⚫️ لغوشده"}
    lines = [
        f"🗂 <b>کار #{task['id']}</b> — {html_escape(task['title'])}",
        LINE,
        f"وضعیت: {names.get(task['status'], task['status'])} · اولویت: {task.get('priority', 3)}",
    ]
    if task.get("description"):
        lines.append(f"📝 {html_escape(task['description'])}")
    lines.append("")
    if plan:
        lines.append("<b>گام‌ها:</b> (روی هر گام بزن تا تیک بخورد)")
        for i, step in enumerate(plan[:20]):
            mark = "✅" if step.get("done") else "☐"
            lines.append(f"{mark} {i + 1}. {html_escape(step.get('title', ''))}")
    else:
        lines.append("بدون گام ثبت‌شده.")
    rows = []
    step_buttons = []
    for i, step in enumerate(plan[:20]):
        label = ("✅ " if step.get("done") else "☐ ") + f"{i + 1}. {step.get('title', '')[:24]}"
        step_buttons.append((label, f"tk:step:{task['id']}:{i}"))
    for i in range(0, len(step_buttons), 2):
        rows.append(step_buttons[i:i + 2])
    rows.append([("✅ تکمیل کار", f"tk:done:{task['id']}"), ("🗑 حذف", f"tk:del:{task['id']}")])
    rows.append([("🔙 کارها", "m:tasks"), ("🏠 منو", "m:home")])
    return "\n".join(lines), ikb(rows)


def skills_text(skills: list) -> str:
    lines = [f"🧩 <b>مهارت‌های Zuzo</b> ({len(skills)})", LINE]
    for s in skills[:30]:
        tag = {"learned": " 🧠", "file": " 📄"}.get(s.source, "")
        lines.append(f"• <b>{html_escape(s.title)}</b>{tag} — <code>{html_escape(s.id)}</code>")
    lines.append("\n<i>مهارت‌های مناسب هر پیام خودکار به مدل داده می‌شوند. Zuzo از کارهای پیچیده مهارت جدید هم می‌سازد.</i>")
    return "\n".join(lines)


def skills_keyboard(skills: list) -> dict:
    rows = []
    for s in skills[:20]:
        data = f"sk:view:{s.id}"
        if len(data.encode("utf-8")) <= 64:
            rows.append([(f"🧩 {s.title[:34]}", data)])
    rows.append(back_row())
    return ikb(rows)


def memory_text(items: list[dict]) -> str:
    lines = [f"💾 <b>حافظه بلندمدت</b> ({len(items)})", LINE]
    if not items:
        lines.append("🧠 حافظه خالی است.\nبا دکمه «افزودن» یا دستور /remember چیزی ذخیره کن؛ Zuzo در گفتگوهای بعدی آن را به یاد می‌آورد.")
    else:
        for m in items[:30]:
            key = html_escape(m["key"][:40])
            val = html_escape(m["value"][:200])
            lines.append(f"🔹 <b>{key}</b>\n   {val}")
        lines.append("\n<i>برای حذف: /forget کلید</i>")
    return "\n".join(lines)


def memory_keyboard() -> dict:
    return ikb([
        [("➕ افزودن به حافظه", "mem:add"), ("🔄 بروزرسانی", "m:memory")],
        [("🔙 منو", "m:home")],
    ])


def login_text(accounts) -> str:
    lines = [f"👤 <b>حساب‌ها و ورود مرحله‌به‌مرحله</b>", LINE]
    for s in accounts.all_status():
        icon = "🟢" if s["logged_in"] else "⚪️"
        kind = {"bot": "بات", "user": "اکانت شخصی تلگرام", "safir": "سرویس پیام بله"}.get(s.get("kind"), "")
        name = {"telegram": "تلگرام", "bale": "بله"}.get(s["platform"], s["platform"])
        lines.append(f"{icon} <b>{name}</b> · {kind} — {html_escape(s['detail'])}")
    lines.append("")
    lines.append("<i>بات‌ها با توکن BotFather وصل می‌شوند؛ اکانت شخصی تلگرام با کد ورود؛ "
                 "ارسال پیام بله با سرویس سفیر. همه مراحل قدم‌به‌قدم راهنمایی می‌شوند.</i>")
    return "\n".join(lines)


def login_keyboard() -> dict:
    return ikb([
        [("✈️ اتصال بات تلگرام", "lg:tg"), ("💬 اتصال بات بله", "lg:bale")],
        [("👤 اکانت شخصی تلگرام", "lg:tguser"), ("📨 ارسال پیام بله (سفیر)", "lg:safir")],
        [("🔄 وضعیت حساب‌ها", "lg:status")],
        back_row(),
    ])


def login_done_keyboard() -> dict:
    return ikb([[("🔙 حساب‌ها", "m:login"), ("🏠 منو", "m:home")]])


def status_text(rt, platform: str, cfg) -> str:
    pm = rt.pm
    enabled = [p.id for p in pm.enabled()]
    usage = rt.store.usage_summary(hours=24)
    tasks = rt.store.list_tasks(status="open", limit=50)
    mem = rt.store.list_memory("", limit=1) if False else []
    mode = cfg.get("routing.mode", "auto")
    cap = int(cfg.get("tokens.daily_cap", 0) or 0)
    lines = [
        f"📊 <b>وضعیت Zuzo</b>",
        LINE,
        f"🦊 نسخه: <b>{__version__}</b> · پلتفرم: {'تلگرام ✈️' if platform == 'telegram' else 'بله 💬'}",
        f"⚙️ پرووایدرهای فعال: {html_escape(', '.join(enabled) or '—')}",
        f"📌 مسیریابی: {'دستی ' + html_escape(str(cfg.get('routing.pinned_provider')) + '/' + str(cfg.get('routing.pinned_model'))) if mode == 'pinned' else 'هوشمند'}",
        f"🧠 تفکر: {THINK_LABEL.get(cfg.get('thinking'), cfg.get('thinking'))} · 🛠 حالت: {MODE_LABEL.get(cfg.get('agent.mode'), cfg.get('agent.mode'))}",
        f"🪙 مصرف ۲۴ ساعت: <b>{usage['total_tokens']:,}</b> توکن در {usage['calls']} فراخوانی" + (f" · سقف: {cap:,}" if cap else ""),
        f"🗂 کارهای باز: {len(tasks)}",
        f"🧩 مهارت‌ها: {len(rt.skills.all_skills())}",
        f"🤖 Ollama: {'در دسترس' if rt.local_models.status(timeout=0.8).get('ollama_running') else 'غیرفعال'}",
        f"🔄 کامیت: <code>{html_escape(rt.updater.current_commit() or '—')}</code>",
    ]
    return "\n".join(lines)


def tokens_text(usage: dict, cap: int) -> str:
    lines = [
        f"🪙 <b>مصرف توکن</b>",
        LINE,
        f"📅 ۲۴ ساعت: <b>{usage['total_tokens']:,}</b> توکن · {usage['calls']} فراخوانی",
        f"   ↳ ورودی {fmt_tokens(usage['prompt_tokens'])} · خروجی {fmt_tokens(usage['completion_tokens'])} · تفکر {fmt_tokens(usage['reasoning_tokens'])}",
        f"📈 همه زمان‌ها: {usage['all_time_tokens']:,} توکن · {usage['all_time_calls']} فراخوانی",
        f"🛡 سقف ۲۴ساعته: {f'{cap:,}' if cap else 'بدون محدودیت'}",
    ]
    if usage.get("by_provider"):
        lines.append("\n<b>به تفکیک پرووایدر:</b>")
        for row in usage["by_provider"]:
            lines.append(f"• <code>{html_escape(row['provider'])}/{html_escape(row['model'])}</code> — {fmt_tokens(row['total'] or 0)} توکن ({row['calls']})")
    return "\n".join(lines)


def local_text(status: dict, lm) -> str:
    lines = [f"🤖 <b>مدل‌های لوکال</b>", LINE]
    if status.get("ollama_running"):
        lines.append(f"🟢 سرویس Ollama در حال اجراست (<code>{html_escape(status['ollama_url'])}</code>)")
    elif status.get("ollama_binary"):
        lines.append("🟠 Ollama نصب است ولی اجرا نشده — با <code>ollama serve</code> اجرا کن.")
    else:
        lines.append("🔴 Ollama نصب نیست — نصب روی سرور:\n<code>curl -fsSL https://ollama.com/install.sh | sh</code>")
    models = status.get("models") or []
    if models:
        lines.append(f"\n📦 مدل‌های نصب‌شده ({len(models)}):")
        for m in models[:15]:
            extra = " · ".join(x for x in (m.get("parameters"), m.get("family")) if x)
            lines.append(f"• <code>{html_escape(m['name'])}</code> — {lm.format_size(m['size'])}" + (f" ({html_escape(extra)})" if extra else ""))
    else:
        lines.append("\n📭 هنوز مدل لوکالی نصب نشده. با «⬇️ نصب مدل» یکی را دانلود کن (مثلاً <code>qwen2.5:3b</code> یا <code>llama3.2:1b</code>).")
    if status.get("running"):
        lines.append("\n⚡ در حال اجرا: " + html_escape("، ".join(x for x in status["running"] if x)))
    if status.get("local_servers"):
        lines.append("\n🖥 سرورهای لوکال دیگر:")
        for srv in status["local_servers"]:
            lines.append(f"• {html_escape(srv['provider'])}: {html_escape(', '.join(srv['models'][:4]))}")
    return "\n".join(lines)


def local_keyboard() -> dict:
    return ikb([
        [("⬇️ نصب مدل", "lc:pull"), ("🔍 شناسایی سرورها", "lc:detect")],
        [("🔄 بروزرسانی وضعیت", "m:local"), ("🎯 انتخاب مدل", "m:models")],
        back_row(),
    ])


def update_text(state: dict) -> str:
    lines = [f"🔄 <b>بروزرسانی سورس</b>", LINE]
    if state.get("current"):
        lines.append(f"📌 نسخه فعلی: <code>{html_escape(state['current'])}</code>")
    if state.get("latest"):
        lines.append(f"🌐 نسخه مخزن: <code>{html_escape(state['latest'])}</code>")
    lines.append("")
    lines.append(html_escape(state.get("message", "")))
    if state.get("commits"):
        lines.append("\n<b>تغییرات:</b>")
        for c in state["commits"][:8]:
            lines.append(f"• <code>{html_escape(c[:100])}</code>")
    if state.get("available"):
        lines.append("\nبرای دریافت نسخه جدید روی دکمه زیر بزن:")
    return "\n".join(lines)


def update_keyboard(state: dict) -> dict:
    rows = []
    if state.get("available"):
        rows.append([("⬇️ بروزرسانی از گیت‌هاب", "up:apply")])
    rows.append([("🔄 بررسی دوباره", "up:check"), ("🔙 منو", "m:home")])
    return ikb(rows)


def footer_text(result) -> str:
    d = result.difficulty
    u = result.usage
    detail = f"ورودی {fmt_tokens(u.prompt_tokens)} · خروجی {fmt_tokens(u.completion_tokens)}"
    if u.reasoning_tokens:
        detail += f" · تفکر {fmt_tokens(u.reasoning_tokens)}"
    if u.estimated:
        detail += " · تقریبی"
    level = f"{d.icon} {d.label_fa}" if d else "—"
    extra = f" · 🛠 {result.tool_count} ابزار" if result.tool_count else ""
    return (
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🪙 مصرف: <b>{u.total_tokens:,}</b> توکن ({detail})\n"
        f"⚡ {html_escape(result.provider)}/{html_escape(result.model)} · ⏱ {result.elapsed:.1f}s · 🎯 {level}{extra}\n"
        f"<i>─── {WATERMARK} ───</i>"
    )


def post_answer_keyboard() -> dict:
    return ikb([
        [("🔁 بازتولید", "ac:regen"), ("🧠 عمیق‌تر", "ac:deep")],
        [("🗂 برنامه‌ریزی", "ac:plan"), ("🌐 جستجو", "ac:search")],
        [("💾 ذخیره گفتگو", "ac:save")],
    ])


def search_engines_text() -> str:
    return (
        f"🔍 <b>جستجوی چندموتوره</b>\n{LINE}\n"
        "موتورهای فعال Zuzo: DuckDuckGo، Wikipedia، Mojeek (+ SearXNG، arXiv، GitHub)\n"
        "پرسشت را بفرست تا هم‌زمان در چند موتور بگردم و بهترین نتیجه‌ها را جمع کنم."
    )


def search_engines_keyboard() -> dict:
    return ikb([
        [("🌐 همه موتورهای پیش‌فرض", "sr:eng:default"), ("🦆 DuckDuckGo", "sr:eng:duckduckgo")],
        [("📚 Wikipedia", "sr:eng:wikipedia"), ("🔎 Mojeek", "sr:eng:mojeek")],
        [("🧪 SearXNG", "sr:eng:searx"), ("📄 arXiv", "sr:eng:arxiv")],
        [("💻 GitHub", "sr:eng:github")],
        back_row(),
    ])


def sort_engines_text() -> str:
    return (
        f"🔀 <b>موتورهای مرتب‌سازی متن</b>\n{LINE}\n"
        "1️⃣ الفبایی فارسی · 2️⃣ طول · 3️⃣ طبیعی (عدد) · 4️⃣ فراوانی\n"
        "5️⃣ ارتباط با پرسش (BM25) · 6️⃣ شباهت معنایی · 7️⃣ تاریخ\n"
        "8️⃣ حذف تکراری‌ها · 9️⃣ خلاصه‌ساز · 🔟 کلیدواژه‌ها\n\n"
        "متن چندخطی‌ات را بفرست تا با موتور انتخابی مرتبش کنم."
    )


def sort_engine_keyboard() -> dict:
    return ikb([
        [("🔤 الفبایی", "so:eng:alphabetical"), ("📏 طول", "so:eng:length")],
        [("🔢 طبیعی", "so:eng:natural"), ("📊 فراوانی", "so:eng:frequency")],
        [("🎯 ارتباط با پرسش", "so:eng:relevance"), ("🧠 شباهت معنایی", "so:eng:semantic")],
        [("📅 تاریخ", "so:eng:date"), ("🧹 حذف تکراری", "so:eng:dedupe")],
        [("📝 خلاصه‌ساز", "so:eng:summarize"), ("🔑 کلیدواژه‌ها", "so:eng:keywords")],
        back_row(),
    ])


def sort_result_keyboard() -> dict:
    return ikb([
        [("🔁 موتور دیگر", "so:again"), ("🔙 منو", "m:home")],
    ])


def markdown_to_html(text: str) -> str:
    """Convert a small, safe markdown subset to Telegram/Bale HTML."""
    raw = str(text or "")
    placeholders: list[str] = []

    def stash(html_piece: str) -> str:
        placeholders.append(html_piece)
        return f"\x00{len(placeholders) - 1}\x00"

    # Fenced code blocks first
    def code_block(m):
        lang = m.group(1) or ""
        body = html_escape(m.group(2).rstrip("\n"))
        return stash(f"<pre>{('<code class=\"language-' + html_escape(lang) + '\">') if lang else '<code>'}{body}</code></pre>")

    raw = re.sub(r"```([a-zA-Z0-9_+-]*)\n(.*?)```", code_block, raw, flags=re.S)
    raw = html_escape(raw)
    raw = re.sub(r"`([^`\n]+)`", lambda m: stash(f"<code>{m.group(1)}</code>"), raw)
    raw = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", raw)
    raw = re.sub(r"(?m)^#{1,6}\s+(.+)$", r"<b>\1</b>", raw)
    for i, piece in enumerate(placeholders):
        raw = raw.replace(html_escape(f"\x00{i}\x00"), piece).replace(f"\x00{i}\x00", piece)
    return raw


def interim_preview(thinking: str, text: str, fallback: str = "…") -> str:
    think = (thinking or "").strip()
    body = (text or "").strip()
    parts = []
    if think:
        parts.append("💭 " + think[-700:])
    if body:
        parts.append(body[-2600:])
    out = "\n\n".join(parts) if parts else fallback
    return out[:3900]


def wizard_prompt(kind: str) -> str:
    prompts = {
        "provider_add_name": (
            "➕ <b>افزودن پرووایدر کاستوم — گام ۱ از ۵</b>\n"
            "یک نام نمایشی بفرست. مثال: <code>Groq من</code> یا <code>سرور شرکتی</code>"
        ),
        "provider_add_url": (
            "➕ <b>گام ۲ از ۵ — آدرس Base URL</b>\n"
            "آدرس سرویس سازگار با OpenAI را بفرست.\n"
            "مثال‌ها:\n"
            "<code>https://api.groq.com/openai/v1</code>\n"
            "<code>https://openrouter.ai/api/v1</code>\n"
            "<code>http://127.0.0.1:11434</code> (Ollama)"
        ),
        "provider_add_key": (
            "➕ <b>گام ۳ از ۵ — کلید API</b>\n"
            "کلید را بفرست یا اگر سرویس بدون کلید است فقط <code>-</code> بفرست.\n"
            "<i>🔒 کلید فقط در سرور خودت ذخیره می‌شود.</i>"
        ),
        "provider_add_model": (
            "➕ <b>گام ۴ از ۵ — نام مدل</b>\n"
            "مثال: <code>llama-3.3-70b-versatile</code> یا <code>deepseek-chat</code> یا <code>qwen2.5:7b</code>"
        ),
        "provider_add_type": "➕ <b>گام ۵ از ۵ — نوع پرووایدر</b>\nنوع را انتخاب کن:",
        "local_pull": (
            "⬇️ <b>نصب مدل لوکال</b>\n"
            "نام مدل Ollama را بفرست. پیشنهادها:\n"
            "<code>qwen2.5:3b</code> · <code>llama3.2:1b</code> · <code>qwen2.5-coder:7b</code> · <code>deepseek-r1:7b</code>\n"
            "<i>حجم مدل دانلود می‌شود؛ صبر کن تا تمام شود.</i>"
        ),
        "search_query": "🔍 پرسشت را بفرست تا در وب جستجو کنم.",
        "sort_text": "🔀 متن چندخطی‌ات را بفرست؛ بعد موتور مرتب‌سازی را انتخاب می‌کنی.",
        "task_new": (
            "🗂 <b>برنامه‌ریزی کار جدید</b>\n"
            "هدفت را بنویس؛ مثلاً: «راه‌اندازی یک فروشگاه آنلاین تا دو هفته» یا «مهاجرت سرور به لینوکس».\n"
            "Zuzo آن را به گام‌های قابل اجرا تقسیم و ثبت می‌کند."
        ),
        "memory_add": "💾 متن یا واقعیتی که باید یادم بماند را بفرست.",
        "moa": "✨ <b>ترکیب چند مدل (MoA)</b>\nپرسشت را بفرست تا هم‌زمان از چند مدل بپرسم و پاسخ نهایی را ترکیب کنم.",
    }
    return prompts.get(kind, "ورودی‌ات را بفرست.")


def provider_type_keyboard() -> dict:
    return ikb([
        [("🔓 OpenAI-compatible", "wz:ptype:openai"), ("🖥 Ollama", "wz:ptype:ollama")],
        [("🧠 Anthropic", "wz:ptype:anthropic"), ("🎁 Pollinations", "wz:ptype:pollinations")],
        [("🤖 تشخیص خودکار", "wz:ptype:auto")],
        [("✖️ لغو", "wz:cancel")],
    ])


BOT_COMMANDS = [
    ("start", "شروع و منوی اصلی"),
    ("menu", "منوی اصلی"),
    ("new", "گفتگوی تازه"),
    ("model", "انتخاب مدل و مسیریابی"),
    ("providers", "مدیریت پرووایدرها"),
    ("think", "حالت تفکر"),
    ("plan", "برنامه‌ریزی کار"),
    ("tasks", "فهرست کارها"),
    ("search", "جستجوی وب"),
    ("sort", "مرتب‌سازی متن"),
    ("memory", "حافظه بلندمدت"),
    ("skills", "مهارت‌ها"),
    ("local", "مدل‌های لوکال"),
    ("moa", "ترکیب چند مدل"),
    ("mode", "حالت اجرا"),
    ("status", "وضعیت"),
    ("tokens", "مصرف توکن"),
    ("login", "اتصال بات و حساب"),
    ("update", "بروزرسانی سورس"),
    ("help", "راهنما"),
]
