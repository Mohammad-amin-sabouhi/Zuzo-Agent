"""Terminal look & feel: colors, white fox mascot, banner and watermark."""
from __future__ import annotations

import os
import re
import shutil
import sys
from typing import Optional

from . import __version__
from .tokens import fmt_tokens

HEX = {
    "orange": "#FF8A3D",
    "amber": "#FFB86B",
    "white": "#F5F1E8",
    "ice": "#8FD3FF",
    "dim": "#7C8594",
    "green": "#4ADE80",
    "red": "#FF6363",
    "gold": "#FFD166",
    "purple": "#C084FC",
    "cyan": "#67E8F9",
    "gray": "#9CA3AF",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def color_enabled(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _hex_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def c(text: str, color: str = "white", *, bold: bool = False, dim: bool = False, italic: bool = False, enabled: Optional[bool] = None) -> str:
    use = color_enabled() if enabled is None else enabled
    if not use:
        return str(text)
    rgb = HEX.get(color, color)
    if not rgb.startswith("#"):
        rgb = HEX.get(color, HEX["white"])
    r, g, b = _hex_rgb(rgb)
    codes = [f"38;2;{r};{g};{b}"]
    if bold:
        codes.append("1")
    if dim:
        codes.append("2")
    if italic:
        codes.append("3")
    return f"\x1b[{';'.join(codes)}m{text}\x1b[0m"


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", str(text))


def term_width(default: int = 86) -> int:
    try:
        return max(60, min(120, shutil.get_terminal_size((default, 24)).columns))
    except Exception:
        return default


FOX_LINES = [
    r"    /\   /\    ",
    r"   /  \_/  \   ",
    r"  /  ◠   ◠  \  ",
    r" (   ╰───╯   ) ",
    r"  \  ─────  /  ",
    r"   \_______/   ",
]
FOX_COLORS = ["orange", "amber", "white", "white", "amber", "orange"]

LOGO_LINES = [
    "███████╗██╗   ██╗███████╗ ██████╗ ",
    "╚══███╔╝██║   ██║╚══███╔╝██╔═══██╗",
    "  ███╔╝ ██║   ██║  ███╔╝ ██║   ██║",
    " ███╔╝  ██║   ██║ ███╔╝  ██║   ██║",
    "███████╗╚██████╔╝███████╗╚██████╔╝",
    "╚══════╝ ╚═════╝ ╚══════╝ ╚═════╝ ",
]
LOGO_COLORS = ["orange", "orange", "amber", "white", "white", "ice"]

WATERMARK = "🦊 ZUZO · WHITE FOX AI AGENT"
WATERMARK_TEXT = "Z U Z O  ·  W H I T E  F O X  A G E N T"


def watermark_band(enabled: Optional[bool] = None) -> str:
    use = color_enabled() if enabled is None else enabled
    width = max(40, term_width() - 2)
    unit = "· " + WATERMARK_TEXT + " · "
    reps = max(1, (width // len(unit)) + 1)
    band = (unit * reps)[:width]
    return c(band, "dim", enabled=use)


def banner(enabled: Optional[bool] = None) -> str:
    use = color_enabled() if enabled is None else enabled
    lines: list[str] = []
    lines.append("")
    lines.append(c(watermark_band(use), enabled=use))
    lines.append("")
    for i in range(6):
        fox = c(FOX_LINES[i], FOX_COLORS[i], bold=(i in (2, 3)), enabled=use)
        logo = c(LOGO_LINES[i], LOGO_COLORS[i], bold=True, enabled=use)
        lines.append(f"  {fox}   {logo}")
    lines.append("")
    tag = "روباه سفید هوش مصنوعی روی سرور تو"
    lines.append("  " + c("🦊 Zuzo · " + tag, "white", bold=True, enabled=use) + "   " + c(f"v{__version__}", "gold", enabled=use))
    sub = "جستجو · ترمینال · تلگرام · بله · مدل لوکال · برنامه‌ریزی · حافظه · مهارت"
    lines.append("  " + c(sub, "dim", enabled=use))
    lines.append("")
    lines.append("  " + c(watermark_band(use), enabled=use))
    lines.append("")
    lines.append("  " + c("برای شروع بنویس یا /help را بزن.  ·  خروج: /exit یا Ctrl+D", "ice", enabled=use))
    lines.append("")
    return "\n".join(lines)


def print_banner(enabled: Optional[bool] = None) -> None:
    print(banner(enabled))


def footer(result, *, estimated_label: bool = True) -> str:
    """Fancy token/time/provider footer printed under every answer."""
    diff = result.difficulty
    usage = result.usage
    token_part = f"🪙 {usage.total_tokens:,} توکن"
    detail = f"ورودی {fmt_tokens(usage.prompt_tokens)} · خروجی {fmt_tokens(usage.completion_tokens)}"
    if usage.reasoning_tokens:
        detail += f" · تفکر {fmt_tokens(usage.reasoning_tokens)}"
    if usage.estimated:
        detail += " · تقریبی"
    if usage.total_tokens == 0:
        token_part = "🪙 0 توکن"
        detail = "بدون مصرف"
    level = f"{diff.icon} سطح: {diff.label_fa}" if diff else "🎯 سطح: —"
    parts = [
        token_part,
        f"({detail})",
        f"⚡ {result.provider}/{result.model}",
        f"⏱ {result.elapsed:.1f}s",
        level,
    ]
    if result.tool_count:
        parts.append(f"🛠 {result.tool_count} ابزار")
    if result.thinking:
        parts.append("💭 دارای تفکر")
    line1 = "  ".join(parts)
    line2 = f"─── {WATERMARK} ───"
    return "\n" + c("  " + line1, "dim") + "\n" + c("  " + line2, "dim", dim=True)


def render_markdown(text: str, enabled: Optional[bool] = None) -> str:
    """Lightweight ANSI markdown renderer for terminal output."""
    use = color_enabled() if enabled is None else enabled
    if not use:
        return text
    out: list[str] = []
    in_code = False
    for line in str(text).splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            out.append(c(line, "dim"))
            continue
        if in_code:
            out.append(c(line, "ice"))
            continue
        if re.match(r"^#{1,6}\s+", line):
            out.append(c(line, "orange", bold=True))
            continue
        rendered = re.sub(r"`([^`]+)`", lambda m: c(m.group(1), "ice"), line)
        rendered = re.sub(r"\*\*([^*]+)\*\*", lambda m: c(m.group(1), "white", bold=True), rendered)
        out.append(rendered)
    return "\n".join(out)


def mask_secret(value: str, visible: int = 4) -> str:
    value = str(value or "")
    if not value:
        return "—"
    if len(value) <= visible + 2:
        return "•" * len(value)
    return value[:visible] + "…" + value[-2:]


def token_badge(n: int) -> str:
    return f"🪙 {fmt_tokens(n)}"
