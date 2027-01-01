"""Standalone Option B (thematic folders + date-first files) archive organizer & offline UI builder."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .metadata import (
    load_or_build_prabhupada_cache,
    resolve_jayapataka_swami,
    resolve_local_nod_lecture,
    resolve_prabhupada_idt_extra,
    resolve_prabhupada_yandex,
)
from .progress import render_bar, supports_color
from .state import ArchiveState, fmt_bytes

SPEAKER_DIR = {
    "Srila Prabhupada": "01_Srila_Prabhupada",
    "Jayapataka Swami": "02_Jayapataka_Swami",
}

SPEAKER_FILTER_MAP = {
    "all": None,
    "prabhupada": "Srila Prabhupada",
    "jps": "Jayapataka Swami",
}


def build_id3_tags(speaker: str, meta: dict[str, str]) -> dict[str, str]:
    """Build clean human-readable ID3v2.3 metadata (title, album [book + chapter], date, artist)."""
    cat = meta["category"]
    sub = meta["subcategory"]
    tag = meta["tag"]
    date_str = meta["date"]

    # Album = Book + Chapter (or thematic group)
    if cat == "01_Bhagavad_Gita":
        album = "Bhagavad-gita General" if sub == "Ch_00_General" else f"Bhagavad-gita {sub.replace('_', ' ')}"
        genre = "Bhagavad-gita"
    elif cat == "02_Srimad_Bhagavatam":
        m_sb = re.match(r"SB-(\d{2})\.(\d{2})", tag)
        if m_sb:
            album = f"Srimad-Bhagavatam Canto {m_sb.group(1)} Ch. {m_sb.group(2)}"
        elif sub == "Canto_00_General":
            album = "Srimad-Bhagavatam General"
        else:
            album = f"Srimad-Bhagavatam {sub.replace('_', ' ')}"
        genre = "Srimad-Bhagavatam"
    elif cat == "03_Caitanya_Caritamrta":
        m_cc = re.match(r"CC-\d-([A-Za-z]+)-(\d{2})", tag)
        if m_cc:
            album = f"Caitanya-caritamrta {m_cc.group(1)} Ch. {m_cc.group(2)}"
        elif sub == "0_General":
            album = "Caitanya-caritamrta General"
        else:
            album = f"Caitanya-caritamrta {sub.split('_', 1)[-1]}"
        genre = "Caitanya-caritamrta"
    elif cat == "04_Other_Scriptures":
        if "Curated_Series" in sub:
            album = "Nectar of Devotion (Curated Series)"
        else:
            album = sub.replace("_", " ").replace("/", " - ") if sub else "Other Scriptures"
        genre = "Vedic Scripture"
    elif cat == "05_Morning_Walks":
        album = "Morning Walks"
        genre = "Morning Walk"
    elif cat == "06_Room_Conversations":
        album = "Room Conversations"
        genre = "Room Conversation"
    elif cat == "09_Bhajans_&_Japa":
        album = sub if sub else "Bhajans & Japa"
        genre = "Japa" if sub == "Japa" else "Bhajan / Kirtan"
    elif cat == "08_Bhajans":
        album = "Bhajans & Kirtans"
        genre = "Bhajan / Kirtan"
    else:
        album = cat.split("_", 1)[-1].replace("_", " ")
        if sub:
            album = f"{sub} ({album})" if "Lectures" in album else f"{album} - {sub}"
        genre = "Vedic Lecture"

    # Clean human-readable title
    raw_title = meta["title"].replace("-", " ").replace("_", " ")
    raw_title = re.sub(rf"^{re.escape(date_str)}\s*", "", raw_title).strip()
    raw_title = re.sub(r"\s{2,}", " ", raw_title)

    parts = []
    if date_str and date_str != "undated":
        parts.append(date_str)
    if tag:
        parts.append(tag)
    if raw_title and raw_title != tag:
        parts.append(f"— {raw_title}")
    title = " ".join(parts).strip()

    tags = {
        "artist": speaker,
        "album_artist": speaker,
        "album": album,
        "title": title,
        "genre": genre,
    }
    if date_str and date_str != "undated":
        tags["date"] = date_str
    return tags


def _write_or_place_file(
    src: Path,
    dst: Path,
    mode: str,
    tag_id3: bool,
    tags: dict[str, str],
) -> bool:
    """Place file at dst (copy/hardlink/move) and optionally write ID3v2.3 tags in a single pass. Returns True if newly written."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_size = src.stat().st_size

    if dst.exists() and dst.stat().st_size > 0:
        if not tag_id3 and dst.stat().st_size == src_size:
            return False
        if tag_id3 and abs(dst.stat().st_size - src_size) < 262144:
            return False
        dst.unlink()

    if mode == "hardlink":
        try:
            os.link(src, dst)
            return True
        except OSError as exc:
            raise RuntimeError(
                f"Hardlink failed ({exc}). Use --mode copy when destination is on another drive/filesystem."
            ) from exc

    if tag_id3:
        tmp = dst.with_name(dst.stem + ".tagtmp.mp3")
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(src),
            "-c", "copy",
            "-map", "0",
            "-id3v2_version", "3",
        ]
        for k, v in tags.items():
            cmd.extend(["-metadata", f"{k}={v}"])
        cmd.append(str(tmp))
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, dst)
            if mode == "move":
                src.unlink(missing_ok=True)
            return True
        tmp.unlink(missing_ok=True)
        print(f"[WARN] ffmpeg tag failed for {src.name}: {proc.stderr.strip()}", flush=True)

    if mode == "copy":
        tmp = dst.with_name(dst.name + ".tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return True
    if mode == "move":
        shutil.move(str(src), str(dst))
        return True
    raise ValueError(f"Unsupported mode: {mode}")


def _write_m3u8(playlist_path: Path, dest_root: Path, entries: list[dict[str, Any]]) -> None:
    playlist_path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["#EXTM3U"]
    for e in entries:
        audio_abs = dest_root / e["organized_path"]
        rel = os.path.relpath(audio_abs, playlist_path.parent).replace(os.sep, "/")
        label = f"{e['speaker']} - {e['date']} {e['tag']} {e['title']}".strip()
        lines.append(f"#EXTINF:-1,{label}")
        lines.append(rel)
    with open(playlist_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _build_index_html(dest_root: Path, entries: list[dict[str, Any]], speaker_scope: str) -> None:
    rows = []
    for e in entries:
        sp_code = "SP" if e["speaker"] == "Srila Prabhupada" else "JPS"
        cat_label = e["category"].split("_", 1)[-1].replace("_", " ")
        sub_label = e["subcategory"].replace("_", " ")
        rows.append([
            sp_code,
            cat_label,
            sub_label,
            e["date"],
            e["tag"],
            e["title"].replace("-", " "),
            e["organized_path"].replace(os.sep, "/"),
            fmt_bytes(e["size_bytes"]),
        ])

    data_json = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    total_bytes = sum(e["size_bytes"] for e in entries)
    sp_count = sum(1 for e in entries if e["speaker"] == "Srila Prabhupada")
    jps_count = len(entries) - sp_count

    if speaker_scope == "prabhupada":
        heading = "Srila Prabhupada — Complete Audio Archive"
        stats_line = f"Total: {len(entries):,} files ({fmt_bytes(total_bytes)}) — Offline Portable Archive"
    elif speaker_scope == "jps":
        heading = "His Holiness Jayapataka Swami — Complete Audio Archive"
        stats_line = f"Total: {len(entries):,} files ({fmt_bytes(total_bytes)}) — Offline Portable Archive"
    else:
        heading = "Audio Archive — Srila Prabhupada &amp; Jayapataka Swami"
        stats_line = f"Total: {len(entries):,} files ({fmt_bytes(total_bytes)}) — Srila Prabhupada: {sp_count:,} | Jayapataka Swami: {jps_count:,}"

    is_single = speaker_scope in ("prabhupada", "jps")
    speaker_select_html = "" if is_single else """
  <select id="speaker">
    <option value="">All Speakers</option>
    <option value="SP">Srila Prabhupada</option>
    <option value="JPS">Jayapataka Swami</option>
  </select>"""
    speaker_th_html = "" if is_single else "<th>Speaker</th>"
    speaker_td_js = "" if is_single else '<td><span class="badge ${r[0] === \'SP\' ? \'sp\' : \'jps\'}">${r[0]}</span></td>'
    storage_key = f"all_audio_last_{speaker_scope}"
    heard_storage_key = f"all_audio_heard_{speaker_scope}"

    seed_heard: dict[str, Any] = {}
    heard_json_path = dest_root / "heard_log.json"
    if heard_json_path.exists():
        try:
            with open(heard_json_path, "r", encoding="utf-8") as hf:
                raw_h = json.load(hf)
            if isinstance(raw_h, dict):
                seed_heard = raw_h.get("items", raw_h)
        except Exception:
            seed_heard = {}
    seed_heard_json = json.dumps(seed_heard, ensure_ascii=False).replace("</", "<\\/")

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{heading}</title>
<style>
  :root {{ --bg:#0f1419; --card:#171f27; --border:#27323f; --text:#e8eef4; --muted:#95a5b5; --accent:#f59e0b; --accent2:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); padding-bottom:110px; }}
  header {{ padding:18px 22px; background:var(--card); border-bottom:1px solid var(--border); }}
  h1 {{ margin:0 0 6px; font-size:1.25rem; }}
  .stats {{ color:var(--muted); font-size:0.88rem; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:10px; padding:14px 22px; background:#131a21; border-bottom:1px solid var(--border); position:sticky; top:0; z-index:10; }}
  input, select, button {{ background:#0d1217; color:var(--text); border:1px solid var(--border); border-radius:6px; padding:8px 10px; font-size:0.9rem; }}
  input[type=search] {{ flex:1; min-width:230px; }}
  button {{ cursor:pointer; background:#1e2936; }}
  button:hover {{ border-color:var(--accent); }}
  button.primary {{ background:var(--accent); color:#111; border-color:var(--accent); font-weight:600; }}
  .wrap {{ max-width:1300px; margin:0 auto; padding:12px 22px; }}
  .meta-bar {{ display:flex; justify-content:space-between; align-items:center; color:var(--muted); font-size:0.86rem; margin-bottom:10px; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.88rem; }}
  th, td {{ text-align:left; padding:9px 8px; border-bottom:1px solid var(--border); vertical-align:middle; }}
  th {{ color:var(--muted); font-weight:600; }}
  th.sortable {{ cursor:pointer; user-select:none; }}
  th.sortable:hover {{ color:var(--accent); }}
  th.active-sort {{ color:var(--accent); }}
  tr:hover {{ background:#18212b; }}
  tr.playing {{ background:#222c38; }}
  tr.heard-row td:nth-child(4) {{ color:#c8d3de; }}
  .heard-cell {{ white-space:nowrap; }}
  .heard-cell label {{ display:inline-flex; align-items:center; gap:5px; cursor:pointer; font-size:0.8rem; color:var(--muted); }}
  .heard-cell input[type=checkbox] {{ width:16px; height:16px; accent-color:#22c55e; cursor:pointer; padding:0; }}
  .heard-date {{ color:#4ade80; font-family:ui-monospace,monospace; font-size:0.78rem; }}
  .badge {{ display:inline-block; padding:2px 7px; border-radius:4px; font-size:0.75rem; font-weight:600; }}
  .sp {{ background:#3b2b10; color:#fbbf24; }}
  .jps {{ background:#122b3d; color:#38bdf8; }}
  .tag {{ font-family:ui-monospace,monospace; color:var(--accent2); font-size:0.82rem; }}
  .actions {{ white-space:nowrap; display:flex; gap:6px; }}
  a.dir {{ color:var(--muted); text-decoration:none; font-size:0.8rem; border:1px solid var(--border); padding:4px 7px; border-radius:4px; }}
  a.dir:hover {{ color:var(--text); border-color:var(--accent2); }}
  .player {{ position:fixed; left:0; right:0; bottom:0; background:#141b22; border-top:2px solid var(--accent); padding:10px 22px; display:flex; flex-wrap:wrap; align-items:center; gap:12px; z-index:20; }}
  .now-title {{ font-size:0.9rem; font-weight:600; max-width:420px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
  audio {{ flex:1; min-width:260px; height:36px; }}
  .more {{ margin:16px auto; display:block; padding:10px 20px; }}
</style>
</head>
<body>
<header>
  <h1>{heading}</h1>
  <div class="stats">{stats_line}</div>
</header>
<div class="controls">
  <input id="q" type="search" placeholder="Search verse (BG-02.51, SB-01.07), year (1969), city (Mayapur), or title...">{speaker_select_html}
  <select id="category"><option value="">All Categories</option></select>
  <select id="subcat" style="display:none;"><option value="">All</option></select>
  <select id="subch" style="display:none;"><option value="">All Chapters</option></select>
  <select id="year"><option value="">All Years</option></select>
  <select id="heardFilter">
    <option value="">All (Heard &amp; Unheard)</option>
    <option value="unheard">Unheard only</option>
    <option value="heard">Heard / Read only</option>
  </select>
  <select id="sort">
    <option value="date_asc">Sort: Date (Oldest first)</option>
    <option value="date_desc">Sort: Date (Newest first)</option>
    <option value="tag_asc">Sort: Verse / Tag (Ascending)</option>
    <option value="tag_desc">Sort: Verse / Tag (Descending)</option>
  </select>
  <button class="primary" id="playAllBtn">Play Filtered Queue</button>
</div>
<div class="wrap">
  <div class="meta-bar">
    <span id="count"></span>
    <span style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
      <span id="heardStats"></span>
      <button id="exportLogBtn" title="Download heard_log.json to save inside this folder">Export heard_log.json</button>
      <button id="importLogBtn" title="Load/merge an existing heard_log.json from this folder">Import Log</button>
      <input id="importFile" type="file" accept=".json" style="display:none;">
    </span>
  </div>
  <table>
    <thead><tr>{speaker_th_html}<th id="thDate" class="sortable">Date</th><th id="thTag" class="sortable">Verse / Tag</th><th>Category</th><th>Title / City</th><th>Size</th><th>Read / Heard</th><th>Actions</th></tr></thead>
    <tbody id="tbody"></tbody>
  </table>
  <button class="more" id="moreBtn" style="display:none;">Load 150 More</button>
</div>
<div class="player">
  <button id="prevBtn">&#9664;&#9664;</button>
  <button id="nextBtn">&#9654;&#9654;</button>
  <div class="now-title" id="nowTitle">Select a lecture to play</div>
  <audio id="aud" controls preload="metadata"></audio>
  <select id="speed">
    <option value="1">1.0x</option>
    <option value="1.25">1.25x</option>
    <option value="1.5">1.5x</option>
    <option value="1.75">1.75x</option>
    <option value="2">2.0x</option>
  </select>
</div>
<script>
const ARCHIVE_DATA = {data_json};
const SEED_HEARD = {seed_heard_json};
const qEl = document.getElementById('q');
const spEl = document.getElementById('speaker');
const catEl = document.getElementById('category');
const subcatEl = document.getElementById('subcat');
const subchEl = document.getElementById('subch');
const yrEl = document.getElementById('year');
const heardFilterEl = document.getElementById('heardFilter');
const sortEl = document.getElementById('sort');
const thDate = document.getElementById('thDate');
const thTag = document.getElementById('thTag');
const tbody = document.getElementById('tbody');
const countEl = document.getElementById('count');
const heardStatsEl = document.getElementById('heardStats');
const moreBtn = document.getElementById('moreBtn');
const aud = document.getElementById('aud');
const nowTitle = document.getElementById('nowTitle');
const speedEl = document.getElementById('speed');

let heardMap = {{ ...SEED_HEARD }};
try {{
  const saved = JSON.parse(localStorage.getItem('{heard_storage_key}') || '{{}}');
  if (saved && typeof saved === 'object') heardMap = {{ ...heardMap, ...saved }};
}} catch (e) {{}}

function saveHeardMap() {{
  try {{ localStorage.setItem('{heard_storage_key}', JSON.stringify(heardMap)); }} catch (e) {{}}
}}

function todayStr() {{
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${{y}}-${{m}}-${{day}}`;
}}

function setHeard(relPath, isHeard, mode) {{
  if (isHeard) {{
    heardMap[relPath] = {{ date: todayStr(), mode: mode || 'manual' }};
  }} else {{
    delete heardMap[relPath];
  }}
  saveHeardMap();
  updateHeardStats();
}}

function updateHeardStats() {{
  const done = ARCHIVE_DATA.reduce((acc, r) => acc + (heardMap[r[6]] ? 1 : 0), 0);
  heardStatsEl.textContent = `Heard: ${{done.toLocaleString()}} / ${{ARCHIVE_DATA.length.toLocaleString()}}`;
}}

const SASTRA_CATS = new Set(['Bhagavad Gita', 'Srimad Bhagavatam', 'Caitanya Caritamrta']);
const cats = [...new Set(ARCHIVE_DATA.map(r => r[1]))].sort();
cats.forEach(c => {{ const o = document.createElement('option'); o.value = c; o.textContent = c; catEl.appendChild(o); }});
const yrs = [...new Set(ARCHIVE_DATA.map(r => r[3].slice(0,4)).filter(y => /^\\d{{4}}$/.test(y)))].sort();
yrs.forEach(y => {{ const o = document.createElement('option'); o.value = y; o.textContent = y; yrEl.appendChild(o); }});

let filtered = ARCHIVE_DATA;
let shown = 150;
let queue = [];
let qIdx = -1;
let currentPlayingPath = '';

function encodePath(p) {{
  return './' + p.split('/').map(encodeURIComponent).join('/');
}}

function cmpNatural(a, b) {{
  const ta = String(a).match(/\\d+|\\D+/g) || [];
  const tb = String(b).match(/\\d+|\\D+/g) || [];
  const len = Math.min(ta.length, tb.length);
  for (let i = 0; i < len; i++) {{
    const x = ta[i], y = tb[i];
    if (x === y) continue;
    const nx = /^\\d+$/.test(x), ny = /^\\d+$/.test(y);
    if (nx && ny) return parseInt(x, 10) - parseInt(y, 10);
    return x.localeCompare(y);
  }}
  return ta.length - tb.length;
}}

function extractSastraChapter(row) {{
  const cat = row[1], tag = row[4];
  if (cat === 'Srimad Bhagavatam') {{
    const m = tag.match(/^SB-\\d+\\.(\\d+)/);
    return m ? 'Ch ' + m[1].padStart(2, '0') : '';
  }}
  if (cat === 'Caitanya Caritamrta') {{
    const m = tag.match(/^CC-\\d+-[A-Za-z]+-(\\d+)/);
    return m ? 'Ch ' + m[1].padStart(2, '0') : '';
  }}
  return '';
}}

function refreshSubFilters() {{
  const cat = catEl.value;
  const sp = spEl ? spEl.value : '';
  if (!SASTRA_CATS.has(cat)) {{
    subcatEl.style.display = 'none';
    subcatEl.value = '';
    subchEl.style.display = 'none';
    subchEl.value = '';
    return;
  }}
  const prevSub = subcatEl.value;
  const subs = [...new Set(ARCHIVE_DATA.filter(r => (!sp || r[0] === sp) && r[1] === cat && r[2]).map(r => r[2]))].sort(cmpNatural);
  const allLabel = cat === 'Bhagavad Gita' ? 'All Chapters' : (cat === 'Srimad Bhagavatam' ? 'All Cantos' : 'All Lilas');
  subcatEl.innerHTML = `<option value="">${{allLabel}}</option>`;
  subs.forEach(s => {{ const o = document.createElement('option'); o.value = s; o.textContent = s; subcatEl.appendChild(o); }});
  subcatEl.value = subs.includes(prevSub) ? prevSub : '';
  subcatEl.style.display = '';

  const curSub = subcatEl.value;
  if ((cat === 'Srimad Bhagavatam' || cat === 'Caitanya Caritamrta') && curSub && !curSub.includes('General')) {{
    const prevCh = subchEl.value;
    const chs = [...new Set(
      ARCHIVE_DATA.filter(r => (!sp || r[0] === sp) && r[1] === cat && r[2] === curSub)
        .map(extractSastraChapter)
        .filter(Boolean)
    )].sort(cmpNatural);
    if (chs.length > 0) {{
      subchEl.innerHTML = '<option value="">All Chapters</option>';
      chs.forEach(c => {{ const o = document.createElement('option'); o.value = c; o.textContent = c; subchEl.appendChild(o); }});
      subchEl.value = chs.includes(prevCh) ? prevCh : '';
      subchEl.style.display = '';
      return;
    }}
  }}
  subchEl.style.display = 'none';
  subchEl.value = '';
}}

function updateSortHeaders() {{
  const srt = sortEl.value;
  thDate.textContent = 'Date' + (srt === 'date_asc' ? ' ▲' : (srt === 'date_desc' ? ' ▼' : ''));
  thTag.textContent = 'Verse / Tag' + (srt === 'tag_asc' ? ' ▲' : (srt === 'tag_desc' ? ' ▼' : ''));
  thDate.className = 'sortable' + (srt.startsWith('date_') ? ' active-sort' : '');
  thTag.className = 'sortable' + (srt.startsWith('tag_') ? ' active-sort' : '');
}}

function applyFilter() {{
  const q = qEl.value.trim().toLowerCase();
  const sp = spEl ? spEl.value : '';
  const cat = catEl.value;
  const sub = subcatEl.style.display === 'none' ? '' : subcatEl.value;
  const sch = subchEl.style.display === 'none' ? '' : subchEl.value;
  const yr = yrEl.value;
  const hf = heardFilterEl.value;
  const srt = sortEl.value;

  filtered = ARCHIVE_DATA.filter(r => {{
    if (sp && r[0] !== sp) return false;
    if (cat && r[1] !== cat) return false;
    if (sub && r[2] !== sub) return false;
    if (sch && extractSastraChapter(r) !== sch) return false;
    if (yr && !r[3].startsWith(yr)) return false;
    const isH = Boolean(heardMap[r[6]]);
    if (hf === 'heard' && !isH) return false;
    if (hf === 'unheard' && isH) return false;
    if (q) {{
      const hay = (r[1]+' '+r[2]+' '+r[3]+' '+r[4]+' '+r[5]+' '+r[6]).toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  filtered = [...filtered].sort((a, b) => {{
    if (srt === 'date_asc') return a[3].localeCompare(b[3]) || cmpNatural(a[4], b[4]);
    if (srt === 'date_desc') return b[3].localeCompare(a[3]) || cmpNatural(a[4], b[4]);
    if (srt === 'tag_asc') return cmpNatural(a[4], b[4]) || a[3].localeCompare(b[3]);
    return cmpNatural(b[4], a[4]) || a[3].localeCompare(b[3]);
  }});

  updateSortHeaders();
  shown = 150;
  render();
}}

function playRow(row, inQueueIdx) {{
  qIdx = inQueueIdx;
  currentPlayingPath = row[6];
  nowTitle.textContent = `${{row[0]}} | ${{row[3]}} | ${{row[4]}} — ${{row[5]}}`;
  aud.src = encodePath(row[6]);
  aud.playbackRate = parseFloat(speedEl.value);
  aud.play().catch(() => {{}});
  try {{ localStorage.setItem('{storage_key}', row[6]); }} catch (e) {{}}
  render();
}}

function render() {{
  const slice = filtered.slice(0, shown);
  countEl.textContent = `Showing ${{slice.length.toLocaleString()}} of ${{filtered.length.toLocaleString()}} matching lectures`;
  moreBtn.style.display = filtered.length > shown ? 'block' : 'none';

  const curRel = (qIdx >= 0 && queue[qIdx]) ? queue[qIdx][6] : '';
  tbody.innerHTML = '';
  for (let i = 0; i < slice.length; i++) {{
    const r = slice[i];
    const hInfo = heardMap[r[6]];
    const tr = document.createElement('tr');
    const cls = [];
    if (curRel && r[6] === curRel) cls.push('playing');
    if (hInfo) cls.push('heard-row');
    if (cls.length) tr.className = cls.join(' ');
    const folder = r[6].split('/').slice(0, -1).join('/');
    const hLabel = hInfo ? `<span class="heard-date">${{esc(hInfo.date)}}</span>` : '';
    tr.innerHTML = `
      {speaker_td_js}
      <td>${{esc(r[3])}}</td>
      <td class="tag">${{esc(r[4])}}</td>
      <td>${{esc(r[1])}}${{r[2] ? ' / ' + esc(r[2]) : ''}}</td>
      <td>${{esc(r[5])}}</td>
      <td>${{esc(r[7])}}</td>
      <td class="heard-cell"><label title="${{hInfo ? 'Marked ' + esc(hInfo.mode) + ' on ' + esc(hInfo.date) : 'Mark as heard'}}"><input type="checkbox" class="hchk" ${{hInfo ? 'checked' : ''}}>${{hLabel}}</label></td>
      <td class="actions">
        <button data-i="${{i}}">Play</button>
        <button data-copy="${{esc(r[6])}}">Copy Path</button>
        <a class="dir" href="${{encodePath(folder)}}/" target="_blank">Folder</a>
      </td>`;
    tr.querySelector('.hchk').onchange = (ev) => {{
      setHeard(r[6], ev.target.checked, 'manual');
      render();
    }};
    tr.querySelector('button[data-i]').onclick = () => {{
      queue = filtered;
      playRow(r, i);
    }};
    tr.querySelector('button[data-copy]').onclick = (ev) => {{
      navigator.clipboard?.writeText(r[6]).catch(() => {{}});
      ev.target.textContent = 'Copied';
      setTimeout(() => ev.target.textContent = 'Copy Path', 1000);
    }};
    tbody.appendChild(tr);
  }}
}}

function esc(s) {{
  return String(s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

qEl.oninput = applyFilter;
if (spEl) spEl.onchange = () => {{ refreshSubFilters(); applyFilter(); }};
catEl.onchange = () => {{ subcatEl.value = ''; subchEl.value = ''; refreshSubFilters(); applyFilter(); }};
subcatEl.onchange = () => {{ subchEl.value = ''; refreshSubFilters(); applyFilter(); }};
subchEl.onchange = applyFilter;
yrEl.onchange = applyFilter;
heardFilterEl.onchange = applyFilter;
sortEl.onchange = applyFilter;
thDate.onclick = () => {{
  sortEl.value = sortEl.value === 'date_asc' ? 'date_desc' : 'date_asc';
  applyFilter();
}};
thTag.onclick = () => {{
  sortEl.value = sortEl.value === 'tag_asc' ? 'tag_desc' : 'tag_asc';
  applyFilter();
}};
moreBtn.onclick = () => {{ shown += 150; render(); }};
speedEl.onchange = () => {{ aud.playbackRate = parseFloat(speedEl.value); }};
document.getElementById('exportLogBtn').onclick = () => {{
  const payload = JSON.stringify({{ exported_at: new Date().toISOString(), items: heardMap }}, null, 2);
  const blob = new Blob([payload], {{ type: 'application/json' }});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'heard_log.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}};
document.getElementById('importLogBtn').onclick = () => document.getElementById('importFile').click();
document.getElementById('importFile').onchange = (ev) => {{
  const file = ev.target.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {{
    try {{
      const parsed = JSON.parse(String(reader.result || '{{}}'));
      const incoming = (parsed && typeof parsed === 'object' && parsed.items) ? parsed.items : parsed;
      if (incoming && typeof incoming === 'object') {{
        heardMap = {{ ...heardMap, ...incoming }};
        saveHeardMap();
        updateHeardStats();
        applyFilter();
      }}
    }} catch (err) {{
      alert('Could not parse heard_log.json: ' + err);
    }}
  }};
  reader.readAsText(file);
  ev.target.value = '';
}};
document.getElementById('playAllBtn').onclick = () => {{
  if (!filtered.length) return;
  queue = filtered;
  playRow(queue[0], 0);
}};
document.getElementById('prevBtn').onclick = () => {{
  if (qIdx > 0) playRow(queue[qIdx - 1], qIdx - 1);
}};
document.getElementById('nextBtn').onclick = () => {{
  if (qIdx >= 0 && qIdx + 1 < queue.length) playRow(queue[qIdx + 1], qIdx + 1);
}};
aud.ontimeupdate = () => {{
  if (currentPlayingPath && aud.duration > 30 && (aud.currentTime / aud.duration) >= 0.97 && !heardMap[currentPlayingPath]) {{
    setHeard(currentPlayingPath, true, 'auto');
    render();
  }}
}};
aud.onended = () => {{
  if (currentPlayingPath && !heardMap[currentPlayingPath]) {{
    setHeard(currentPlayingPath, true, 'auto');
    render();
  }}
  if (qIdx >= 0 && qIdx + 1 < queue.length) playRow(queue[qIdx + 1], qIdx + 1);
}};

updateHeardStats();
refreshSubFilters();
applyFilter();
try {{
  const last = localStorage.getItem('{storage_key}');
  if (last) {{
    const idx = ARCHIVE_DATA.findIndex(r => r[6] === last);
    if (idx >= 0) {{
      currentPlayingPath = last;
      nowTitle.textContent = 'Last played: ' + ARCHIVE_DATA[idx][3] + ' | ' + ARCHIVE_DATA[idx][4];
      aud.src = encodePath(last);
    }}
  }}
}} catch (e) {{}}
</script>
</body>
</html>
"""
    with open(dest_root / "INDEX.html", "w", encoding="utf-8") as f:
        f.write(page)


def organize_archive(
    state: ArchiveState,
    dest_root: Path,
    mode: str = "hardlink",
    speaker_scope: str = "all",
    extra_roots: list[Path] | None = None,
    include_in_progress: bool = False,
    tag_id3: bool = False,
    refresh_cache: bool = False,
    chunk_filter: set[str] | None = None,
    workers: int = 4,
) -> dict[str, Any]:
    target_speaker = SPEAKER_FILTER_MAP[speaker_scope]
    cache = load_or_build_prabhupada_cache(state.state_dir / "metadata_cache.json", refresh=refresh_cache)
    completed = state.load_completed_keys()

    candidate_roots_by_chunk: list[tuple[dict[str, Any], list[Path]]] = []
    for c in state.manifest["chunks"]:
        if target_speaker and c["speaker"] != target_speaker:
            continue
        if chunk_filter and c["id"] not in chunk_filter:
            continue
        if not include_in_progress and c["status"] == "in_progress":
            continue
        roots: list[Path] = []
        st_dir = state.get_staging_dir(c["id"])
        if st_dir.exists():
            roots.append(st_dir)
        if c.get("offloaded_to"):
            off_dir = Path(c["offloaded_to"])
            if off_dir.exists():
                roots.append(off_dir)
        if extra_roots:
            for er in extra_roots:
                roots.append(er / st_dir.name)
                roots.append(er / c["id"])
                roots.append(er)
        if roots:
            candidate_roots_by_chunk.append((c, roots))

    source_records: list[tuple[dict[str, Any], dict[str, Any], Path]] = []
    seen_item_keys: set[str] = set()
    for chunk, roots in candidate_roots_by_chunk:
        cid = chunk["id"]
        for key, rec in completed.items():
            if rec.get("chunk_id") != cid or key in seen_item_keys:
                continue
            for rdir in roots:
                cand = rdir / rec["rel_path"]
                if cand.exists() and cand.is_file() and cand.stat().st_size > 0:
                    seen_item_keys.add(key)
                    source_records.append((chunk, rec, cand))
                    break

    # Include user-provided local "NOD lectures/" folder if present
    local_nod_dir = state.root / "NOD lectures"
    if speaker_scope in ("all", "prabhupada") and not chunk_filter and local_nod_dir.exists():
        nod_chunk = {"id": "local-nod", "speaker": "Srila Prabhupada"}
        for mp3 in sorted(local_nod_dir.glob("*.mp3")):
            if mp3.is_file() and mp3.stat().st_size > 0:
                source_records.append((
                    nod_chunk,
                    {"rel_path": f"NOD lectures/{mp3.name}"},
                    mp3,
                ))

    dest_root.mkdir(parents=True, exist_ok=True)
    used_rel_paths: set[str] = set()
    plan: list[dict[str, Any]] = []
    single_speaker = speaker_scope in ("prabhupada", "jps")

    for chunk, rec, src_file in source_records:
        cid = chunk["id"]
        speaker = chunk["speaker"]
        rel_path = rec["rel_path"]
        ext = src_file.suffix.lower() or ".mp3"

        if cid.startswith("sp-yandex"):
            meta = resolve_prabhupada_yandex(src_file.name, cache)
        elif cid == "sp-idt-extra":
            meta = resolve_prabhupada_idt_extra(rel_path)
        elif cid == "local-nod":
            meta = resolve_local_nod_lecture(src_file.name)
        else:
            meta = resolve_jayapataka_swami(rel_path)

        parts: list[str] = [] if single_speaker else [SPEAKER_DIR[speaker]]
        parts.append(meta["category"])
        if meta["subcategory"]:
            parts.extend(meta["subcategory"].split("/"))

        base_parts = [meta["date"], meta["tag"]]
        if meta["title"] and meta["title"] != meta["tag"]:
            base_parts.append(meta["title"])
        base_name = "_".join(base_parts)

        candidate_rel = os.path.join(*parts, f"{base_name}{ext}")
        suffix_num = 2
        while candidate_rel in used_rel_paths:
            candidate_rel = os.path.join(*parts, f"{base_name}_part{suffix_num}{ext}")
            suffix_num += 1
        used_rel_paths.add(candidate_rel)

        tags = build_id3_tags(speaker, meta)
        plan.append({
            "src_file": src_file,
            "dst_file": dest_root / candidate_rel,
            "tags": tags,
            "entry": {
                "speaker": speaker,
                "category": meta["category"],
                "subcategory": meta["subcategory"],
                "date": meta["date"],
                "tag": meta["tag"],
                "title": meta["title"],
                "album": tags["album"],
                "id3_title": tags["title"],
                "city": meta["city"],
                "original_file": rel_path,
                "organized_path": candidate_rel.replace(os.sep, "/"),
                "size_bytes": src_file.stat().st_size,
            },
        })

    placed_now = 0
    total = len(plan)
    max_workers = max(1, workers if mode != "hardlink" else 1)
    is_tty = sys.stdout.isatty()
    use_color = supports_color(is_tty)

    def _print_org_progress(done: int, newly_written: int, force_log: bool = False) -> None:
        if is_tty:
            bar = render_bar(done, total, width=26, color=use_color)
            pct = (done / total * 100.0) if total else 100.0
            end = "\n" if done == total else ""
            print(f"\r[organize] [{bar}] {pct:5.1f}%  {done}/{total} (newly written: {newly_written})", end=end, flush=True)
        elif force_log or done % 250 == 0 or done == total:
            print(f"[organize] {done}/{total} processed (newly written: {newly_written})", flush=True)

    if total > 0:
        if max_workers == 1:
            for i, item in enumerate(plan, 1):
                if _write_or_place_file(item["src_file"], item["dst_file"], mode, tag_id3, item["tags"]):
                    placed_now += 1
                _print_org_progress(i, placed_now)
        else:
            done_count = 0
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [
                    pool.submit(_write_or_place_file, it["src_file"], it["dst_file"], mode, tag_id3, it["tags"])
                    for it in plan
                ]
                for fut in as_completed(futs):
                    if fut.result():
                        placed_now += 1
                    done_count += 1
                    _print_org_progress(done_count, placed_now)

    catalog_entries = [item["entry"] for item in plan]
    catalog_entries.sort(key=lambda e: (e["speaker"], e["date"], e["tag"], e["title"]))

    csv_path = dest_root / "archive_catalog.csv"
    fieldnames = [
        "speaker", "category", "subcategory", "date", "tag", "title",
        "album", "id3_title", "city", "original_file", "organized_path", "size_bytes",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(catalog_entries)

    pl_root = dest_root / "00_Playlists"
    speaker_pairs = (
        [(target_speaker, "")]
        if single_speaker and target_speaker
        else [("Srila Prabhupada", "Srila_Prabhupada"), ("Jayapataka Swami", "Jayapataka_Swami")]
    )
    for speaker, sp_folder in speaker_pairs:
        sp_entries = [e for e in catalog_entries if e["speaker"] == speaker]
        if not sp_entries:
            continue
        sp_pl = pl_root / sp_folder if sp_folder else pl_root
        _write_m3u8(sp_pl / "00_All_Chronological.m3u8", dest_root, sp_entries)

        years = sorted({e["date"][:4] for e in sp_entries if e["date"][:4].isdigit()})
        for yr in years:
            yr_entries = [e for e in sp_entries if e["date"].startswith(yr)]
            _write_m3u8(sp_pl / "By_Year" / f"{yr}.m3u8", dest_root, yr_entries)

        cats = sorted({e["category"] for e in sp_entries})
        for cat in cats:
            cat_entries = [e for e in sp_entries if e["category"] == cat]
            if cat[:2] in ("01", "02", "03", "04"):
                cat_entries.sort(key=lambda e: (e["tag"], e["date"]))
            else:
                cat_entries.sort(key=lambda e: (e["date"], e["title"]))
            _write_m3u8(sp_pl / "By_Scripture_&_Topic" / f"{cat}.m3u8", dest_root, cat_entries)

    _build_index_html(dest_root, catalog_entries, speaker_scope=speaker_scope)

    heard_json_path = dest_root / "heard_log.json"
    if not heard_json_path.exists():
        with open(heard_json_path, "w", encoding="utf-8") as hf:
            json.dump({"exported_at": None, "items": {}}, hf, indent=2)
            hf.write("\n")

    total_bytes = sum(e["size_bytes"] for e in catalog_entries)
    readme_text = (
        f"# {dest_root.name}\n\n"
        f"Self-contained offline audio archive ({len(catalog_entries):,} MP3 files, {fmt_bytes(total_bytes)}).\n\n"
        "## How to Use (No Software / Internet Required)\n\n"
        "- **Offline Search & Player:** Open `INDEX.html` in any web browser.\n"
        "- **VLC / Media Player Playlists:** Open `.m3u8` files inside `00_Playlists/` directly from your file manager.\n"
        "- **Folder Browsing:** Scripture & topic folders (`01_Bhagavad_Gita/`, `02_Srimad_Bhagavatam/`, etc.) contain date-first `YYYY-MM-DD_<VERSE>_<Title>.mp3` files with embedded ID3v2.3 tags (`artist`, `album`, `date`, `title`).\n"
        "- **Full Catalog:** See `archive_catalog.csv` for original-to-organized filename provenance.\n"
    )
    with open(dest_root / "README.md", "w", encoding="utf-8") as f:
        f.write(readme_text)

    return {
        "total_organized": len(catalog_entries),
        "placed_now": placed_now,
        "dest_root": str(dest_root),
        "total_bytes": total_bytes,
    }
