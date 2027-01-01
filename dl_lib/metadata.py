"""Metadata lookup and verse/topic normalization for Srila Prabhupada & Jayapataka Swami."""

from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import Any

from .state import atomic_write_json

VANISOURCE_API = "https://vanisource.org/w/api.php"
IDT_BASE = "https://audio.iskcondesiretree.com"

IDT_MONTHS = [
    "01_-_January", "02_-_Feburary", "03_-_March", "04_-_April",
    "05_-_May", "06_-_June", "07_-_July", "08_-_August",
    "09_-_September", "10_-_October", "11_-_November", "12_-_December",
]

ARCHIVE_CODE_LABELS = {
    "BG": "BG",
    "SB": "SB",
    "CC": "CC",
    "ND": "NOD",
    "BS": "BS",
    "IS": "ISO",
    "NO": "NOI",
    "MW": "MW",
    "R1": "CONV",
    "R2": "CONV",
    "R3": "CONV",
    "R4": "CONV",
    "R5": "CONV",
    "CV": "CONV",
    "LE": "LECT",
    "L1": "LECT",
    "L2": "LECT",
    "AR": "ARR",
    "DP": "DEP",
    "IV": "INTV",
    "IN": "INIT",
    "PU": "FEST",
    "AD": "ADDR",
    "ED": "DARSHAN",
    "GC": "CONV",
    "TA": "TALK",
    "DI": "DIKSHA",
    "CR": "CORR",
    "PC": "PRESS",
    "ME": "MTG",
    "MU": "MTG",
    "BJ": "BHAJAN",
    "SP": "LECT",
    "BA": "LECT",
    "DT": "LECT",
}


def slug_clean(text: str, max_len: int = 70) -> str:
    text = text.strip()
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', "-", text)
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip(".-_ ")
    if len(text) > max_len:
        text = text[:max_len].rstrip("-._ ")
    return text


def _curl_get(url: str, timeout: int = 25) -> str:
    proc = subprocess.run(
        ["curl", "-sL", "--fail", "--max-time", str(timeout), url],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"curl failed ({proc.returncode}) for {url}: {proc.stderr.strip()}")
    return proc.stdout


def fetch_vanisource_index() -> dict[str, list[dict[str, str]]]:
    """Fetch all 66-77 prefixed lecture/conversation titles from Vanisource MediaWiki API."""
    by_date: dict[str, list[dict[str, str]]] = {}
    for yr in range(66, 78):
        prefix = f"{yr:02d}"
        apcontinue = None
        while True:
            params = {
                "action": "query",
                "list": "allpages",
                "aplimit": "500",
                "apprefix": prefix,
                "format": "json",
            }
            if apcontinue:
                params["apcontinue"] = apcontinue
            url = f"{VANISOURCE_API}?{urllib.parse.urlencode(params)}"
            data = json.loads(_curl_get(url, timeout=30))
            pages = data.get("query", {}).get("allpages", [])
            for p in pages:
                title = p.get("title", "")
                m = re.match(r"^(6[6-9]|7[0-7])(\d{2})(\d{2})\s*-\s*(.+)$", title)
                if not m:
                    continue
                date_str = f"19{m.group(1)}-{m.group(2)}-{m.group(3)}"
                rest = m.group(4).strip()
                by_date.setdefault(date_str, []).append({"raw": title, "rest": rest})
            cont = data.get("continue", {}).get("apcontinue")
            if not cont:
                break
            apcontinue = cont
            time.sleep(0.1)
    return by_date


def fetch_idt_english_index() -> dict[str, list[str]]:
    """Fetch all 3,900 English Prabhupada filenames from IDT Month_wise folders."""
    by_date: dict[str, list[str]] = {}
    for month in IDT_MONTHS:
        url = (
            f"{IDT_BASE}/index.php?q=p&p="
            f"%2F01_-_Srila_Prabhupada%2F01_-_Lectures%2F01_-_English%2F02_-_Month_wise%2F{month}"
        )
        text = _curl_get(url, timeout=30)
        for line in text.splitlines():
            raw = line.strip()
            if not raw:
                continue
            fn = urllib.parse.unquote(raw.split("/")[-1])
            dm = re.search(r"(19(?:6[6-9]|7[0-7])-\d{2}-\d{2})", fn)
            if dm:
                by_date.setdefault(dm.group(1), []).append(fn)
        time.sleep(0.1)
    return by_date


def load_or_build_prabhupada_cache(cache_path: Path, refresh: bool = False) -> dict[str, Any]:
    if cache_path.exists() and not refresh:
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f)
    print("Building Prabhupada verse/topic cache from Vanisource + IDT (one-time, ~15s)...", flush=True)
    vani = fetch_vanisource_index()
    idt = fetch_idt_english_index()
    cache = {"vanisource": vani, "idt": idt}
    atomic_write_json(cache_path, cache)
    return cache


def parse_verse_tag(text: str) -> tuple[str, str, str] | None:
    """
    Extract (category, subcat, zero_padded_tag) from a string containing BG/SB/CC/NOD/ISO/NOI.
    Returns e.g. ('01_Bhagavad_Gita', 'Ch_02', 'BG-02.51').
    """
    # Bhagavad-gita: BG 2.51, BG 02-51, Bg-03-27, Bhagavad-gita 18.66
    m = re.search(
        r"(?:Bhagavad[- ]g[iī]t[aā]|BG|Bg)\s*[-_,:]?\s*(\d{1,2})\s*[.:-]\s*(\d{1,3}(?:-\d{1,3})?)",
        text,
        re.I,
    )
    if m:
        ch = int(m.group(1))
        if 1 <= ch <= 18:
            vs = m.group(2)
            parts = vs.split("-")
            v_pad = f"{int(parts[0]):02d}" + (f"-{int(parts[1]):02d}" if len(parts) > 1 else "")
            return ("01_Bhagavad_Gita", f"Ch_{ch:02d}", f"BG-{ch:02d}.{v_pad}")

    # Srimad-Bhagavatam: SB 1.16.4, SB 03-26-23-24, Srimad-Bhagavatam 1.7.5
    m = re.search(
        r"(?:[SŚ]r[iī]mad[- ]Bh[aā]gavatam|SB|Sb)\s*[-_,:]?\s*(\d{1,2})\s*[.:-]\s*(\d{1,2})\s*[.:-]\s*(\d{1,3}(?:-\d{1,3})?)",
        text,
        re.I,
    )
    if m:
        canto, ch = int(m.group(1)), int(m.group(2))
        if 1 <= canto <= 12:
            parts = m.group(3).split("-")
            v_pad = f"{int(parts[0]):02d}" + (f"-{int(parts[1]):02d}" if len(parts) > 1 else "")
            return ("02_Srimad_Bhagavatam", f"Canto_{canto:02d}", f"SB-{canto:02d}.{ch:02d}.{v_pad}")

    # Caitanya-caritamrta: CC Madhya 20.385-395, Cc_M_21-001, CC Adi 1.1
    m = re.search(
        r"(?:Caitanya[- ]carit[aā]m[rṛ]ta|CC|Cc)\s*[-_,:]?\s*(Adi|[ĀA]di|Madhya|Antya|A|M|An)\s*[-_,:.]?\s*(\d{1,2})\s*[.:-]\s*(\d{1,3}(?:-\d{1,3})?)",
        text,
        re.I,
    )
    if m:
        lila_raw = m.group(1).lower()
        if lila_raw in ("adi", "ādi", "a"):
            lila_dir, lila_tag = "1_Adi", "1-Adi"
        elif lila_raw in ("madhya", "m"):
            lila_dir, lila_tag = "2_Madhya", "2-Madhya"
        else:
            lila_dir, lila_tag = "3_Antya", "3-Antya"
        ch = int(m.group(2))
        parts = m.group(3).split("-")
        v_pad = f"{int(parts[0]):03d}" + (f"-{int(parts[1]):03d}" if len(parts) > 1 else "")
        return ("03_Caitanya_Caritamrta", lila_dir, f"CC-{lila_tag}-{ch:02d}.{v_pad}")

    # Nectar of Devotion / Isopanisad / Nectar of Instruction / Brahma-samhita
    m = re.search(r"(?:Nectar of Devotion|NOD)\s*[-_,:]?\s*(?:Pg|Ch|Chapter)?\s*[-_.]?\s*(\d{1,3})", text, re.I)
    if m:
        return ("04_Other_Scriptures", "Nectar_of_Devotion", f"NOD-{int(m.group(1)):02d}")

    m = re.search(r"(?:[IĪ][sś]opani[sṣ]ad|ISO|Iso)\s*[-_,:]?\s*(?:Mantra\s*)?(\d{1,2})", text, re.I)
    if m:
        return ("04_Other_Scriptures", "Sri_Isopanisad", f"ISO-{int(m.group(1)):02d}")

    m = re.search(r"(?:Nectar of Instruction|NOI)\s*[-_,:]?\s*(\d{1,2})", text, re.I)
    if m:
        return ("04_Other_Scriptures", "Nectar_of_Instruction", f"NOI-{int(m.group(1)):02d}")

    m = re.search(r"(?:Brahma[- ]sa[mṁ]hit[aā]|BS)\s*[-_,:]?\s*(\d{1,2}(?:[.:-]\d{1,2})?)", text, re.I)
    if m:
        return ("04_Other_Scriptures", "Brahma_Samhita", f"BS-{m.group(1)}")

    return None


def _city_norm(city: str) -> str:
    return re.sub(r"[^a-z]", "", city.lower())


def _extract_idt_title(idt_fn: str) -> str:
    # e.g. BG_03-31_LA_1969-01-01_Servant_of_God_or_Dog.mp3 -> Servant-of-God-or-Dog
    stem = Path(idt_fn).stem
    m = re.search(r"19(?:6[6-9]|7[0-7])-\d{2}-\d{2}[_-]+(.+)$", stem)
    if not m:
        return ""
    tail = m.group(1)
    # Ignore if tail is just a city or duplicate code like SB-LOS_ANGELES
    if re.fullmatch(r"(?:BG|SB|CC)?[-_ ]?[A-Z_]+", tail):
        return ""
    return slug_clean(tail.replace("_", "-"), max_len=55)


def resolve_prabhupada_yandex(
    filename: str,
    cache: dict[str, Any],
) -> dict[str, str]:
    """Resolve category, subcategory, date, tag, title, city for a Yandex SP Daily file."""
    stem = Path(filename).stem
    m = re.match(r"^(6[6-9]|7[0-7])(\d{2})(\d{2})([A-Z0-9]{2})-(.+)$", stem, re.I)
    if not m:
        return {
            "category": "07_General_Lectures_&_Festivals",
            "subcategory": "",
            "date": "unknown",
            "tag": "LECT",
            "city": "",
            "title": slug_clean(stem),
        }

    yy, mm, dd, code, raw_city = m.group(1), m.group(2), m.group(3), m.group(4).upper(), m.group(5)
    date_str = f"19{yy}-{mm}-{dd}"

    # Check if filename itself carries language suffix like JAIPUR_Hindi or MAYAPUR_Bengali
    lang_tag = ""
    if re.search(r"hindi", raw_city, re.I):
        lang_tag = "Hindi"
    elif re.search(r"bengali", raw_city, re.I):
        lang_tag = "Bengali"

    city_clean = re.sub(r"[-_]*(?:Hindi|Bengali|English|update).*$", "", raw_city, flags=re.I).strip("-_ ")
    city_slug = slug_clean(city_clean.title(), max_len=30)
    city_key = _city_norm(city_clean)

    # Search Vanisource + IDT candidates for this date
    vani_cands = cache.get("vanisource", {}).get(date_str, [])
    idt_cands = cache.get("idt", {}).get(date_str, [])

    parsed_verse: tuple[str, str, str] | None = None
    extra_title = ""

    # Match Vanisource entry matching code + city
    want_prefix = {"BG": "BG", "SB": "SB", "CC": "CC", "ND": "NOD", "BS": "BS", "IS": "ISO", "NO": "NOI"}.get(code)
    if want_prefix:
        for vc in vani_cands:
            rest = vc["rest"]
            pv = parse_verse_tag(rest)
            if pv and pv[2].startswith(want_prefix):
                if not city_key or city_key[:4] in _city_norm(rest):
                    parsed_verse = pv
                    break
        if not parsed_verse:
            for vc in vani_cands:
                pv = parse_verse_tag(vc["rest"])
                if pv and pv[2].startswith(want_prefix):
                    parsed_verse = pv
                    break

    # Match IDT filename for verse (fallback) and human-readable lecture title
    for ic in idt_cands:
        pv = parse_verse_tag(ic)
        if want_prefix and pv and pv[2].startswith(want_prefix):
            if not parsed_verse:
                parsed_verse = pv
            t = _extract_idt_title(ic)
            if t and not extra_title:
                extra_title = t
        elif not want_prefix and code in ("MW", "R1", "R2", "R3", "LE"):
            if (code == "MW" and ("MW" in ic or "Walk" in ic)) or (code.startswith("R") and ("RC" in ic or "Conv" in ic)) or code == "LE":
                t = _extract_idt_title(ic)
                if t and not extra_title:
                    extra_title = t

    if parsed_verse:
        category, subcat, tag = parsed_verse
    elif code == "BG":
        category, subcat, tag = "01_Bhagavad_Gita", "Ch_00_General", "BG-00"
    elif code == "SB":
        category, subcat, tag = "02_Srimad_Bhagavatam", "Canto_00_General", "SB-00"
    elif code == "CC":
        category, subcat, tag = "03_Caitanya_Caritamrta", "0_General", "CC-0"
    elif code == "ND":
        category, subcat, tag = "04_Other_Scriptures", "Nectar_of_Devotion", "NOD"
    elif code == "BS":
        category, subcat, tag = "04_Other_Scriptures", "Brahma_Samhita", "BS"
    elif code == "IS":
        category, subcat, tag = "04_Other_Scriptures", "Sri_Isopanisad", "ISO"
    elif code == "NO":
        category, subcat, tag = "04_Other_Scriptures", "Nectar_of_Instruction", "NOI"
    elif code == "MW":
        category, subcat, tag = "05_Morning_Walks", "", "MW"
    elif code in ("R1", "R2", "R3", "R4", "R5", "CV", "GC"):
        category, subcat, tag = "06_Room_Conversations", "", f"CONV-{code}" if code.startswith("R") else "CONV"
    elif code == "BJ":
        category, subcat, tag = "09_Bhajans_&_Japa", "Bhajans", "BHAJAN"
    else:
        category, subcat, tag = "07_General_Lectures_&_Festivals", "", ARCHIVE_CODE_LABELS.get(code, code)

    if lang_tag and category == "07_General_Lectures_&_Festivals":
        category = "08_Hindi_&_Bengali_Lectures"
        subcat = lang_tag

    title_parts = [p for p in (city_slug, lang_tag, extra_title) if p]
    return {
        "category": category,
        "subcategory": subcat,
        "date": date_str,
        "tag": tag,
        "city": city_slug,
        "title": "_".join(title_parts) if title_parts else tag,
    }


def resolve_local_nod_lecture(filename: str) -> dict[str, str]:
    """Parse curated NOD lectures like '1055 NOD 01 VRN 1972-10-20 The Complete Science of Bhakti-Yoga.mp3'."""
    stem = Path(filename).stem
    m = re.match(
        r"^(\d+)\s+NOD\s+(Pg-\d+|\d+|Lect)\s+([A-Z]+)\s+(\d{4}-\d{2}-\d{2})\s+(.+)$",
        stem,
        re.I,
    )
    if m:
        seq, kind, city_code, date_str, rest_title = (
            m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        )
        if kind.lower().startswith("pg-"):
            tag = f"NOD-{kind.split('-')[1].zfill(2)}"
        elif kind.isdigit():
            tag = f"NOD-{int(kind):02d}"
        else:
            tag = "NOD-Lect"
        city_map = {"VRN": "Vrndavan", "BOM": "Bombay", "CAL": "Calcutta", "LA": "Los-Angeles"}
        city_slug = city_map.get(city_code.upper(), city_code)
        title = slug_clean(f"{city_slug}_{seq}_{rest_title.replace('_', '-')}", max_len=75)
        return {
            "category": "04_Other_Scriptures",
            "subcategory": "Nectar_of_Devotion/Curated_Series",
            "date": date_str,
            "tag": tag,
            "city": city_slug,
            "title": title,
        }

    dm = re.search(r"(\d{4}-\d{2}-\d{2})", stem)
    date_str = dm.group(1) if dm else "undated"
    return {
        "category": "04_Other_Scriptures",
        "subcategory": "Nectar_of_Devotion/Curated_Series",
        "date": date_str,
        "tag": "NOD",
        "city": "",
        "title": slug_clean(stem.replace("_", "-"), max_len=75),
    }


def resolve_prabhupada_idt_extra(rel_path: str) -> dict[str, str]:
    fn = Path(rel_path).name
    stem = Path(rel_path).stem
    dm = re.search(r"(19(?:6[6-9]|7[0-7])-\d{2}-\d{2})", stem)
    date_str = dm.group(1) if dm else "undated"

    if "/02_-_Bengali/" in rel_path:
        return {"category": "08_Hindi_&_Bengali_Lectures", "subcategory": "Bengali", "date": date_str, "tag": "LECT-Bengali", "city": "", "title": slug_clean(stem.replace("_", "-"))}
    if "/03_-_Hindi/" in rel_path:
        return {"category": "08_Hindi_&_Bengali_Lectures", "subcategory": "Hindi", "date": date_str, "tag": "LECT-Hindi", "city": "", "title": slug_clean(stem.replace("_", "-"))}
    if "/03_-_Japa/" in rel_path:
        return {"category": "09_Bhajans_&_Japa", "subcategory": "Japa", "date": date_str, "tag": "JAPA", "city": "", "title": slug_clean(stem.replace("_", "-"))}
    return {"category": "09_Bhajans_&_Japa", "subcategory": "Bhajans", "date": date_str, "tag": "BHAJAN", "city": "", "title": slug_clean(stem.replace("_", "-"))}


def resolve_jayapataka_swami(rel_path: str) -> dict[str, str]:
    fn = Path(rel_path).name
    stem = Path(rel_path).stem
    # Strip trailing __slug_sc12345 or __slug_ytXYZ from jps-arch filenames
    display = re.sub(r"__[^_]+_(?:sc\d+|yt[A-Za-z0-9_-]+)$", "", stem)

    # Extract date: YYYYMMDD or YYYY-MM-DD or DD-MM-YY
    date_str = "undated"
    m_ymd = re.match(r"^(\d{4})(\d{2})(\d{2})\s+(.+)$", display)
    if m_ymd:
        date_str = f"{m_ymd.group(1)}-{m_ymd.group(2)}-{m_ymd.group(3)}"
        display = m_ymd.group(4).strip()
    else:
        m_iso = re.search(r"((?:19|20)\d{2}-\d{2}-\d{2})", display)
        if m_iso:
            date_str = m_iso.group(1)

    pv = parse_verse_tag(display)
    if pv:
        category, subcat, tag = pv
    elif "/Bengali_Lectures/" in rel_path or "bengali" in display.lower():
        category, subcat, tag = "07_Bengali_&_Hindi_Classes", "Bengali", "LECT-Bengali"
    elif "/Hindi_Lectures/" in rel_path or "hindi" in display.lower():
        category, subcat, tag = "07_Bengali_&_Hindi_Classes", "Hindi", "LECT-Hindi"
    elif "/Bhajans/" in rel_path or "bhajan" in display.lower() or "kirtan" in display.lower():
        category, subcat, tag = "08_Bhajans", "", "BHAJAN"
    elif re.search(r"dar[sś]an|meeting|disciple", display, re.I):
        category, subcat, tag = "05_Darshans_&_Meetings", "", "DARSHAN"
    elif re.search(r"seminar|festival|vyasa|gaura|janmashtami|radhastami|ekadasi|parikrama|bhisma|gopastami|nityananda|caitanya", display, re.I):
        category, subcat, tag = "04_Seminars_&_Festivals", "", "FEST"
    else:
        category, subcat, tag = "06_General_Classes", "", "LECT"

    return {
        "category": category,
        "subcategory": subcat,
        "date": date_str,
        "tag": tag,
        "city": "",
        "title": slug_clean(display.replace("_", "-"), max_len=70),
    }
