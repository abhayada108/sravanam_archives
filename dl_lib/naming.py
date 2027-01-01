"""Chronological and scripture/topic filename formatters for audio archives."""

from __future__ import annotations

import html
import os
import re
import unicodedata
from pathlib import Path

MONTH_MAP = {
    "jan": "01", "january": "01",
    "feb": "02", "february": "02",
    "mar": "03", "march": "03",
    "apr": "04", "april": "04",
    "may": "05",
    "jun": "06", "june": "06",
    "jul": "07", "july": "07",
    "aug": "08", "august": "08",
    "sep": "09", "sept": "09", "september": "09",
    "oct": "10", "october": "10",
    "nov": "11", "november": "11",
    "dec": "12", "december": "12",
}

SCRIPTURE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:Sri[\s_]+)?Srimad[-\s_]+Bhagavatam\b", re.I), "SB"),
    (re.compile(r"\b(?:Sri[\s_]+)?Bhagavad[-\s_]+gita(?:[\s_]+As[\s_]+It[\s_]+Is)?\b", re.I), "BG"),
    (re.compile(r"\b(?:Sri[\s_]+)?C(?:h)?aitanya[-\s_]+c(?:h)?aritamr(?:i)?ta\b", re.I), "CC"),
    (re.compile(r"\bThe[\s_]+Nectar[\s_]+of[\s_]+Devotion\b|\bNectar[\s_]+of[\s_]+Devotion\b", re.I), "NOD"),
    (re.compile(r"\bThe[\s_]+Nectar[\s_]+of[\s_]+Instruction\b|\bNectar[\s_]+of[\s_]+Instruction\b", re.I), "NOI"),
    (re.compile(r"\bSri[\s_]+Isopanisad\b|\bIsopanisad\b", re.I), "ISO"),
]


def to_ascii(text: str) -> str:
    text = html.unescape(text).strip()
    # Handle common Sanskrit characters before NFKD stripping
    repl = {
        "ṛ": "r", "Ṛ": "R",
        "ṝ": "r", "Ṝ": "R",
        "ḷ": "l", "Ḷ": "L",
        "ṣ": "s", "Ṣ": "S",
        "ś": "s", "Ś": "S",
        "ṇ": "n", "Ṇ": "N",
        "ñ": "n", "Ñ": "N",
        "ṅ": "n", "Ṅ": "N",
        "ṭ": "t", "Ṭ": "T",
        "ḍ": "d", "Ḍ": "D",
        "ṁ": "m", "Ṁ": "M",
        "ḥ": "h", "Ḥ": "H",
        "’": "'", "‘": "'", "“": "", "”": "", "–": "-", "—": "-",
    }
    for k, v in repl.items():
        text = text.replace(k, v)
    norm = unicodedata.normalize("NFKD", text)
    return norm.encode("ascii", "ignore").decode("ascii")


def sanitize_token(text: str, max_len: int = 110) -> str:
    text = to_ascii(text)
    text = re.sub(r'[\\/:*?"<>|\r\n\t\']+', "", text)
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    text = re.sub(r"_{2,}", "_", text)
    text = text.strip(" ._-")
    if len(text) > max_len:
        text = text[:max_len].rstrip(" ._-")
    return text or "Lecture"


def abbreviate_scripture(topic: str) -> str:
    out = to_ascii(topic)
    for pat, abbr in SCRIPTURE_PATTERNS:
        out = pat.sub(abbr, out)
    # Collapse e.g. "SB 1.7.5" -> "SB_1.7.5" and "CC Madhya-lila 20.385" -> "CC_Madhya-lila_20.385"
    out = re.sub(r"\b(SB|BG|CC|NOD|NOI|ISO)\s+", r"\1_", out)
    return sanitize_token(out, max_len=110)


def format_jps_arch_rel_path(title: str, slug: str, media_tag: str) -> str:
    """Format jayapatakaswamiarchives.net entry into YYYY/MM/YYYY-MM-DD_<Topic>_<tag>.mp3."""
    clean_title = html.unescape(title).strip()
    m = re.match(r"^(\d{4})(\d{2})(\d{2})\s+(.*)$", clean_title)
    if m:
        yyyy, mm, dd, rest = m.groups()
        topic = abbreviate_scripture(rest or slug)
        return f"{yyyy}/{mm}/{yyyy}-{mm}-{dd}_{topic}_{media_tag}.mp3"

    m_slug = re.match(r"^(\d{4})(\d{2})(\d{2})", slug)
    if m_slug:
        yyyy, mm, dd = m_slug.groups()
        topic = abbreviate_scripture(clean_title or slug)
        return f"{yyyy}/{mm}/{yyyy}-{mm}-{dd}_{topic}_{media_tag}.mp3"

    topic = abbreviate_scripture(clean_title or slug)
    return f"Undated/{topic}_{media_tag}.mp3"


def format_jps_idt_rel_path(orig_rel_path: str) -> str:
    """Format an IDT Jayapataka Swami path into YYYY/MM/YYYY-MM-DD_<Topic>.mp3."""
    p = Path(orig_rel_path)
    stem = to_ascii(p.stem)
    # Strip redundant leading "JPS_" since all files are in JPS archive
    topic_raw = re.sub(r"^JPS[_-]+", "", stem, flags=re.I)

    # 1. Explicit YYYY-MM-DD anywhere
    m_full = re.search(r"(?:^|[_-])((?:19|20)\d{2})-(\d{2})-(\d{2})(?:[_-]|$)", topic_raw)
    if m_full:
        yyyy, mm, dd = m_full.groups()
        if 1 <= int(mm) <= 12 and 1 <= int(dd) <= 31:
            cleaned = (topic_raw[:m_full.start()] + "_" + topic_raw[m_full.end():]).strip("_-")
            topic = sanitize_token(abbreviate_scripture(cleaned or "Lecture"), max_len=120)
            return f"{yyyy}/{mm}/{yyyy}-{mm}-{dd}_{topic}.mp3"

    # 2. DD_Mon_YYYY (e.g. 30_Mar_2007 or 12_Nov_2007)
    m_dmy = re.search(
        r"(?:^|[_-])(\d{1,2})[_-]([A-Za-z]{3,9})[_-]((?:19|20)\d{2})(?:[_-]|$)",
        topic_raw,
    )
    if m_dmy:
        dd_s, mon_s, yyyy = m_dmy.groups()
        mm = MONTH_MAP.get(mon_s.lower())
        dd = f"{int(dd_s):02d}"
        if mm and 1 <= int(dd) <= 31:
            cleaned = (topic_raw[:m_dmy.start()] + "_" + topic_raw[m_dmy.end():]).strip("_-")
            topic = sanitize_token(abbreviate_scripture(cleaned or "Lecture"), max_len=120)
            return f"{yyyy}/{mm}/{yyyy}-{mm}-{dd}_{topic}.mp3"

    # 3. Trailing/delimited YY-MM-DD (avoid matching SB_01-02-10 verse numbers right after book code)
    # Match _-_YY-MM-DD or at end after _ when not preceded by book code
    for m_y2 in re.finditer(r"(?:_-_|_)(\d{2})-(\d{2})-(\d{2})(?=[_-]|$)", topic_raw):
        prefix = topic_raw[:m_y2.start()]
        if re.search(r"(?:^|[_-])(SB|BG|CC|Adi|Madhya|Antya|Chapter)$", prefix, re.I):
            continue
        yy_i, mm_i, dd_i = int(m_y2.group(1)), int(m_y2.group(2)), int(m_y2.group(3))
        if (0 <= yy_i <= 26 or 70 <= yy_i <= 99) and 1 <= mm_i <= 12 and 1 <= dd_i <= 31:
            yyyy = f"{1900 + yy_i if yy_i >= 70 else 2000 + yy_i}"
            mm = f"{mm_i:02d}"
            dd = f"{dd_i:02d}"
            cleaned = (topic_raw[:m_y2.start()] + "_" + topic_raw[m_y2.end():]).strip("_-")
            topic = sanitize_token(abbreviate_scripture(cleaned or "Lecture"), max_len=120)
            return f"{yyyy}/{mm}/{yyyy}-{mm}-{dd}_{topic}.mp3"

    # 4. Year-only (e.g. _1997 or _2008)
    m_yr = re.search(r"(?:^|[_-])((?:19[7-9]\d|20[0-2]\d))(?:[_-]|$)", topic_raw)
    if m_yr:
        yyyy = m_yr.group(1)
        cleaned = (topic_raw[:m_yr.start()] + "_" + topic_raw[m_yr.end():]).strip("_-")
        topic = sanitize_token(abbreviate_scripture(cleaned or "Lecture"), max_len=120)
        return f"{yyyy}/{yyyy}_{topic}.mp3"

    # 5. Undated — keep top category folder if informative
    topic = sanitize_token(abbreviate_scripture(topic_raw), max_len=120)
    parts = [sanitize_token(part, max_len=50) for part in p.parts[:-1] if "ISKCON" not in part and "His_Holiness" not in part]
    sub = os.path.join(*parts) if parts else ""
    return f"Undated/{sub}/{topic}.mp3" if sub else f"Undated/{topic}.mp3"
