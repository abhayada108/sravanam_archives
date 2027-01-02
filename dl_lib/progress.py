"""Stdlib-only terminal progress bars and live download dashboard renderer."""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .state import ArchiveState, fmt_bytes

# ANSI color codes (disabled automatically when non-TTY or NO_COLOR is set)
_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_CYAN = "\033[36m"
_RED = "\033[31m"
_GRAY = "\033[90m"

STATUS_META = {
    "offloaded": ("OFFLOADED", _GREEN),
    "ready_to_offload": ("READY", _CYAN),
    "completed_with_failures": ("PARTIAL", _YELLOW),
    "in_progress": ("ACTIVE", _YELLOW),
    "pending": ("PENDING", _GRAY),
}


def supports_color(explicit: bool | None = None) -> bool:
    if explicit is not None:
        return explicit
    if os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def _c(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{_RESET}" if color else text


def render_bar(done: float, total: float, width: int = 24, color: bool = False, fill_color: str = _GREEN) -> str:
    if total <= 0:
        inner = "░" * width
        return _c(inner, _GRAY, color)
    ratio = max(0.0, min(1.0, done / total))
    filled = int(round(ratio * width))
    done_str = "█" * filled
    rest_str = "░" * (width - filled)
    if color:
        return f"{fill_color}{done_str}{_RESET}{_GRAY}{rest_str}{_RESET}"
    return f"{done_str}{rest_str}"


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "--:--"
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h{m:02d}m"
    return f"{m:02d}:{s:02d}"


def format_rate(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return "0 B/s"
    return f"{fmt_bytes(int(bytes_per_sec))}/s"


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    if max_len <= 3:
        return text[:max_len]
    return "…" + text[-(max_len - 1):]


def _estimate_active_bytes(dest: Path, tmp_dir: Path | None, stem: str) -> int:
    """Inspect current .part / .tmp file size for an in-flight download."""
    part = dest.with_name(dest.name + ".part")
    try:
        if part.exists():
            return part.stat().st_size
    except OSError:
        pass
    if tmp_dir and tmp_dir.exists():
        best = 0
        try:
            for p in tmp_dir.glob(f"{stem}*"):
                if p.is_file():
                    sz = p.stat().st_size
                    if sz > best:
                        best = sz
        except OSError:
            pass
        return best
    try:
        if dest.exists():
            return dest.stat().st_size
    except OSError:
        pass
    return 0


def _scan_active_partials(stage_dir: Path) -> tuple[int, int]:
    """Count .part and .tmp/* files currently inside a chunk staging directory."""
    if not stage_dir.exists():
        return 0, 0
    count = 0
    total_bytes = 0
    for root_dir, _dirs, files in os.walk(stage_dir):
        in_tmp = ".tmp" in Path(root_dir).parts
        for name in files:
            if in_tmp or name.endswith(".part"):
                fp = Path(root_dir) / name
                try:
                    total_bytes += fp.stat().st_size
                    count += 1
                except OSError:
                    pass
    return count, total_bytes


class LiveDownloadTracker:
    """Thread-safe ANSI progress bar dashboard for active milestone downloads."""

    def __init__(
        self,
        chunk_id: str,
        description: str,
        total_items: int,
        initial_done: int,
        enabled: bool = True,
        refresh_interval: float = 0.5,
        max_worker_lines: int = 8,
    ) -> None:
        self.chunk_id = chunk_id
        self.description = description
        self.total_items = max(0, total_items)
        self.done_items = max(0, initial_done)
        self.initial_done = max(0, initial_done)
        self.failed_items = 0
        self.session_bytes = 0
        self.started_at = time.monotonic()
        self.refresh_interval = refresh_interval
        self.max_worker_lines = max_worker_lines
        self.is_tty = bool(enabled and sys.stdout.isatty())
        self.color = supports_color(self.is_tty)

        self._lock = threading.Lock()
        self._active: dict[str, dict[str, Any]] = {}
        self._last_lines_drawn = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False

    def start(self) -> None:
        if not self.is_tty:
            return
        self._thread = threading.Thread(target=self._loop, name="progress-ui", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        if self.is_tty:
            with self._lock:
                self._redraw_locked(final=True)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.refresh_interval):
            with self._lock:
                if not self._closed:
                    self._redraw_locked(final=False)

    def mark_active(
        self,
        item_key: str,
        label: str,
        dest: Path,
        tmp_dir: Path | None = None,
        expected_size: int | None = None,
        kind: str = "",
        attempt: int = 1,
    ) -> None:
        with self._lock:
            self._active[item_key] = {
                "label": label,
                "dest": dest,
                "tmp_dir": tmp_dir,
                "stem": dest.stem,
                "expected_size": expected_size,
                "kind": kind,
                "attempt": attempt,
                "started_at": time.monotonic(),
            }

    def mark_finished(
        self,
        item_key: str,
        done_items: int,
        bytes_downloaded: int = 0,
        failed: bool = False,
    ) -> None:
        with self._lock:
            self._active.pop(item_key, None)
            self.done_items = done_items
            if failed:
                self.failed_items += 1
            else:
                self.session_bytes += max(0, bytes_downloaded)

    def print_line(self, line: str) -> None:
        """Print a permanent plain-text log line without breaking the live progress block."""
        with self._lock:
            if self.is_tty and self._last_lines_drawn > 0:
                self._clear_locked()
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
            if self.is_tty and not self._closed:
                self._redraw_locked(final=False)

    def _clear_locked(self) -> None:
        if self._last_lines_drawn <= 0:
            return
        sys.stdout.write(f"\033[{self._last_lines_drawn}F\033[J")
        sys.stdout.flush()
        self._last_lines_drawn = 0

    def _build_lines_locked(self, final: bool = False) -> list[str]:
        cols = shutil.get_terminal_size((100, 24)).columns
        elapsed = max(0.001, time.monotonic() - self.started_at)
        session_done = max(0, self.done_items - self.initial_done)
        partial_bytes = 0
        worker_rows: list[str] = []

        active_items = list(self._active.values())
        for info in active_items:
            cur_b = _estimate_active_bytes(info["dest"], info["tmp_dir"], info["stem"])
            partial_bytes += cur_b
            if len(worker_rows) < self.max_worker_lines:
                exp = info.get("expected_size")
                retry_s = f" (try {info['attempt']})" if info["attempt"] > 1 else ""
                max_lbl = max(18, min(42, cols - 48))
                lbl = _truncate(info["label"], max_lbl)
                if exp and exp > 0:
                    wbar = render_bar(cur_b, exp, width=14, color=self.color, fill_color=_CYAN)
                    pct = min(100.0, (cur_b / exp) * 100.0)
                    worker_rows.append(
                        f"  ↳ {lbl:<{max_lbl}} [{wbar}] {pct:5.1f}% {fmt_bytes(cur_b)}/{fmt_bytes(exp)}{retry_s}"
                    )
                else:
                    spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(time.monotonic() * 8) % 10]
                    size_s = fmt_bytes(cur_b) if cur_b > 0 else "starting…"
                    worker_rows.append(f"  {spin} {lbl:<{max_lbl}} {size_s}{retry_s}")

        extra_workers = len(active_items) - len(worker_rows)
        if extra_workers > 0:
            worker_rows.append(f"  … and {extra_workers} more active worker(s)")

        rate_bps = (self.session_bytes + partial_bytes) / elapsed if not final else (self.session_bytes / elapsed)
        rate_fpm = (session_done / elapsed) * 60.0 if session_done > 0 else 0.0
        remaining = max(0, self.total_items - self.done_items)
        eta_sec = (remaining / (session_done / elapsed)) if session_done > 0 and remaining > 0 else None

        pct = (self.done_items / self.total_items * 100.0) if self.total_items > 0 else 0.0
        bar_w = max(18, min(32, cols - 68))
        bar = render_bar(
            self.done_items,
            self.total_items,
            width=bar_w,
            color=self.color,
            fill_color=_GREEN if self.failed_items == 0 else _YELLOW,
        )

        header = _c(f"[{self.chunk_id}]", _BOLD + _CYAN, self.color)
        stats = (
            f"{self.done_items}/{self.total_items} ({pct:5.1f}%) | "
            f"{format_rate(rate_bps)} | {rate_fpm:.1f} files/m | "
            f"elapsed {format_duration(elapsed)} | ETA {format_duration(eta_sec)}"
        )
        if self.failed_items:
            stats += _c(f" | fail {self.failed_items}", _RED, self.color)

        lines = [f"{header} [{bar}] {stats}"]
        if not final:
            lines.extend(worker_rows)
        return lines

    def _redraw_locked(self, final: bool = False) -> None:
        if not self.is_tty:
            return
        if self._last_lines_drawn > 0:
            self._clear_locked()
        lines = self._build_lines_locked(final=final)
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
        self._last_lines_drawn = len(lines) if not final else 0


def render_status_dashboard(
    state: ArchiveState,
    speaker_filter: str | None = None,
    use_color: bool | None = None,
    show_disk: bool = True,
) -> str:
    """Build a visual progress dashboard string for all configured milestones."""
    color = supports_color(use_color)
    chunks = state.manifest["chunks"]
    if speaker_filter == "prabhupada":
        chunks = [c for c in chunks if c["speaker"] == "Srila Prabhupada"]
    elif speaker_filter == "jps":
        chunks = [c for c in chunks if c["speaker"] == "Jayapataka Swami"]

    completed_map = state.load_completed_keys()
    cols = shutil.get_terminal_size((110, 24)).columns
    bar_w = 22 if cols >= 100 else 16

    rows: list[dict[str, Any]] = []
    ready_list: list[dict[str, Any]] = []
    partial_list: list[dict[str, Any]] = []
    active_details: list[str] = []

    total_chunks = len(chunks)
    done_chunks = 0
    total_cat_items = 0
    total_cat_done = 0
    total_known_bytes = 0

    by_speaker: dict[str, dict[str, int]] = {}

    for c in chunks:
        status = c["status"]
        total = c["total_audio_items"]
        done = c["completed_items"]
        staged_bytes = c["staging_bytes"]

        if status == "in_progress":
            cat = state.load_catalog(c["id"])
            if cat:
                total = len(cat["items"])
                done = sum(1 for it in cat["items"] if it["item_key"] in completed_map)
            _, staged_bytes = state.compute_staging_stats(c["id"])
            p_cnt, p_bytes = _scan_active_partials(state.get_staging_dir(c["id"]))
            if p_cnt > 0:
                active_details.append(f"{c['id']}: {p_cnt} in-flight file(s) ({fmt_bytes(p_bytes)} partial)")
        elif status == "ready_to_offload":
            ready_list.append(c)
        elif status == "completed_with_failures":
            partial_list.append(c)

        is_done_chunk = status in ("ready_to_offload", "completed_with_failures", "offloaded")
        if is_done_chunk:
            done_chunks += 1
        if total > 0:
            total_cat_items += total
            total_cat_done += done
        total_known_bytes += staged_bytes

        sp = c["speaker"]
        sp_stats = by_speaker.setdefault(
            sp,
            {"chunks_done": 0, "chunks_total": 0, "cat_done": 0, "cat_total": 0, "bytes": 0, "has_failures": 0},
        )
        sp_stats["chunks_total"] += 1
        if is_done_chunk:
            sp_stats["chunks_done"] += 1
        if status == "completed_with_failures":
            sp_stats["has_failures"] += 1
        sp_stats["cat_done"] += done
        sp_stats["cat_total"] += total
        sp_stats["bytes"] += staged_bytes

        rows.append({
            "chunk": c,
            "status": status,
            "done": done,
            "total": total,
            "bytes": staged_bytes,
            "size_str": fmt_bytes(staged_bytes) if staged_bytes else c["est_size"],
        })

    out: list[str] = []
    title = "=== sravanam_archives — Download Progress ==="
    out.append(_c(title, _BOLD, color))

    # Overall summary bars
    m_bar = render_bar(done_chunks, total_chunks, width=26, color=color, fill_color=_GREEN)
    m_pct = (done_chunks / total_chunks * 100.0) if total_chunks else 0.0
    out.append(
        f"Milestones  [{m_bar}] {m_pct:5.1f}%  ({done_chunks}/{total_chunks} complete)  |  "
        f"Downloaded: {total_known_bytes and fmt_bytes(total_known_bytes) or '0 B'}  |  "
        f"Ledger: {len(completed_map):,} items"
    )
    if total_cat_items > 0:
        i_bar = render_bar(total_cat_done, total_cat_items, width=26, color=color, fill_color=_CYAN)
        i_pct = (total_cat_done / total_cat_items * 100.0)
        out.append(
            f"Cataloged   [{i_bar}] {i_pct:5.1f}%  ({total_cat_done:,}/{total_cat_items:,} cataloged files)"
        )

    # Per-speaker bars
    if len(by_speaker) > 0:
        out.append("")
        for sp, st in by_speaker.items():
            sp_pct = (st["chunks_done"] / st["chunks_total"] * 100.0) if st["chunks_total"] else 0.0
            sp_bar = render_bar(
                st["chunks_done"],
                st["chunks_total"],
                width=18,
                color=color,
                fill_color=_GREEN if (st["chunks_done"] == st["chunks_total"] and not st["has_failures"]) else _YELLOW,
            )
            cat_info = f"{st['cat_done']:,}/{st['cat_total']:,} files" if st["cat_total"] else "not yet cataloged"
            out.append(
                f"  {sp:<18} [{sp_bar}] {sp_pct:5.1f}%  "
                f"({st['chunks_done']}/{st['chunks_total']} chunks, {cat_info}, {fmt_bytes(st['bytes'])})"
            )

    # Disk space bar
    if show_disk:
        try:
            du = shutil.disk_usage(state.root)
            used_pct = (du.used / du.total * 100.0) if du.total else 0.0
            d_color = _RED if du.free < 50 * 1024**3 else (_YELLOW if du.free < 100 * 1024**3 else _GREEN)
            d_bar = render_bar(du.used, du.total, width=18, color=color, fill_color=d_color)
            out.append(
                f"  {'Disk Free':<18} [{d_bar}] {used_pct:5.1f}% used  "
                f"({fmt_bytes(du.free)} free / {fmt_bytes(du.total)} total)"
            )
        except OSError:
            pass

    # Detailed milestone table
    out.append("")
    out.append(
        _c(
            f"{'CHUNK ID':<14} {'STATUS':<10} {'PROGRESS':<{bar_w + 9}} {'FILES':<11} {'SIZE':<16} {'DESCRIPTION'}",
            _BOLD,
            color,
        )
    )
    out.append("-" * min(max(98, cols), 124))

    for r in rows:
        c = r["chunk"]
        label, col_code = STATUS_META.get(r["status"], (r["status"].upper(), _GRAY))
        badge = _c(f"{label:<10}", col_code, color)
        if r["total"] > 0:
            pct = (r["done"] / r["total"]) * 100.0
            fill = _GREEN if r["status"] in ("offloaded", "ready_to_offload") else _YELLOW
            bar_str = f"[{render_bar(r['done'], r['total'], width=bar_w, color=color, fill_color=fill)}] {pct:5.1f}%"
            files_str = f"{r['done']}/{r['total']}"
        else:
            bar_str = f"[{render_bar(0, 0, width=bar_w, color=color)}]   --%"
            files_str = "-"
        out.append(
            f"{c['id']:<14} {badge} {bar_str} {files_str:<11} {r['size_str']:<16} {c['description']}"
        )

    if active_details:
        out.append("")
        out.append(_c("Active Downloads:", _BOLD + _YELLOW, color))
        for ad in active_details:
            out.append(f"  - {ad}")

    if partial_list:
        failure_history = state.load_failure_history()
        out.append("")
        out.append(_c("Completed with Failures (skipped by 'sync.py next'):", _BOLD + _YELLOW, color))
        for c in partial_list:
            stage_path = state.get_staging_dir(c["id"])
            folder_name = stage_path.name
            cat = state.load_catalog(c["id"])
            if cat:
                missing_keys = [it["item_key"] for it in cat["items"] if it["item_key"] not in completed_map]
                retryable_keys, permanent_map = state.chunk_failure_breakdown(
                    c["id"], missing_keys, history=failure_history
                )
                failed_cnt = len(missing_keys)
                breakdown = f"{len(permanent_map)} permanent, {len(retryable_keys)} retryable"
            else:
                failed_cnt = max(c.get("failed_items", 0), max(0, c["total_audio_items"] - c["completed_items"]))
                breakdown = "see state/failed.jsonl"
            out.append(
                f"  - {c['id']}: {c['completed_items']}/{c['total_audio_items']} downloaded, "
                f"{failed_cnt} failed ({breakdown}, {fmt_bytes(c['staging_bytes'])})"
            )
            out.append(f"    Retry: ./sync.py fetch {c['id']}  (or ./sync.py retry-all)")
            out.append(f"    Move : rsync -av --info=progress2 \"{stage_path}/\" \"/path/to/drive/{folder_name}/\"")
            out.append(f"    Mark : ./sync.py mark-offloaded {c['id']} --dest \"/path/to/drive/{folder_name}\"")

    if ready_list:
        out.append("")
        out.append(_c("Ready to Offload:", _BOLD + _CYAN, color))
        for c in ready_list:
            stage_path = state.get_staging_dir(c["id"])
            folder_name = stage_path.name
            out.append(f"  - {c['id']}: {stage_path} ({fmt_bytes(c['staging_bytes'])})")
            out.append(f"    Move: rsync -av --info=progress2 \"{stage_path}/\" \"/path/to/drive/{folder_name}/\"")
            out.append(f"    Mark: ./sync.py mark-offloaded {c['id']} --dest \"/path/to/drive/{folder_name}\"")

    nxt = state.next_pending_chunk()
    out.append("")
    if nxt:
        out.append(f"Next milestone: ./sync.py fetch {nxt['id']}  (or ./sync.py next)")
    elif partial_list:
        out.append(
            f"All configured milestones attempted ({len(partial_list)} with failures — "
            "run './sync.py fetch <chunk_id>' to retry)."
        )
    else:
        out.append("All configured milestones have been downloaded/offloaded.")

    return "\n".join(out)
