"""Source catalogers and resumable downloaders for Yandex Disk, IDT, and JPS Archives."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import html
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from .naming import format_jps_arch_rel_path, format_jps_idt_rel_path
from .progress import LiveDownloadTracker
from .state import ArchiveState, fmt_bytes, utc_now

YANDEX_PUBLIC_KEY = "https://disk.yandex.com/d/-fFAOT44_FE9jg"
IDT_BASE = "https://audio.iskcondesiretree.com"
JPS_BASE = "https://jayapatakaswamiarchives.net"

STOP_REQUESTED = False


def install_signal_handlers() -> None:
    def _handler(signum: int, _frame: Any) -> None:
        global STOP_REQUESTED
        STOP_REQUESTED = True
        print(f"\n[signal {signum}] Stop requested — finishing current step & saving checkpoint...", flush=True)

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)


def sanitize_filename(name: str, max_len: int = 120) -> str:
    name = html.unescape(name).strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "untitled"


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class HttpStatusError(RuntimeError):
    def __init__(self, url: str, status: int, message: str = "") -> None:
        self.url = url
        self.status = status
        super().__init__(message or f"GET failed for {url}: HTTP {status}")


def run_curl_text(url: str, timeout: int = 45, retries: int = 4) -> str:
    last_err = ""
    marker = "\n__HTTP_CODE__:"
    for attempt in range(retries):
        proc = subprocess.run(
            ["curl", "-sL", "--max-time", str(timeout), "-w", f"{marker}%{{http_code}}", url],
            capture_output=True,
            text=True,
            timeout=timeout + 10,
        )
        if proc.returncode == 0 and marker in proc.stdout:
            body, code_str = proc.stdout.rsplit(marker, 1)
            try:
                status = int(code_str.strip())
            except ValueError:
                status = 0
            if 200 <= status < 300:
                return body
            if status in (404, 410):
                raise HttpStatusError(url, status)
            last_err = f"HTTP {status}"
        else:
            last_err = proc.stderr.strip() or f"curl exit {proc.returncode}"
        time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"GET failed for {url}: {last_err}")


def curl_download_resumable(url: str, dest: Path, expected_size: int | None = None) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if part.exists() and expected_size is not None and expected_size > 0:
        psize = part.stat().st_size
        if psize == expected_size:
            os.replace(part, dest)
            return psize
        if psize > expected_size:
            part.unlink()
    cmd = [
        "curl",
        "-L",
        "--fail",
        "-C",
        "-",
        "--retry",
        "4",
        "--retry-delay",
        "3",
        "--retry-all-errors",
        "--connect-timeout",
        "20",
        "--speed-limit",
        "1024",
        "--speed-time",
        "30",
        "--max-time",
        "300",
        "-sS",
        "-o",
        str(part),
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=330)
    if proc.returncode != 0:
        raise RuntimeError(f"curl download failed ({proc.returncode}): {proc.stderr.strip()}")
    if not part.exists() or part.stat().st_size == 0:
        raise RuntimeError("Downloaded file is empty")
    actual = part.stat().st_size
    if expected_size is not None and expected_size > 0 and actual != expected_size:
        raise RuntimeError(f"Size mismatch: got {actual}, expected {expected_size}")
    os.replace(part, dest)
    return actual


class YandexClient:
    """Keep-alive client with retries for Yandex Disk public REST API."""

    def __init__(self) -> None:
        self.conn = http.client.HTTPSConnection("cloud-api.yandex.net", timeout=25)

    def _get_json(self, query_path: str) -> dict[str, Any]:
        for attempt in range(6):
            try:
                self.conn.request("GET", query_path)
                resp = self.conn.getresponse()
                body = resp.read()
                if resp.status == 200:
                    return json.loads(body)
                if resp.status in (429, 500, 502, 503, 504):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"Yandex API HTTP {resp.status}: {body[:200]!r}")
            except Exception:
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.conn = http.client.HTTPSConnection("cloud-api.yandex.net", timeout=25)
                if attempt == 5:
                    raise
                time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"Yandex API exhausted retries: {query_path}")

    def list_resource(self, path: str, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        q = (
            f"/v1/disk/public/resources?public_key={urllib.parse.quote(YANDEX_PUBLIC_KEY)}"
            f"&path={urllib.parse.quote(path)}&limit={limit}&offset={offset}"
        )
        return self._get_json(q)

    def get_download_href(self, path: str) -> str:
        q = (
            f"/v1/disk/public/resources/download?public_key={urllib.parse.quote(YANDEX_PUBLIC_KEY)}"
            f"&path={urllib.parse.quote(path)}"
        )
        return self._get_json(q)["href"]


# ---------------------------------------------------------------------------
# Catalog Builders (Checkpointed)
# ---------------------------------------------------------------------------

def build_yandex_catalog(
    state: ArchiveState,
    chunk: dict[str, Any],
    log: Callable[[str], None],
) -> dict[str, Any]:
    cid = chunk["id"]
    cat = state.load_catalog(cid) or {
        "chunk_id": cid,
        "source": "yandex",
        "complete": False,
        "units_done": [],
        "items": [],
        "skipped_no_audio": 0,
    }
    if cat["complete"]:
        return cat

    client = YandexClient()
    seen_keys = {it["item_key"] for it in cat["items"]}
    for month in chunk["params"]["months"]:
        if STOP_REQUESTED:
            break
        unit = f"{month:02d}"
        if unit in cat["units_done"]:
            continue
        log(f"[catalog] Yandex month /{unit} ...")
        mdata = client.list_resource(f"/{unit}", limit=100)
        for entry in mdata.get("_embedded", {}).get("items", []):
            if STOP_REQUESTED:
                break
            if entry["type"] == "file":
                key = f"yandex:{entry['path']}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    cat["items"].append({
                        "item_key": key,
                        "kind": "yandex",
                        "remote_path": entry["path"],
                        "rel_path": entry["path"].lstrip("/"),
                        "size": entry.get("size", 0),
                        "md5": entry.get("md5"),
                    })
            elif entry["type"] == "dir":
                ddata = client.list_resource(entry["path"], limit=100)
                for f in ddata.get("_embedded", {}).get("items", []):
                    if f["type"] != "file":
                        continue
                    key = f"yandex:{f['path']}"
                    if key not in seen_keys:
                        seen_keys.add(key)
                        cat["items"].append({
                            "item_key": key,
                            "kind": "yandex",
                            "remote_path": f["path"],
                            "rel_path": f["path"].lstrip("/"),
                            "size": f.get("size", 0),
                            "md5": f.get("md5"),
                        })
                time.sleep(0.05)
        if not STOP_REQUESTED:
            cat["units_done"].append(unit)
            state.save_catalog(cid, cat)

    if len(cat["units_done"]) == len(chunk["params"]["months"]):
        cat["complete"] = True
        state.save_catalog(cid, cat)
    return cat


def build_idt_catalog(
    state: ArchiveState,
    chunk: dict[str, Any],
    log: Callable[[str], None],
) -> dict[str, Any]:
    cid = chunk["id"]
    cat = state.load_catalog(cid) or {
        "chunk_id": cid,
        "source": "idt",
        "complete": False,
        "units_done": [],
        "items": [],
        "skipped_no_audio": 0,
    }
    if cat["complete"]:
        return cat

    seen_keys = {it["item_key"] for it in cat["items"]}
    seen_paths = {it["rel_path"].lower() for it in cat["items"]}
    for folder in chunk["params"]["folders"]:
        if STOP_REQUESTED:
            break
        if folder in cat["units_done"]:
            continue
        log(f"[catalog] IDT folder {folder} ...")
        playlist_url = f"{IDT_BASE}/index.php?q=p&p={urllib.parse.quote(folder, safe='')}"
        text = run_curl_text(playlist_url, timeout=45)
        for line in text.splitlines():
            raw = line.strip()
            if not raw:
                continue
            url = raw.replace("http://audio.iskcondesiretree.com:443", IDT_BASE)
            if url.startswith("http://"):
                url = "https://" + url[len("http://"):]
            parsed = urllib.parse.urlparse(url)
            rel_parts = [urllib.parse.unquote(p) for p in parsed.path.lstrip("/").split("/")]
            rel_path = os.path.join(*rel_parts)
            if cid == "jps-idt-core":
                rel_path = format_jps_idt_rel_path(rel_path)
                base_p = Path(rel_path)
                n = 2
                while rel_path.lower() in seen_paths:
                    rel_path = str(base_p.with_stem(f"{base_p.stem}_{n}"))
                    n += 1
            key = f"idt:{parsed.path}"
            if key not in seen_keys:
                seen_keys.add(key)
                seen_paths.add(rel_path.lower())
                cat["items"].append({
                    "item_key": key,
                    "kind": "idt",
                    "url": url,
                    "rel_path": rel_path,
                })
        cat["units_done"].append(folder)
        state.save_catalog(cid, cat)
        time.sleep(0.2)

    if len(cat["units_done"]) == len(chunk["params"]["folders"]):
        cat["complete"] = True
        state.save_catalog(cid, cat)
    return cat


def build_jps_archives_catalog(
    state: ArchiveState,
    chunk: dict[str, Any],
    log: Callable[[str], None],
) -> dict[str, Any]:
    cid = chunk["id"]
    p_start = chunk["params"]["page_start"]
    p_end = chunk["params"]["page_end"]
    cat = state.load_catalog(cid) or {
        "chunk_id": cid,
        "source": "jps_archives",
        "complete": False,
        "units_done": [],
        "items": [],
        "skipped_no_audio": 0,
    }
    if cat["complete"]:
        return cat

    seen_keys = {it["item_key"] for it in cat["items"]}
    for page in range(p_start, p_end + 1):
        if STOP_REQUESTED:
            break
        unit = str(page)
        if unit in cat["units_done"]:
            continue
        log(f"[catalog] JPS Archives page {page}/{p_end} ...")
        page_html = run_curl_text(f"{JPS_BASE}/?p={page}", timeout=45)
        blocks = page_html.split('class="list-group-item audio_item')[1:]
        need_detail: list[tuple[str, str, str, str]] = []
        for block in blocks:
            if STOP_REQUESTED:
                break
            link_m = re.search(r'<div class="item_link_title">\s*<a href="([^"]+)">(.*?)</a>', block, re.S)
            if not link_m:
                continue
            detail_path = link_m.group(1).strip()
            title = html.unescape(re.sub(r"<[^>]+>", "", link_m.group(2))).strip()
            slug = Path(detail_path).stem
            item_key = f"jpsarch:{slug}"
            if item_key in seen_keys:
                continue

            sc_m = re.search(r"api\.soundcloud\.com/tracks/(\d+)", block)
            if sc_m:
                tid = sc_m.group(1)
                seen_keys.add(item_key)
                cat["items"].append({
                    "item_key": item_key,
                    "kind": "soundcloud",
                    "track_id": tid,
                    "title": title,
                    "detail_url": f"{JPS_BASE}{detail_path}",
                    "media_url": f"https://w.soundcloud.com/player/?url=https%3A//api.soundcloud.com/tracks/{tid}",
                    "rel_path": format_jps_arch_rel_path(title, slug, f"sc{tid}"),
                })
                continue
            need_detail.append((item_key, detail_path, title, slug))

        def _fetch_detail(entry: tuple[str, str, str, str]) -> dict[str, Any] | None:
            ikey, dpath, ttl, slg = entry
            if STOP_REQUESTED:
                return None
            try:
                detail_html = run_curl_text(f"{JPS_BASE}{dpath}", timeout=45)
            except HttpStatusError as exc:
                if exc.status in (404, 410):
                    return {
                        "item_key": ikey,
                        "kind": "dead_link",
                        "status": exc.status,
                        "detail_url": f"{JPS_BASE}{dpath}",
                        "title": ttl,
                    }
                raise
            sc2_m = re.search(r"api\.soundcloud\.com/tracks/(\d+)", detail_html)
            if sc2_m:
                tid = sc2_m.group(1)
                return {
                    "item_key": ikey,
                    "kind": "soundcloud",
                    "track_id": tid,
                    "title": ttl,
                    "detail_url": f"{JPS_BASE}{dpath}",
                    "media_url": f"https://w.soundcloud.com/player/?url=https%3A//api.soundcloud.com/tracks/{tid}",
                    "rel_path": format_jps_arch_rel_path(ttl, slg, f"sc{tid}"),
                }
            yt_m = re.search(r"youtube\.com/embed/([A-Za-z0-9_-]+)", detail_html)
            if yt_m:
                vid = yt_m.group(1)
                return {
                    "item_key": ikey,
                    "kind": "youtube",
                    "video_id": vid,
                    "title": ttl,
                    "detail_url": f"{JPS_BASE}{dpath}",
                    "media_url": f"https://www.youtube.com/watch?v={vid}",
                    "rel_path": format_jps_arch_rel_path(ttl, slg, f"yt{vid}"),
                }
            return {"item_key": ikey, "kind": "no_audio"}

        if need_detail and not STOP_REQUESTED:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for res in pool.map(_fetch_detail, need_detail):
                    if res is None:
                        continue
                    ikey = res["item_key"]
                    if ikey in seen_keys:
                        continue
                    seen_keys.add(ikey)
                    if res["kind"] == "no_audio":
                        cat["skipped_no_audio"] += 1
                    elif res["kind"] == "dead_link":
                        cat["skipped_no_audio"] += 1
                        cat.setdefault("skipped_dead_links", []).append({
                            "item_key": ikey,
                            "status": res["status"],
                            "detail_url": res["detail_url"],
                            "title": res["title"],
                        })
                        log(f"[catalog] SKIP HTTP {res['status']} dead detail link: {res['detail_url']} ({res['title']})")
                    else:
                        cat["items"].append(res)

        if not STOP_REQUESTED:
            cat["units_done"].append(unit)
            state.save_catalog(cid, cat)
            time.sleep(0.2)

    if len(cat["units_done"]) == (p_end - p_start + 1):
        cat["complete"] = True
        state.save_catalog(cid, cat)
    return cat


# ---------------------------------------------------------------------------
# Download Execution
# ---------------------------------------------------------------------------

def ytdlp_download_mp3(media_url: str, dest: Path, kind: str, tmp_dir: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    stem = dest.stem
    tmp_template = str(tmp_dir / f"{stem}.%(ext)s")
    tmp_mp3 = tmp_dir / f"{stem}.mp3"

    fmt = "http_mp3_0_0/bestaudio" if kind == "soundcloud" else "bestaudio/best"
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--no-warnings",
        "-f",
        fmt,
        "-x",
        "--audio-format",
        "mp3",
        "--audio-quality",
        "0",
        "--retries",
        "3",
        "--fragment-retries",
        "3",
        "-o",
        tmp_template,
        media_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        raise RuntimeError("yt-dlp failed: " + " | ".join(err))
    if not tmp_mp3.exists() or tmp_mp3.stat().st_size == 0:
        raise RuntimeError(f"Expected output MP3 missing: {tmp_mp3}")
    shutil.move(str(tmp_mp3), str(dest))
    return dest.stat().st_size


def fetch_milestone(
    state: ArchiveState,
    chunk_id: str,
    limit: int | None = None,
    catalog_only: bool = False,
    workers: int = 4,
    show_progress: bool = True,
    skip_item_keys: set[str] | None = None,
    attempt_source: str = "fetch",
) -> dict[str, Any]:
    install_signal_handlers()
    workers = max(1, workers)
    chunk = state.get_chunk(chunk_id)
    if chunk["status"] == "offloaded":
        print(f"Chunk '{chunk_id}' is already offloaded to: {chunk['offloaded_to']}")
        return chunk

    log_file = state.logs_dir / f"{chunk_id}.log"
    log_lock = threading.Lock()
    tracker: LiveDownloadTracker | None = None

    def log(msg: str) -> None:
        line = f"[{utc_now()}] {msg}"
        with log_lock:
            if tracker is not None:
                tracker.print_line(line)
            else:
                print(line, flush=True)
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    prev_status = chunk["status"]
    log(f"=== Starting milestone '{chunk_id}' (workers={workers}): {chunk['description']} ===")
    chunk["status"] = "in_progress"
    chunk["updated_at"] = utc_now()
    state.save_manifest()

    src = chunk["source"]
    if src == "yandex":
        cat = build_yandex_catalog(state, chunk, log)
    elif src == "idt":
        cat = build_idt_catalog(state, chunk, log)
    elif src == "jps_archives":
        cat = build_jps_archives_catalog(state, chunk, log)
    else:
        raise ValueError(f"Unsupported source '{src}'")

    chunk["catalog_complete"] = bool(cat["complete"])
    chunk["total_audio_items"] = len(cat["items"])
    chunk["skipped_no_audio"] = cat.get("skipped_no_audio", 0)
    state.save_manifest()

    if STOP_REQUESTED:
        if prev_status == "completed_with_failures":
            chunk["status"] = prev_status
            state.save_manifest()
        log("Paused during cataloging. Re-run the same command to resume.")
        return chunk

    if catalog_only:
        log(
            f"Catalog complete: {len(cat['items'])} audio items "
            f"(skipped {cat.get('skipped_no_audio', 0)} text-only)."
        )
        return chunk

    completed = state.load_completed_keys()
    stage_dir = state.get_staging_dir(chunk_id)
    tmp_dir = stage_dir / ".tmp"
    stage_dir.mkdir(parents=True, exist_ok=True)

    state_lock = threading.Lock()
    tls = threading.local()
    downloaded_now = 0
    failed_now = 0
    total = len(cat["items"])

    def get_yandex_client() -> YandexClient:
        cli = getattr(tls, "yandex_client", None)
        if cli is None:
            cli = YandexClient()
            tls.yandex_client = cli
        return cli

    # Pre-filter already completed, skipped permanent, or already fully present on disk before dispatching workers
    skip_keys = skip_item_keys or set()
    skipped_permanent_now = 0
    pending_items: list[dict[str, Any]] = []
    for item in cat["items"]:
        key = item["item_key"]
        if key in completed:
            continue
        dest = stage_dir / item["rel_path"]
        expected_size = item.get("size") or None
        if dest.exists() and dest.stat().st_size > 0:
            if expected_size is None or dest.stat().st_size == expected_size:
                state.record_completed({
                    "item_key": key,
                    "chunk_id": chunk_id,
                    "rel_path": item["rel_path"],
                    "size": dest.stat().st_size,
                    "md5": item.get("md5"),
                    "timestamp": utc_now(),
                })
                completed[key] = {"item_key": key, "size": dest.stat().st_size}
                continue
        if key in skip_keys:
            skipped_permanent_now += 1
            continue
        pending_items.append(item)

    if limit is not None:
        pending_items = pending_items[:limit]

    initial_done = sum(1 for it in cat["items"] if it["item_key"] in completed)
    if pending_items and show_progress:
        tracker = LiveDownloadTracker(
            chunk_id=chunk_id,
            description=chunk["description"],
            total_items=total,
            initial_done=initial_done,
            enabled=show_progress,
        )
        tracker.start()

    def process_item(item: dict[str, Any]) -> None:
        nonlocal downloaded_now, failed_now
        if STOP_REQUESTED:
            return
        key = item["item_key"]
        dest = stage_dir / item["rel_path"]
        expected_size = item.get("size") or None
        kind = item["kind"]

        def _attempt_download() -> int:
            if kind == "yandex":
                href = get_yandex_client().get_download_href(item["remote_path"])
                sz = curl_download_resumable(href, dest, expected_size=expected_size)
                if item.get("md5"):
                    got_md5 = file_md5(dest)
                    if got_md5 != item["md5"]:
                        dest.unlink(missing_ok=True)
                        raise RuntimeError(f"MD5 mismatch: got {got_md5}, expected {item['md5']}")
                return sz
            if kind == "idt":
                return curl_download_resumable(item["url"], dest)
            if kind in ("soundcloud", "youtube"):
                return ytdlp_download_mp3(item["media_url"], dest, kind, tmp_dir)
            raise ValueError(f"Unknown item kind '{kind}'")

        try:
            last_err: Exception | None = None
            actual_size = 0
            for attempt in range(3):
                if tracker is not None:
                    tracker.mark_active(
                        item_key=key,
                        label=dest.name,
                        dest=dest,
                        tmp_dir=tmp_dir if kind in ("soundcloud", "youtube") else None,
                        expected_size=expected_size,
                        kind=kind,
                        attempt=attempt + 1,
                    )
                try:
                    actual_size = _attempt_download()
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    if STOP_REQUESTED or attempt == 2:
                        break
                    time.sleep(2.5 * (attempt + 1))
            if last_err is not None:
                raise last_err

            state.record_completed({
                "item_key": key,
                "chunk_id": chunk_id,
                "rel_path": item["rel_path"],
                "size": actual_size,
                "md5": item.get("md5"),
                "timestamp": utc_now(),
            })
            with state_lock:
                completed[key] = {"item_key": key, "size": actual_size}
                downloaded_now += 1
                done_so_far = sum(1 for it in cat["items"] if it["item_key"] in completed)
                should_log = (downloaded_now % 10 == 0 or downloaded_now == 1)
                d_now = downloaded_now
            if tracker is not None:
                tracker.mark_finished(key, done_items=done_so_far, bytes_downloaded=actual_size, failed=False)
            if should_log:
                log(f"[{done_so_far}/{total}] Downloaded {item['rel_path']} ({fmt_bytes(actual_size)})")
                if d_now % 10 == 0:
                    _, staged_b = state.compute_staging_stats(chunk_id)
                    with state_lock:
                        chunk["completed_items"] = sum(1 for it in cat["items"] if it["item_key"] in completed)
                        chunk["staging_bytes"] = staged_b
                        chunk["updated_at"] = utc_now()
                    state.save_manifest()
            time.sleep(0.3 if kind == "yandex" else 0.25)
        except Exception as exc:
            err_msg = str(exc)
            with state_lock:
                failed_now += 1
                done_so_far = sum(1 for it in cat["items"] if it["item_key"] in completed)
            if tracker is not None:
                tracker.mark_finished(key, done_items=done_so_far, failed=True)
            log(f"[ERROR] [{done_so_far}/{total}] {key}: {err_msg}")
            state.record_failed({
                "item_key": key,
                "chunk_id": chunk_id,
                "rel_path": item["rel_path"],
                "error": err_msg,
                "attempt_source": attempt_source,
                "timestamp": utc_now(),
            })

    try:
        if pending_items:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(process_item, it) for it in pending_items]
                for fut in as_completed(futures):
                    fut.result()
    finally:
        if tracker is not None:
            tracker.stop()
            tracker = None

    if limit is not None and len(pending_items) == limit:
        log(f"Reached --limit {limit}; stopping cleanly at checkpoint.")

    # Recompute chunk completion against permanent completed ledger
    done_in_chunk = sum(1 for it in cat["items"] if it["item_key"] in completed)
    file_count, total_bytes = state.compute_staging_stats(chunk_id)
    remaining_failed = failed_now + skipped_permanent_now

    chunk["completed_items"] = done_in_chunk
    chunk["failed_items"] = remaining_failed
    chunk["staging_bytes"] = total_bytes
    chunk["updated_at"] = utc_now()

    is_complete = (
        cat["complete"]
        and not STOP_REQUESTED
        and limit is None
        and done_in_chunk == total
        and remaining_failed == 0
    )
    all_attempted_with_failures = (
        cat["complete"]
        and not STOP_REQUESTED
        and limit is None
        and remaining_failed > 0
        and (done_in_chunk + remaining_failed) == total
    )

    if is_complete:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        chunk["status"] = "ready_to_offload"
        state.save_manifest()
        folder_name = stage_dir.name
        summary = (
            f"[{utc_now()}] MILESTONE COMPLETE: {chunk_id} ({chunk['description']})\n"
            f"  Status           : READY_TO_OFFLOAD\n"
            f"  Downloaded now   : {downloaded_now} files\n"
            f"  Verified total   : {done_in_chunk}/{total} audio files (on disk: {file_count}, {fmt_bytes(total_bytes)})\n"
            f"  Staging folder   : {stage_dir}\n"
            f"  Move to drive    : rsync -av --info=progress2 \"{stage_dir}/\" \"/path/to/drive/{folder_name}/\"\n"
            f"  Then record it   : ./sync.py mark-offloaded {chunk_id} --dest \"/path/to/drive/{folder_name}\""
        )
        print("\n" + summary + "\n", flush=True)
        state.log_milestone(summary)
    elif all_attempted_with_failures:
        chunk["status"] = "completed_with_failures"
        state.save_manifest()
        folder_name = stage_dir.name
        perm_note = (
            f" ({skipped_permanent_now} skipped as permanent)"
            if skipped_permanent_now > 0
            else ""
        )
        summary = (
            f"[{utc_now()}] MILESTONE COMPLETED WITH FAILURES: {chunk_id} ({chunk['description']})\n"
            f"  Status           : COMPLETED_WITH_FAILURES (skipped by './sync.py next')\n"
            f"  Downloaded now   : {downloaded_now} files\n"
            f"  Verified total   : {done_in_chunk}/{total} audio files (on disk: {file_count}, {fmt_bytes(total_bytes)})\n"
            f"  Failed items     : {remaining_failed}{perm_note} (see state/failed.jsonl)\n"
            f"  Retry failed     : ./sync.py fetch {chunk_id}\n"
            f"  Next milestone   : ./sync.py next\n"
            f"  Move to drive    : rsync -av --info=progress2 \"{stage_dir}/\" \"/path/to/drive/{folder_name}/\"\n"
            f"  Then record it   : ./sync.py mark-offloaded {chunk_id} --dest \"/path/to/drive/{folder_name}\""
        )
        print("\n" + summary + "\n", flush=True)
        state.log_milestone(summary)
    else:
        chunk["status"] = (
            prev_status
            if prev_status == "completed_with_failures" and (STOP_REQUESTED or limit is not None)
            else "in_progress"
        )
        state.save_manifest()
        reason = "stopped by signal" if STOP_REQUESTED else ("--limit reached" if limit is not None else f"{remaining_failed} failures")
        summary = (
            f"[{utc_now()}] MILESTONE PAUSED: {chunk_id} ({reason})\n"
            f"  Progress         : {done_in_chunk}/{total} audio files ({fmt_bytes(total_bytes)} staged)\n"
            f"  Failures this run: {failed_now}\n"
            f"  Resume command   : ./sync.py fetch {chunk_id}"
        )
        print("\n" + summary + "\n", flush=True)
        state.log_milestone(summary)

    return chunk


def retry_all_failures(
    state: ArchiveState,
    workers: int = 4,
    show_progress: bool = True,
    max_attempts: int = 3,
    include_permanent: bool = False,
) -> dict[str, Any]:
    """Retry failed items across all completed_with_failures chunks using failure logs."""
    install_signal_handlers()
    retry_log = state.logs_dir / "retry-all.log"

    def log_retry(msg: str) -> None:
        line = f"[{utc_now()}] {msg}"
        print(line, flush=True)
        with open(retry_log, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    target_chunks = [c for c in state.manifest["chunks"] if c["status"] == "completed_with_failures"]
    if not target_chunks:
        log_retry("No chunks with status 'completed_with_failures' to retry.")
        return {
            "chunks_checked": 0,
            "chunks_retried": 0,
            "items_retried": 0,
            "items_recovered": 0,
            "items_failed": 0,
            "items_permanent": 0,
        }

    log_retry(
        f"=== Starting retry-all (chunks={len(target_chunks)}, workers={workers}, "
        f"max_attempts={max_attempts}, include_permanent={include_permanent}) ==="
    )

    chunks_retried = 0
    total_retried = 0
    total_recovered = 0
    total_failed_after = 0
    total_permanent_skipped = 0

    for chunk in target_chunks:
        if STOP_REQUESTED:
            log_retry("Stop requested — halting retry-all before remaining chunks.")
            break

        cid = chunk["id"]
        cat = state.load_catalog(cid)
        if not cat:
            log_retry(f"[{cid}] SKIP: catalog file missing.")
            continue

        completed = state.load_completed_keys()
        missing_keys = [it["item_key"] for it in cat["items"] if it["item_key"] not in completed]
        if not missing_keys:
            log_retry(f"[{cid}] All {len(cat['items'])} items are already completed; finalizing.")
            fetch_milestone(
                state,
                cid,
                workers=workers,
                show_progress=show_progress,
                attempt_source="retry_all",
            )
            chunks_retried += 1
            continue

        history = state.load_failure_history()
        if include_permanent:
            retryable_keys = missing_keys
            permanent_map: dict[str, str] = {}
        else:
            retryable_keys, permanent_map = state.chunk_failure_breakdown(
                cid, missing_keys, max_attempts=max_attempts, history=history
            )

        for pkey, reason in sorted(permanent_map.items()):
            log_retry(f"[{cid}] PERMANENT SKIP {pkey}: {reason}")
        total_permanent_skipped += len(permanent_map)

        if not retryable_keys:
            log_retry(
                f"[{cid}] No retryable items left ({len(permanent_map)} permanent failure(s) skipped). "
                "Use '--include-permanent' or './sync.py fetch "
                f"{cid}' to force retry."
            )
            continue

        chunks_retried += 1
        before_done = sum(1 for it in cat["items"] if it["item_key"] in completed)
        total_retried += len(retryable_keys)
        log_retry(
            f"[{cid}] Retrying {len(retryable_keys)} failed item(s) "
            f"(skipping {len(permanent_map)} permanent)..."
        )

        fetch_milestone(
            state,
            cid,
            workers=workers,
            show_progress=show_progress,
            skip_item_keys=set(permanent_map.keys()),
            attempt_source="retry_all",
        )

        after_completed = state.load_completed_keys()
        after_done = sum(1 for it in cat["items"] if it["item_key"] in after_completed)
        recovered = max(0, after_done - before_done)
        still_missing_retryable = [k for k in retryable_keys if k not in after_completed]
        total_recovered += recovered
        total_failed_after += len(still_missing_retryable)

        post_history = state.load_failure_history()
        newly_perm = 0
        for skey in still_missing_retryable:
            is_perm, reason, _cnt = state.classify_failure_records(
                post_history.get((cid, skey), []), max_attempts=max_attempts
            )
            if is_perm:
                newly_perm += 1
                log_retry(f"[{cid}] NOW PERMANENT {skey}: {reason}")
            else:
                log_retry(f"[{cid}] STILL RETRYABLE {skey}: {reason}")

        log_retry(
            f"[{cid}] Done: recovered={recovered}, failed_again={len(still_missing_retryable)}, "
            f"newly_permanent={newly_perm}, status={state.get_chunk(cid)['status']}"
        )

    summary = (
        f"[{utc_now()}] RETRY-ALL SUMMARY\n"
        f"  Chunks checked   : {len(target_chunks)}\n"
        f"  Chunks retried   : {chunks_retried}\n"
        f"  Items retried    : {total_retried}\n"
        f"  Recovered        : {total_recovered}\n"
        f"  Failed again     : {total_failed_after}\n"
        f"  Skipped permanent: {total_permanent_skipped}\n"
        f"  Retry log        : {retry_log}"
    )
    print("\n" + summary + "\n", flush=True)
    with open(retry_log, "a", encoding="utf-8") as f:
        f.write(summary + "\n\n")
    state.log_milestone(summary)

    return {
        "chunks_checked": len(target_chunks),
        "chunks_retried": chunks_retried,
        "items_retried": total_retried,
        "items_recovered": total_recovered,
        "items_failed": total_failed_after,
        "items_permanent": total_permanent_skipped,
    }
