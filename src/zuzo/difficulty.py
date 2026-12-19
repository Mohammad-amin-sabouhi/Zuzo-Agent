"""Message difficulty engine.

Scores every incoming message so Zuzo can pick the right model, decide whether
to think deeper and activate tools/research before spending tokens.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LEVELS = ("easy", "medium", "hard", "expert")
LEVEL_FA = {"easy": "آسان", "medium": "متوسط", "hard": "سخت", "expert": "خیلی سخت"}
LEVEL_ICON = {"easy": "🟢", "medium": "🟡", "hard": "🟠", "expert": "🔴"}
CATEGORY_FA = {
    "chat": "گفتگو",
    "code": "کدنویسی",
    "research": "پژوهش و جستجو",
    "reasoning": "استدلال و تحلیل",
    "planning": "برنامه‌ریزی",
    "creative": "نگارش خلاق",
    "translation": "ترجمه",
}

PERSIAN_CHARS = re.compile(r"[\u0600-\u06FF]")


def _has(text: str, words: list[str]) -> int:
    hits = 0
    low = text.lower()
    for w in words:
        if re.search(r"[\u0600-\u06FF]", w):
            if w in low:
                hits += 1
        elif " " in w:
            if w in low:
                hits += 1
        elif re.search(rf"(?<![a-z0-9_]){re.escape(w)}(?![a-z0-9_])", low):
            hits += 1
    return hits


CODE_WORDS = [
    "```", "def ", "class ", "function ", "import ", "const ", "let ", "var ",
    "async ", "await ", "return ", "console.log", "print(", "select ", "insert ",
    "python", "javascript", "typescript", "golang", "rust", "java ", "php ", "sql",
    "html", "css", "react", "docker", "git ", "api ", "json", "regex", "bash", "shell",
    "پایتون", "جاوااسکریپت", "کد", "کدنویسی", "تابع", "کلاس", "برنامه‌نویسی", "اسکریپت",
    "دیباگ", "ارور", "خطای", "باگ", "الگوریتم", "ریاضی", "دیتابیس", "کوئری", "ریگولار",
]
STRONG_CODE = ["```", "def ", "class ", "function ", "import ", "console.log", "کدنویسی", "پایتون", "جاوااسکریپت"]

REASONING_WORDS = [
    "چرا", "چگونه", "تحلیل", "مقایسه", "ارزیابی", "استدلال", "اثبات", "نقد",
    "طراحی", "معماری", "بهینه‌سازی", "ریسک", "استراتژی", "تصمیم", "مزایا و معایب",
    "نقاط قوت", "سناریو", "شبیه‌سازی", "پیش‌بینی", "علت", "رابطه", "پیامد",
    "why", "analyze", "analyse", "compare", "evaluate", "prove", "strategy",
    "architecture", "design", "tradeoff", "trade-off", "optimize", "reasoning",
    "critique", "implications", "root cause", "step by step", "pros and cons",
]

MULTI_STEP_WORDS = [
    "سپس", "بعد از آن", "ابتدا", "مرحله", "گام به گام", "گام‌به‌گام", "سپس",
    "و بعد", "در نهایت", "اول", "دوم", "سوم", "نقشه راه", "چک‌لیست",
    "then", "after that", "step by step", "first,", "second,", "finally",
    "roadmap", "checklist", "pipeline", "workflow",
]

RESEARCH_WORDS = [
    "جستجو", "جست‌وجو", "سرچ کن", "بگرد", "اخبار", "جدیدترین", "آخرین", "امروز",
    "قیمت روز", "آب و هوا", "هواشناسی", "کیست", "چیست", "منبع", "لینک", "مقاله",
    "search", "look up", "latest", "news", "today", "current", "who is",
    "weather", "price of", "source", "references",
]

TOOL_WORDS = [
    "اجرا کن", "نصب کن", "بساز", "فایل", "پوشه", "دایرکتوری", "سرور", "ترمینال",
    "دستور", "اسکریپت", "دانلود", "ذخیره کن", "ویرایش کن", "بخوان", "گیت", "دوباره راه",
    "run ", "install", "execute", "create a file", "write a file", "read the file",
    "directory", "folder", "terminal", "command", "download", "save it", "edit the file",
]

PLANNING_WORDS = [
    "برنامه", "برنامه‌ریزی", "نقشه", "کارها", "وظایف", "تسک", "زمان‌بندی", "اولویت",
    "اهداف", "پروژه", "مدیریت کار", "تقسیم کار", "ددلاین",
    "plan", "roadmap", "schedule", "todo", "kanban", "milestone", "task list", "project plan",
]

CREATIVE_WORDS = [
    "شعر", "داستان", "متن تبلیغاتی", "کپشن", "مقاله", "سخنرانی", "ایده", "خلاقانه",
    "story", "poem", "essay", "caption", "marketing copy", "brainstorm", "creative",
]

TRANSLATION_WORDS = [
    "ترجمه", "ترجمه کن", "به انگلیسی", "به فارسی", "translate",
]

GREETING_WORDS = [
    "سلام", "درود", "صبح بخیر", "شب بخیر", "خوبی", "چطوری", "ممنون", "مرسی",
    "hi", "hello", "hey", "thanks", "thank you", "good morning", "how are you",
]


@dataclass
class Difficulty:
    level: str
    score: int
    category: str
    needs_tools: bool = False
    needs_research: bool = False
    needs_reasoning: bool = False
    language: str = "fa"
    reasons: list[str] = field(default_factory=list)

    @property
    def label_fa(self) -> str:
        return LEVEL_FA.get(self.level, self.level)

    @property
    def icon(self) -> str:
        return LEVEL_ICON.get(self.level, "⚪")

    @property
    def wants_thinking(self) -> bool:
        return self.level in ("hard", "expert") or self.needs_reasoning

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "score": self.score,
            "category": self.category,
            "label_fa": self.label_fa,
            "needs_tools": self.needs_tools,
            "needs_research": self.needs_research,
            "needs_reasoning": self.needs_reasoning,
            "language": self.language,
            "reasons": list(self.reasons),
        }


def _level_for(score: int) -> str:
    if score < 25:
        return "easy"
    if score < 48:
        return "medium"
    if score < 72:
        return "hard"
    return "expert"


def analyze(text: str) -> Difficulty:
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return Difficulty("easy", 0, "chat", language="fa", reasons=["پیام خالی"])

    words = re.findall(r"\S+", raw)
    word_count = len(words)
    length = len(raw)
    fa_question = any(q in raw for q in ("؟", "?", "چیست", "چیه", "کجاست", "چطور", "چگونه", "چرا"))
    lang = "fa" if PERSIAN_CHARS.search(raw) else "en"

    reasons: list[str] = []
    score = 0

    # 1) Length / complexity
    if length > 900:
        score += 26
        reasons.append("متن بسیار بلند")
    elif length > 400:
        score += 20
        reasons.append("متن بلند")
    elif length > 160:
        score += 13
        reasons.append("متن نسبتاً بلند")
    elif length > 60:
        score += 6
    elif word_count <= 4:
        score += 0

    # 2) Greeting / small talk shortcut
    greet_hits = _has(raw, GREETING_WORDS)
    if greet_hits and word_count <= 7 and length < 45:
        return Difficulty(
            "easy", 4, "chat", language=lang,
            reasons=["گفتگوی کوتاه و ساده"],
        )

    # 3) Code
    code_hits = _has(raw, CODE_WORDS)
    strong_code = _has(raw, STRONG_CODE)
    has_code_block = "```" in raw
    if has_code_block:
        score += 24
        reasons.append("قطعه کد در پیام")
    elif strong_code:
        score += 20
        reasons.append("موضوع برنامه‌نویسی")
    elif code_hits:
        score += 10
        reasons.append("اشاره فنی/کدی")
    if code_hits >= 2:
        score += 8
        reasons.append("چند اشاره فنی")

    # 4) Reasoning keywords
    reasoning_hits = _has(raw, REASONING_WORDS)
    if reasoning_hits:
        score += min(30, reasoning_hits * 8)
        reasons.append("کلیدواژه‌های تحلیل و استدلال")
        if reasoning_hits >= 2:
            score += 8
            reasons.append("چند محور تحلیلی")

    # 5) Multi-step instructions
    multi_hits = _has(raw, MULTI_STEP_WORDS)
    if multi_hits:
        score += min(15, multi_hits * 5)
        reasons.append("چندمرحله‌ای")
    listed_lines = sum(1 for ln in raw.splitlines() if re.match(r"^\s*(\d+[\.\)\-]|[-*•])\s+", ln))
    if listed_lines >= 3:
        score += 8
        reasons.append("فهرست چندبخشی")

    # 6) Research intent
    research_hits = _has(raw, RESEARCH_WORDS)
    needs_research = research_hits > 0
    if needs_research:
        score += 8
        reasons.append("نیاز به جستجو/اطلاعات به‌روز")

    # 7) Tool intent
    tool_hits = _has(raw, TOOL_WORDS)
    needs_tools = tool_hits > 0 or code_hits > 0 or has_code_block or needs_research
    if tool_hits:
        score += 7
        reasons.append("نیاز به ابزار/اجرا")

    # 8) Math complexity
    if re.search(r"\d", raw) and re.search(r"[+\-*/=^%]", raw) and word_count > 3:
        score += 6
        reasons.append("محاسبه")

    # 9) Long analytical message bonus
    if reasoning_hits >= 2 and length > 80:
        score += 10
        reasons.append("درخواست تحلیلی مفصل")
    if (research_hits and reasoning_hits) or (code_hits and reasoning_hits):
        score += 8
        reasons.append("ترکیب چند مهارت")

    # 10) Questions
    if fa_question and length > 60:
        score += 4
    elif fa_question and length > 25:
        score += 2

    # 11) Planning / creative / translation
    planning_hits = _has(raw, PLANNING_WORDS)
    creative_hits = _has(raw, CREATIVE_WORDS)
    translation_hits = _has(raw, TRANSLATION_WORDS)
    if planning_hits:
        score += min(12, planning_hits * 6)
        reasons.append("برنامه‌ریزی")
    if creative_hits:
        score += 4
    if translation_hits:
        score += 3

    score = max(0, min(100, int(round(score))))
    level = _level_for(score)
    needs_reasoning = reasoning_hits > 0 or level in ("hard", "expert")

    # Category priority
    if code_hits > 0 or has_code_block or (strong_code and research_hits == 0):
        category = "code"
    elif research_hits > 0:
        category = "research"
    elif reasoning_hits >= 2 and reasoning_hits >= planning_hits:
        category = "reasoning"
    elif planning_hits > 0:
        category = "planning"
    elif translation_hits > 0 and translation_hits >= creative_hits:
        category = "translation"
    elif creative_hits > 0 and reasoning_hits == 0:
        category = "creative"
    elif reasoning_hits > 0 or length > 200:
        category = "reasoning"
    else:
        category = "chat"

    return Difficulty(
        level=level,
        score=score,
        category=category,
        needs_tools=needs_tools,
        needs_research=needs_research,
        needs_reasoning=needs_reasoning,
        language=lang,
        reasons=reasons[:6],
    )
