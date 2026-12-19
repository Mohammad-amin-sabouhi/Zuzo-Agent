"""Skills engine — engineered playbooks matched to every request.

Built-in skills are concise, actionable playbooks. Zuzo automatically loads
the best-matching skill into the system prompt and can create new skills from
experience (self-improving loop) or from user commands.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .sorting import tokens as _tokens


@dataclass
class Skill:
    id: str
    title: str
    description: str
    when: str
    keywords: list[str] = field(default_factory=list)
    body: str = ""
    source: str = "builtin"

    def to_dict(self) -> dict:
        return {
            "id": self.id, "title": self.title, "description": self.description,
            "when": self.when, "keywords": self.keywords, "body": self.body, "source": self.source,
        }


BUILTIN_SKILLS: list[Skill] = [
    Skill(
        "persian-writing",
        "نگارش و ویراستاری فارسی",
        "متن فارسی تمیز، روان و بدون غلط املایی با نیم‌فاصله درست.",
        "نگارش، ویرایش، بازنویسی یا تولید هر متن فارسی",
        ["فارسی", "ویرایش", "نگارش", "بازنویسی", "متن", "مقاله", "رسمی", "persian", "زبان"],
        "از «ی» و «ک» فارسی استفاده کن. نیم‌فاصله را در «می‌شود»، «نمی‌توان»، «فایل‌ها»، «بهتر‌ترین» رعایت کن. "
        "از ترجمه‌زدگی پرهیز کن («مورد استفاده قرار می‌گیرد» → «استفاده می‌شود»). جملات کوتاه و فعال بنویس. "
        "لحن را با مخاطب هماهنگ کن: رسمی، حرفه‌ای یا محاوره‌ای. از حشو و مقدمه‌چینی بی‌فایده بپرهیز و مستقیم شروع کن.",
    ),
    Skill(
        "code-review",
        "بازبینی کد",
        "بررسی دقیق کد از نظر باگ، امنیت، کارایی و خوانایی.",
        "بازبینی کد، ریویو، بررسی کیفیت کد، پیدا کردن باگ",
        ["بازبینی", "ریویو", "review", "بررسی کد", "کیفیت کد", "باگ", "bug", "بهینه"],
        "ابتدا خلاصه‌ای از رفتار کد بده. سپس یافته‌ها را به ترتیب شدت بنویس: 🔴 بحرانی، 🟠 مهم، 🟡 بهبود. "
        "برای هر مورد فایل/خط، علت و راه‌حل مشخص بده. به ورودی نامعتبر، مرزها، مدیریت خطا، امنیت "
        "(تزریق، XSS، دسترسی فایل، SSRF) و عملکرد توجه کن. در پایان چک‌لیست تست‌های پیشنهادی بیاور.",
    ),
    Skill(
        "debugging",
        "عیب‌یابی سیستماتیک",
        "پیدا کردن ریشه خطا با روش گام‌به‌گام.",
        "خطا، ارور، باگ، کار نکردن، دیباگ",
        ["خطا", "ارور", "باگ", "دیباگ", "debug", "error", "exception", "traceback", "کار نمی‌کند", "fix"],
        "۱) پیام خطا و شرایط بازتولید را دقیق بخوان. ۲) فرضیه‌های محتمل را فهرست کن. "
        "۳) با کمترین ابزار (لاگ، تست کوچک، بررسی ورودی) فرضیه‌ها را رد یا تأیید کن. ۴) ریشه را اصلاح کن، نه نشانه را. "
        "۵) تست یا بررسی کن که خطا برنگردد و رفتار قبلی خراب نشود. هرگز خطا را با حذف کد یا خفه کردن exception پنهان نکن.",
    ),
    Skill(
        "architecture",
        "طراحی معماری نرم‌افزار",
        "طراحی سیستم مقیاس‌پذیر با تحلیل وابستگی‌ها، ریسک‌ها و ارائه راهکار.",
        "طراحی سیستم، معماری، انتخاب فناوری، مقیاس‌پذیری",
        ["معماری", "طراحی سیستم", "مقیاس", "architecture", "scalable", "microservice", "سرویس", "دیتابیس"],
        "الزامات کارکردی و غیرکارکردی را جدا کن. اجزا و مسئولیت‌ها را مشخص کن (API، منطق، داده، صف، کش، احراز هویت). "
        "جریان داده را توضیح بده. نقاط شکست، مقیاس‌پذیری، امنیت و هزینه را ارزیابی کن. "
        "حداقل دو گزینه را با مزایا و معایب مقایسه کن و یک توصیه عملی با گام‌های پیاده‌سازی بده.",
    ),
    Skill(
        "web-research",
        "پژوهش عمیق وب",
        "جستجوی چندمنبعی، اعتبارسنجی و جمع‌بندی پاسخ با ارجاع.",
        "جستجو، تحقیق، اخبار، مقایسه اطلاعات به‌روز",
        ["جستجو", "سرچ", "تحقیق", "پژوهش", "اخبار", "گزارش", "search", "research", "منبع", "لینک"],
        "پرسش را به کلیدواژه‌های دقیق تبدیل کن. با ابزار جستجو در چند منبع بگرد و اگر لازم بود صفحه‌ها را بخوان. "
        "اطلاعات را با هم مقایسه و تناقض‌ها را بررسی کن. پاسخ را ساختارمند (خلاصه، جزئیات، جمع‌بندی) بنویس و "
        "برای هر ادعای مهم منبع یا لینک بیاور. اگر اطلاعات کافی نبود صادقانه بگو.",
    ),
    Skill(
        "project-planning",
        "برنامه‌ریزی پروژه",
        "تبدیل هدف به نقشه راه، وظایف قابل اجرا و زمان‌بندی.",
        "برنامه‌ریزی، نقشه راه، تقسیم کار، مدیریت پروژه",
        ["برنامه", "نقشه راه", "زمان‌بندی", "پروژه", "تسک", "plan", "roadmap", "project", "اولویت"],
        "هدف نهایی و معیار موفقیت را روشن کن. کارها را به گام‌های کوچک قابل انجام بشکن (هر گام حداکثر یک روز). "
        "وابستگی‌ها و اولویت‌ها را مشخص کن. برای هر گام خروجی مورد انتظار و ریسک را بنویس. "
        "از ابزار ساخت کار برای ثبت نقشه استفاده کن و در پایان مسیر بحرانی را خلاصه کن.",
    ),
    Skill(
        "task-orchestration",
        "هماهنگی کارهای چندمرحله‌ای",
        "اجرای کارهای پیچیده با تقسیم به زیرکار، ابزار و پیگیری.",
        "کارهای چندمرحله‌ای، ساخت فایل، اجرا، ترکیب ابزارها",
        ["انجام بده", "بساز", "پیاده‌سازی", "مرحله", "اجرا", "چند مرحله", "workflow", "orchestrate"],
        "ابتدا یک برنامه کوتاه بنویس. اگر کار بیش از سه گام دارد، با ابزار task_create آن را ثبت کن. "
        "در هر گام فقط یک ابزار/اقدام اصلی انجام بده و نتیجه را بررسی کن. در صورت خطا علت را بخوان و مسیر را عوض کن. "
        "وضعیت گام‌ها را با task_update به‌روز کن و در پایان خلاصه‌ای از کارهای انجام‌شده و باقی‌مانده بده.",
    ),
    Skill(
        "translation-fa",
        "ترجمه فارسی",
        "ترجمه دقیق و طبیعی بین فارسی و انگلیسی.",
        "ترجمه متن، ترجمه انگلیسی به فارسی یا برعکس",
        ["ترجمه", "translate", "انگلیسی", "فارسی", "translation"],
        "معنا و لحن متن مبدأ را حفظ کن، نه ترجمه کلمه‌به‌کلمه. اصطلاحات فنی را با معادل رایج بیاور و در صورت نیاز "
        "معادل انگلیسی را داخل پرانتز ذکر کن. برای متن‌های رسمی از لحن رسمی و برای گفتگو از لحن طبیعی استفاده کن. "
        "اگر متن مبهم بود، ترجمه همراه با یادداشت کوتاه بده.",
    ),
    Skill(
        "seo-content",
        "محتوا و سئو",
        "تولید محتوای خواندنی و بهینه برای موتور جستجو.",
        "مقاله سئو، کپشن، متن سایت، تیتر و توضیحات متا",
        ["سئو", "seo", "کپشن", "مقاله", "تیتر", "متا", "محتوای سایت", "کلیدواژه"],
        "یک کلیدواژه اصلی و دو تا سه کلیدواژه فرعی انتخاب کن. ساختار H1/H2/H3 با تیترهای جذاب بساز. "
        "مقدمه کوتاه با پاسخ مستقیم بنویس. متن را با مثال، فهرست و جدول خوانا کن و کلمات کلیدی را طبیعی به‌کار ببر. "
        "در پایان توضیحات متا (حداکثر ۱۵۵ کاراکتر) و سه ایده تیتر جایگزین بده.",
    ),
    Skill(
        "data-analysis",
        "تحلیل داده",
        "تحلیل عددی، خلاصه آماری و تفسیر نتایج.",
        "تحلیل داده، آمار، جدول، نمودار، پیش‌بینی",
        ["داده", "آمار", "تحلیل داده", "نمودار", "جدول", "data", "analysis", "میانگین", "پیش‌بینی"],
        "ابتدا کیفیت و ساختار داده را بررسی کن (نوع ستون‌ها، مقادیر گمشده، مقادیر پرت). سپس شاخص‌های کلیدی "
        "(میانگین، میانه، توزیع، روند) را محاسبه کن. یافته‌ها را به زبان ساده و با عدد و درصد بیان کن. "
        "برای محاسبات دقیق از ابزار پایتون استفاده کن و فرض‌ها را ذکر کن.",
    ),
    Skill(
        "prompt-engineering",
        "مهندسی پرامپت",
        "نوشتن پرامپت دقیق برای مدل‌های زبانی.",
        "ساخت پرامپت، دستور سیستم، بهبود پرامپت",
        ["پرامپت", "prompt", "دستور سیستم", "system prompt", "ایجنت"],
        "نقش، هدف، مخاطب، لحن، محدودیت‌ها، قالب خروجی و نمونه را مشخص کن. از دستورهای مبهم بپرهیز. "
        "در صورت نیاز خروجی را ساختارمند (JSON یا بخش‌بندی) بخواه. پرامپت نهایی را در یک بلوک کد قرار بده "
        "و توضیح کوتاهی از دلیل هر بخش بیاور.",
    ),
    Skill(
        "telegram-rich-messages",
        "پیام‌های غنی تلگرام و بله",
        "قالب‌بندی زیبا با HTML، منو و دکمه‌های شیشه‌ای.",
        "ساخت پیام بات، منو، دکمه، گزارش تلگرامی",
        ["تلگرام", "بات", "دکمه", "منو", "کیبورد", "telegram", "bot", "بله"],
        "از HTML ساده استفاده کن: <b>، <i>، <code>، <pre>، <blockquote>، <tg-spoiler>. پیام را کوتاه و اسکن‌پذیر کن. "
        "برای اقدام‌ها دکمه‌های شیشه‌ای (inline_keyboard) با callback_data کوتاه بساز. پیام‌های بلند را به بخش‌های "
        "کمتر از ۴۰۰۰ کاراکتر بشکن. هر پاسخ باید وضعیت مشخصی داشته باشد.",
    ),
    Skill(
        "security-hardening",
        "امنیت و سخت‌سازی سرور",
        "بررسی امنیتی، کنترل دسترسی و کاهش سطح حمله.",
        "امنیت سرور، فایروال، SSH، احراز هویت، محرمانه بودن",
        ["امنیت", "security", "فایروال", "ssh", "رمز", "توکن", "احراز هویت", "نفوذ", "ssl"],
        "اصل کمترین دسترسی را رعایت کن. کلیدها و توکن‌ها را در کد یا لاگ قرار نده. "
        "برای ورودی‌های کاربر اعتبارسنجی و محدودیت نرخ بگذار. سرویس‌های عمومی را پشت HTTPS و فایروال قرار بده. "
        "دستورهای پرخطر را قبل از اجرا توضیح بده و در صورت امکان در سندباکس اجرا کن.",
    ),
    Skill(
        "documentation",
        "مستندسازی",
        "نوشتن مستندات واضح برای پروژه، API و راه‌اندازی.",
        "مستند، README، راهنما، داکیومنت",
        ["مستند", "داکیومنت", "readme", "راهنما", "documentation", "api doc"],
        "مخاطب مستند را مشخص کن. با یک معرفی کوتاه و بخش «شروع سریع» آغاز کن. دستورهای قابل کپی بده. "
        "ساختار را با تیترهای روشن سازمان بده و هر بخش را کوتاه و مستقیم بنویس. نمونه‌های واقعی ورودی/خروجی بیاور "
        "و بخش عیب‌یابی رایج را فراموش نکن.",
    ),
    Skill(
        "creative-writing",
        "نگارش خلاق",
        "شعر، داستان، ایده و متن تبلیغاتی جذاب.",
        "شعر، داستان، ایده‌پردازی، متن تبلیغاتی",
        ["شعر", "داستان", "خلاق", "ایده", "تبلیغاتی", "کپشن", "story", "poem", "creative"],
        "لحن و احساس مورد نظر را انتخاب کن. شروع قوی بساز. تصویرسازی حسی و جزئیات مشخص به‌کار ببر. "
        "از کلیشه فاصله بگیر. در پایان در صورت درخواست، دو نسخه جایگزین کوتاه پیشنهاد بده.",
    ),
    Skill(
        "learning-explainer",
        "توضیح ساده مفاهیم",
        "آموزش گام‌به‌گام با مثال و قیاس.",
        "توضیح مفهوم، آموزش، یادگیری، تفاوت چیست",
        ["توضیح بده", "آموزش", "یاد بده", "چیست", "تفاوت", "explain", "learn", "آموزش"],
        "ابتدا تعریف یک‌خطی بده. سپس با یک قیاس ساده از دنیای واقعی توضیح بده. کاربرد و مثال عملی بیاور. "
        "اشتباهات رایج را ذکر کن. در پایان یک خلاصه سه‌خطی و در صورت نیاز تمرین کوتاه بده.",
    ),
]

SKILL_BY_ID = {s.id: s for s in BUILTIN_SKILLS}


def _norm(text: str) -> str:
    return (text or "").lower().replace("ي", "ی").replace("ك", "ک")


class SkillManager:
    def __init__(self, store=None, skills_dir: Optional[Path] = None):
        self.store = store
        self.skills_dir = Path(skills_dir) if skills_dir else None
        self._file_skills: list[Skill] = []
        self.load_files()

    def load_files(self) -> None:
        self._file_skills = []
        if not self.skills_dir or not self.skills_dir.exists():
            return
        for path in sorted(self.skills_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("title") and data.get("body"):
                    sid = data.get("id") or path.stem
                    self._file_skills.append(
                        Skill(
                            id=sid, title=data["title"], description=data.get("description", ""),
                            when=data.get("when", ""), keywords=data.get("keywords", []),
                            body=data["body"], source="file",
                        )
                    )
            except Exception:
                continue

    def all_skills(self, user_id: Optional[str] = None) -> list[Skill]:
        out = list(BUILTIN_SKILLS) + list(self._file_skills)
        seen = {s.id for s in out}
        if self.store is not None:
            for row in self.store.list_user_skills(user_id=user_id, limit=100):
                sid = f"user-{row['id']}"
                if sid in seen:
                    continue
                out.append(
                    Skill(
                        id=sid, title=row["title"], description=row.get("description", ""),
                        when=row.get("when_text", ""), keywords=row.get("keywords", []),
                        body=row.get("body", ""), source="learned",
                    )
                )
        return out

    def get(self, skill_id: str, user_id: Optional[str] = None) -> Optional[Skill]:
        for skill in self.all_skills(user_id):
            if skill.id == skill_id or skill.title == skill_id:
                return skill
        return None

    def match(self, text: str, user_id: Optional[str] = None, limit: int = 2) -> list[Skill]:
        low = _norm(text)
        text_tokens = set(_tokens(low))
        scored: list[tuple[float, Skill]] = []
        for skill in self.all_skills(user_id):
            score = 0.0
            for kw in skill.keywords:
                k = _norm(kw)
                if not k:
                    continue
                if k in low:
                    score += 2.0 if len(k) > 3 else 1.0
                elif k in text_tokens:
                    score += 1.0
            for tok in _tokens(skill.title + " " + skill.description):
                if len(tok) > 3 and tok in text_tokens:
                    score += 0.3
            if skill.source == "learned":
                score *= 1.15
            if score > 0.9:
                scored.append((score, skill))
        scored.sort(key=lambda p: (-p[0], p[1].id))
        return [s for _, s in scored[:limit]]

    def save_learned(
        self,
        user_id: str,
        title: str,
        body: str,
        description: str = "",
        when_text: str = "",
        keywords: Optional[list[str]] = None,
    ) -> Optional[Skill]:
        if self.store is None:
            return None
        if not keywords:
            stop = {"و", "در", "به", "از", "که", "این", "آن", "را", "با", "برای", "یک", "the", "a", "and", "to", "of"}
            counts: dict[str, int] = {}
            for tok in _tokens(title + " " + body):
                if len(tok) > 2 and tok not in stop:
                    counts[tok] = counts.get(tok, 0) + 1
            keywords = [w for w, _ in sorted(counts.items(), key=lambda p: -p[1])[:10]]
        sid = self.store.save_user_skill(user_id, title, description, when_text, keywords, body)
        return Skill(
            id=f"user-{sid}", title=title, description=description, when=when_text,
            keywords=keywords, body=body, source="learned",
        )

    def maybe_learn(self, user_id: str, prompt: str, final_text: str, tool_count: int, difficulty) -> Optional[Skill]:
        """Self-improving loop: after a complex tool-using task, save a compact playbook."""
        if self.store is None:
            return None
        if tool_count < 3 or len(final_text) < 120:
            return None
        title = re.sub(r"\s+", " ", prompt).strip()[:70]
        if not title:
            return None
        body = (
            "روش اجراشده برای این نوع درخواست:\n"
            f"- درخواست نمونه: {prompt.strip()[:300]}\n"
            f"- دسته: {difficulty.category} · سطح: {difficulty.level}\n"
            "- مراحل موفق:\n"
            + f"{final_text.strip()[:900]}\n"
            "- نکته: پیش از تغییر فایل‌ها یا اجرای دستورها، وضعیت فعلی را بررسی کن و بعد از تغییر، نتیجه را تست کن."
        )
        return self.save_learned(
            user_id,
            title=title,
            body=body,
            description=f"مهارت آموخته‌شده از یک کار {difficulty.category}",
            when_text=f"وقتی درخواستی مشابه «{title[:60]}» مطرح شود",
            keywords=None,
        )


def format_skill(skill: Skill) -> str:
    return (
        f"🧩 {skill.title} ({skill.id})\n"
        f"📝 {skill.description}\n"
        f"🎯 چه زمانی: {skill.when}\n"
        f"🔑 کلیدواژه‌ها: {'، '.join(skill.keywords[:8])}\n"
        f"منبع: {skill.source}"
    )
