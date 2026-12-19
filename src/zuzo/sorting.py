"""Text sorting engines.

A set of deterministic text ordering and extraction engines used from the
terminal, the bots and as an agent tool:

  alphabetical / alphabetical_desc  Persian-aware collation
  length / length_desc              by character length
  natural                           human/numeric ordering (file2 < file10)
  frequency                         by repeated token frequency
  relevance                         query-aware BM25-like ranking
  semantic                          TF-IDF cosine similarity to a query
  date                              oldest/newest first (ISO + common formats)
  dedupe                            remove near-duplicate lines
  summarize                         extractive summary (top sentences)
  keywords                          top keywords
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime

PERSIAN_ORDER = "آاءأإبپتثجچحخدذرزژسشصضطظعغفقکگلمنوهی"
_ORDER = {ch: i for i, ch in enumerate(PERSIAN_ORDER)}

TOKEN_RE = re.compile(r"[A-Za-z0-9\u0600-\u06FF]+")


def normalize_text(text: str) -> str:
    text = str(text or "")
    return (
        text.replace("ي", "ی")
        .replace("ك", "ک")
        .replace("ۀ", "ه")
        .replace("\u200c", " ")
        .replace("\u200f", "")
        .replace("\u200e", "")
    )


def tokens(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(normalize_text(text))]


def _alpha_key(text: str):
    norm = normalize_text(text).lower()
    out = []
    for ch in norm:
        if ch in _ORDER:
            out.append((1, _ORDER[ch], ch))
        elif ch.isdigit():
            out.append((0, int(ch), ch))
        elif ch.isalpha():
            out.append((2, ord(ch), ch))
        elif ch.isspace():
            out.append((-1, 0, ch))
    return out


def natural_key(text: str):
    parts = re.split(r"(\d+)", str(text or ""))
    return [int(p) if p.isdigit() else _alpha_key(p) for p in parts]


def bm25_scores(query: str, docs: list[str]) -> list[float]:
    q = tokens(query)
    if not q:
        return [0.0] * len(docs)
    tokenized = [tokens(d) for d in docs]
    n = max(1, len(docs))
    avgdl = sum(len(d) for d in tokenized) / n or 1.0
    df = Counter()
    for dt in tokenized:
        for tok in set(dt):
            df[tok] += 1
    k1, b = 1.5, 0.75
    scores = []
    for dt in tokenized:
        tf = Counter(dt)
        dl = len(dt)
        s = 0.0
        for tok in q:
            if tf[tok] == 0:
                continue
            idf = math.log(1 + (n - df[tok] + 0.5) / (df[tok] + 0.5))
            s += idf * (tf[tok] * (k1 + 1)) / (tf[tok] + k1 * (1 - b + b * dl / avgdl))
        scores.append(s)
    return scores


def tfidf_cosine(query: str, docs: list[str]) -> list[float]:
    q = tokens(query)
    tokenized = [tokens(d) for d in docs]
    n = max(1, len(docs))
    df = Counter()
    for dt in tokenized:
        for tok in set(dt):
            df[tok] += 1
    idf = {tok: math.log((n + 1) / (df[tok] + 1)) + 1 for tok in df}

    def vec(toks):
        tf = Counter(toks)
        return {tok: (1 + math.log(c)) * idf.get(tok, 1.0) for tok, c in tf.items()}

    qv = vec(q)
    q_norm = math.sqrt(sum(v * v for v in qv.values())) or 1.0
    out = []
    for dt in tokenized:
        dv = vec(dt)
        d_norm = math.sqrt(sum(v * v for v in dv.values())) or 1.0
        dot = sum(qv.get(tok, 0.0) * val for tok, val in dv.items())
        out.append(dot / (q_norm * d_norm))
    return out


def _date_key(text: str) -> float:
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).timestamp()
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).timestamp()
        except ValueError:
            pass
    m = re.search(r"(\d{4})[-/.](\d{1,2})", text)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), 1).timestamp()
        except ValueError:
            pass
    return 0.0


def _similarity(a: str, b: str) -> float:
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 1.0 if a.strip() == b.strip() else 0.0
    return len(ta & tb) / len(ta | tb)


def summarize_text(text: str, max_sentences: int = 3, query: str = "") -> str:
    text = (text or "").strip()
    if not text:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟۔])\s+|\n+", text) if s.strip()]
    if len(sentences) <= max_sentences:
        return " ".join(sentences)
    scores = bm25_scores(query, sentences) if query else [0.0] * len(sentences)
    lengths = [len(tokens(s)) for s in sentences] or [1]
    avg_len = sum(lengths) / max(1, len(lengths))
    ranked = []
    for i, s in enumerate(sentences):
        pos_bonus = 0.4 if i == 0 else (0.15 if i == 1 else 0.0)
        len_penalty = -0.1 if lengths[i] > avg_len * 2.2 else 0.0
        uniq_bonus = len(set(tokens(s))) / max(1, lengths[i]) * 0.5
        ranked.append((scores[i] + pos_bonus + len_penalty + uniq_bonus, i))
    top = sorted(ranked, key=lambda x: (-x[0], x[1]))[:max_sentences]
    chosen = [sentences[i] for _, i in sorted(top, key=lambda x: x[1])]
    return " ".join(chosen)


ENGINES: dict[str, dict] = {
    "alphabetical": {"title": "الفبایی (فارسی)", "desc": "مرتب‌سازی صعودی بر اساس الفبای فارسی و انگلیسی"},
    "alphabetical_desc": {"title": "الفبایی نزولی", "desc": "مرتب‌سازی نزولی الفبایی"},
    "length": {"title": "طول کوتاه به بلند", "desc": "مرتب‌سازی بر اساس تعداد کاراکتر"},
    "length_desc": {"title": "طول بلند به کوتاه", "desc": "بلندترین موارد اول"},
    "natural": {"title": "طبیعی", "desc": "ترتیب انسانی؛ file2 قبل از file10"},
    "frequency": {"title": "فراوانی", "desc": "تکرارشونده‌ترین خطوط اول"},
    "relevance": {"title": "ارتباط با پرسش (BM25)", "desc": "بهترین تطابق با متن پرسش"},
    "semantic": {"title": "شباهت معنایی (TF-IDF)", "desc": "شباهت کلمات با پرسش"},
    "date": {"title": "تاریخی (قدیمی به جدید)", "desc": "بر اساس تاریخ موجود در متن"},
    "date_desc": {"title": "تاریخی (جدید به قدیم)", "desc": "جدیدترین تاریخ اول"},
    "dedupe": {"title": "حذف تکراری‌ها", "desc": "حذف خطوط کاملاً یکسان و نزدیک به هم"},
    "summarize": {"title": "خلاصه‌ساز استخراجی", "desc": "انتخاب مهم‌ترین جملات"},
    "keywords": {"title": "کلیدواژه‌ها", "desc": "استخراج کلمات کلیدی پرتکرار"},
}


def sort_items(items: list[str], engine: str = "alphabetical", query: str = "") -> list[str]:
    items = [str(x) for x in items]
    engine = (engine or "alphabetical").lower()
    if engine == "alphabetical":
        return sorted(items, key=_alpha_key)
    if engine == "alphabetical_desc":
        return sorted(items, key=_alpha_key, reverse=True)
    if engine == "length":
        return sorted(items, key=lambda x: (len(x), _alpha_key(x)))
    if engine == "length_desc":
        return sorted(items, key=lambda x: (-len(x), _alpha_key(x)))
    if engine == "natural":
        return sorted(items, key=natural_key)
    if engine == "frequency":
        freq = Counter(tokens(" ".join(items)))
        return sorted(items, key=lambda x: (-sum(freq[t] for t in tokens(x)), _alpha_key(x)))
    if engine == "relevance":
        scores = bm25_scores(query, items)
        return [x for _, x in sorted(enumerate(items), key=lambda p: (-scores[p[0]], p[0]))]
    if engine == "semantic":
        scores = tfidf_cosine(query, items)
        return [x for _, x in sorted(enumerate(items), key=lambda p: (-scores[p[0]], p[0]))]
    if engine == "date":
        return sorted(items, key=lambda x: (_date_key(x), _alpha_key(x)))
    if engine == "date_desc":
        return sorted(items, key=lambda x: (-_date_key(x), _alpha_key(x)))
    if engine == "dedupe":
        out: list[str] = []
        for item in items:
            key = " ".join(tokens(item))
            if any(_similarity(item, prev) >= 0.9 for prev in out[-30:]):
                continue
            out.append(item)
        return out
    if engine == "summarize":
        return [summarize_text(" ".join(items), max_sentences=3, query=query)]
    if engine == "keywords":
        stop = {
            "و", "در", "به", "از", "که", "این", "آن", "را", "با", "برای", "یک", "می",
            "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "for", "on",
            "with", "that", "this", "it", "be", "as", "at", "by", "from",
        }
        freq = Counter(t for t in tokens(" ".join(items)) if t not in stop and len(t) > 1)
        return [w for w, _ in freq.most_common(15)]
    raise ValueError(f"موتور مرتب‌سازی ناشناخته: {engine}. موتورهای موجود: {', '.join(ENGINES)}")


def sort_text(text: str, engine: str = "alphabetical", query: str = "") -> str:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    if engine not in ("summarize", "keywords") and len(lines) == 1:
        single = lines[0]
        sep = "\n" if "\n" in single else None
        if "،" in single or "," in single:
            parts = [p.strip() for p in re.split(r"[،,]", single) if p.strip()]
            if len(parts) > 1:
                lines = parts
    if engine in ("summarize", "keywords"):
        return sort_items(lines, engine, query)[0] if engine == "keywords" else sort_items(lines, engine, query)[0]
    return "\n".join(sort_items(lines, engine, query))


def engine_menu() -> str:
    rows = []
    for key, meta in ENGINES.items():
        rows.append(f"• {key} — {meta['title']}: {meta['desc']}")
    return "\n".join(rows)
