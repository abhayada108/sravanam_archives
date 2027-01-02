"""Atomic state, checkpointing, and milestone manifest management."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

MILESTONES: list[dict[str, Any]] = [
    {
        "id": "sp-yandex-q1",
        "staging_folder": "Srila_Prabhupada_Lectures_Unedited_Jan-Mar",
        "speaker": "Srila Prabhupada",
        "source": "yandex",
        "description": "Yandex SP Daily Unedited (Months 01-03)",
        "params": {"months": [1, 2, 3]},
        "est_size": "21.69 GiB (exact)",
    },
    {
        "id": "sp-yandex-q2",
        "staging_folder": "Srila_Prabhupada_Lectures_Unedited_Apr-Jun",
        "speaker": "Srila Prabhupada",
        "source": "yandex",
        "description": "Yandex SP Daily Unedited (Months 04-06)",
        "params": {"months": [4, 5, 6]},
        "est_size": "25.46 GiB (exact)",
    },
    {
        "id": "sp-yandex-q3",
        "staging_folder": "Srila_Prabhupada_Lectures_Unedited_Jul-Sep",
        "speaker": "Srila Prabhupada",
        "source": "yandex",
        "description": "Yandex SP Daily Unedited (Months 07-09)",
        "params": {"months": [7, 8, 9]},
        "est_size": "25.18 GiB (exact)",
    },
    {
        "id": "sp-yandex-q4",
        "staging_folder": "Srila_Prabhupada_Lectures_Unedited_Oct-Dec",
        "speaker": "Srila Prabhupada",
        "source": "yandex",
        "description": "Yandex SP Daily Unedited (Months 10-12)",
        "params": {"months": [10, 11, 12]},
        "est_size": "24.18 GiB (exact)",
    },
    {
        "id": "sp-idt-extra",
        "staging_folder": "Srila_Prabhupada_Bengali_Hindi_Bhajans_Japa",
        "speaker": "Srila Prabhupada",
        "source": "idt",
        "description": "IDT Bengali, Hindi, Bhajans & Japa",
        "params": {
            "folders": [
                "/01_-_Srila_Prabhupada/01_-_Lectures/02_-_Bengali",
                "/01_-_Srila_Prabhupada/01_-_Lectures/03_-_Hindi",
                "/01_-_Srila_Prabhupada/02_-_Bhajans",
                "/01_-_Srila_Prabhupada/03_-_Japa",
            ]
        },
        "est_size": "~1.05 GiB",
    },
    {
        "id": "jps-idt-core",
        "staging_folder": "Jayapataka_Swami_IDT_English_Bengali_Hindi_Bhajans",
        "speaker": "Jayapataka Swami",
        "source": "idt",
        "description": "IDT English, Bengali, Hindi & Bhajans",
        "params": {
            "folders": [
                "/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/English_Lectures",
                "/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/Bengali_Lectures",
                "/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/Hindi_Lectures",
                "/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/Bhajans",
            ]
        },
        "est_size": "~20.0 GiB",
    },
    {
        "id": "jps-arch-b1",
        "staging_folder": "Jayapataka_Swami_Archives_Pages_01-10",
        "speaker": "Jayapataka Swami",
        "source": "jps_archives",
        "description": "JPS Archives Pages 1-10 (newest)",
        "params": {"page_start": 1, "page_end": 10},
        "est_size": "~30-35 GiB",
    },
    {
        "id": "jps-arch-b2",
        "staging_folder": "Jayapataka_Swami_Archives_Pages_11-20",
        "speaker": "Jayapataka Swami",
        "source": "jps_archives",
        "description": "JPS Archives Pages 11-20",
        "params": {"page_start": 11, "page_end": 20},
        "est_size": "~30-35 GiB",
    },
    {
        "id": "jps-arch-b3",
        "staging_folder": "Jayapataka_Swami_Archives_Pages_21-30",
        "speaker": "Jayapataka Swami",
        "source": "jps_archives",
        "description": "JPS Archives Pages 21-30",
        "params": {"page_start": 21, "page_end": 30},
        "est_size": "~30-35 GiB",
    },
    {
        "id": "jps-arch-b4",
        "staging_folder": "Jayapataka_Swami_Archives_Pages_31-40",
        "speaker": "Jayapataka Swami",
        "source": "jps_archives",
        "description": "JPS Archives Pages 31-40",
        "params": {"page_start": 31, "page_end": 40},
        "est_size": "~30-35 GiB",
    },
    {
        "id": "jps-arch-b5",
        "staging_folder": "Jayapataka_Swami_Archives_Pages_41-55",
        "speaker": "Jayapataka Swami",
        "source": "jps_archives",
        "description": "JPS Archives Pages 41-55 (oldest back to 1980)",
        "params": {"page_start": 41, "page_end": 55},
        "est_size": "~45-50 GiB",
    },
]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def fmt_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


class ArchiveState:
    """Manages persistent checkpoint state across chunks and offloads."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.state_dir = root / "state"
        self.catalog_dir = self.state_dir / "catalog"
        self.staging_dir = root / "staging"
        self.logs_dir = root / "logs"
        self.manifest_path = self.state_dir / "manifest.json"
        self.manifest_lock = self.state_dir / "manifest.lock"
        self.completed_path = self.state_dir / "completed.jsonl"
        self.failed_path = self.state_dir / "failed.jsonl"
        self.milestones_log = self.logs_dir / "milestones.log"
        self._io_lock = threading.Lock()

        for d in (self.state_dir, self.catalog_dir, self.staging_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.manifest = self._load_or_init_manifest()

    @contextmanager
    def _lock_manifest(self) -> Iterator[None]:
        with open(self.manifest_lock, "w", encoding="utf-8") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)

    def _load_or_init_manifest(self) -> dict[str, Any]:
        if self.manifest_path.exists():
            with open(self.manifest_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            by_id = {c["id"]: c for c in data.get("chunks", [])}
            changed = False
            for m in MILESTONES:
                desired_stage = str(self.staging_dir / m["staging_folder"])
                if m["id"] not in by_id:
                    data["chunks"].append(self._new_chunk_entry(m))
                    changed = True
                else:
                    c = by_id[m["id"]]
                    if c.get("staging_path") != desired_stage:
                        old_dir = Path(c.get("staging_path") or (self.staging_dir / m["id"]))
                        new_dir = Path(desired_stage)
                        if old_dir.parent == self.staging_dir and old_dir.exists() and not new_dir.exists():
                            os.replace(old_dir, new_dir)
                        c["staging_path"] = desired_stage
                        changed = True
            if changed:
                atomic_write_json(self.manifest_path, data)
            return data

        data = {
            "version": 1,
            "created_at": utc_now(),
            "chunks": [self._new_chunk_entry(m) for m in MILESTONES],
        }
        atomic_write_json(self.manifest_path, data)
        return data

    def _new_chunk_entry(self, m: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": m["id"],
            "speaker": m["speaker"],
            "source": m["source"],
            "description": m["description"],
            "params": m["params"],
            "est_size": m["est_size"],
            "status": "pending",  # pending | in_progress | completed_with_failures | ready_to_offload | offloaded
            "catalog_complete": False,
            "total_audio_items": 0,
            "skipped_no_audio": 0,
            "completed_items": 0,
            "failed_items": 0,
            "staging_bytes": 0,
            "staging_path": str(self.staging_dir / m["staging_folder"]),
            "offloaded_to": None,
            "offloaded_at": None,
            "updated_at": None,
        }

    def save_manifest(self) -> None:
        with self._io_lock, self._lock_manifest():
            if self.manifest_path.exists():
                with open(self.manifest_path, "r", encoding="utf-8") as f:
                    disk = json.load(f)
                disk_by_id = {c["id"]: c for c in disk.get("chunks", [])}
                for c in self.manifest["chunks"]:
                    dc = disk_by_id.get(c["id"])
                    if dc and dc.get("updated_at") and (
                        not c.get("updated_at") or dc["updated_at"] > c["updated_at"]
                    ):
                        # Preserve newer updates written by another concurrent worker
                        disk_by_id[c["id"]] = dc
                    else:
                        disk_by_id[c["id"]] = c
                self.manifest["chunks"] = [disk_by_id[c["id"]] for c in self.manifest["chunks"]]
            atomic_write_json(self.manifest_path, self.manifest)

    def get_chunk(self, chunk_id: str) -> dict[str, Any]:
        for c in self.manifest["chunks"]:
            if c["id"] == chunk_id:
                return c
        valid = ", ".join(c["id"] for c in self.manifest["chunks"])
        raise KeyError(f"Unknown chunk '{chunk_id}'. Valid chunks: {valid}")

    def next_pending_chunk(self) -> dict[str, Any] | None:
        # Intentionally skips 'completed_with_failures' so './sync.py next' advances;
        # use './sync.py fetch <chunk_id>' to explicitly retry failed items.
        for status in ("in_progress", "pending"):
            for c in self.manifest["chunks"]:
                if c["status"] == status:
                    return c
        return None

    def load_completed_keys(self) -> dict[str, dict[str, Any]]:
        done: dict[str, dict[str, Any]] = {}
        if not self.completed_path.exists():
            return done
        with open(self.completed_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                done[rec["item_key"]] = rec
        return done

    def record_completed(self, rec: dict[str, Any]) -> None:
        with self._io_lock:
            append_jsonl(self.completed_path, rec)

    def record_failed(self, rec: dict[str, Any]) -> None:
        with self._io_lock:
            append_jsonl(self.failed_path, rec)

    def load_failure_history(self) -> dict[tuple[str, str], list[dict[str, Any]]]:
        """Load failed.jsonl grouped by (chunk_id, item_key) in chronological log order."""
        history: dict[tuple[str, str], list[dict[str, Any]]] = {}
        if not self.failed_path.exists():
            return history
        with open(self.failed_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                cid = rec.get("chunk_id")
                key = rec.get("item_key")
                if not cid or not key:
                    continue
                history.setdefault((cid, key), []).append(rec)
        return history

    @staticmethod
    def is_interrupt_error(error: str) -> bool:
        return "interrupted by user" in (error or "").lower()

    @classmethod
    def classify_failure_records(
        cls,
        records: list[dict[str, Any]],
        max_attempts: int = 3,
    ) -> tuple[bool, str, int]:
        """Decide from failure logs whether an item is permanently failed.

        Returns (is_permanent, reason, non_interrupt_count).
        """
        non_interrupt = [r for r in records if not cls.is_interrupt_error(str(r.get("error", "")))]
        count = len(non_interrupt)
        if count == 0:
            return False, "interrupted only", 0
        last_err = str(non_interrupt[-1].get("error", "")).strip()
        lower = last_err.lower()
        if count >= max(1, max_attempts):
            if any(
                tok in lower
                for tok in (
                    "video is unavailable",
                    "video unavailable",
                    "private video",
                    "has been removed",
                    "terminated",
                    "http 404",
                    "http 410",
                )
            ):
                category = "unavailable/removed"
            elif any(tok in lower for tok in ("sign in to confirm", "not a bot", "captcha")):
                category = "blocked/sign-in required"
            else:
                category = "repeated failures"
            short_err = last_err.replace("\n", " ")
            if len(short_err) > 120:
                short_err = short_err[:117] + "..."
            return True, f"{category} after {count} failed attempts (last: {short_err})", count
        return False, f"{count}/{max(1, max_attempts)} failed attempts", count

    def chunk_failure_breakdown(
        self,
        chunk_id: str,
        item_keys: list[str],
        max_attempts: int = 3,
        history: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Split a chunk's failed item keys into (retryable_keys, permanent_reasons)."""
        hist = history if history is not None else self.load_failure_history()
        retryable: list[str] = []
        permanent: dict[str, str] = {}
        for key in item_keys:
            recs = hist.get((chunk_id, key), [])
            is_perm, reason, _cnt = self.classify_failure_records(recs, max_attempts=max_attempts)
            if is_perm:
                permanent[key] = reason
            else:
                retryable.append(key)
        return retryable, permanent

    def catalog_path(self, chunk_id: str) -> Path:
        return self.catalog_dir / f"{chunk_id}.json"

    def load_catalog(self, chunk_id: str) -> dict[str, Any] | None:
        p = self.catalog_path(chunk_id)
        if not p.exists():
            return None
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_catalog(self, chunk_id: str, data: dict[str, Any]) -> None:
        atomic_write_json(self.catalog_path(chunk_id), data)

    def get_staging_dir(self, chunk_id: str) -> Path:
        chunk = self.get_chunk(chunk_id)
        folder = Path(chunk["staging_path"]).name if chunk.get("staging_path") else chunk_id
        return self.staging_dir / folder

    def compute_staging_stats(self, chunk_id: str) -> tuple[int, int]:
        stage = self.get_staging_dir(chunk_id)
        if not stage.exists():
            return 0, 0
        count = 0
        total_bytes = 0
        for root_dir, dirs, files in os.walk(stage):
            dirs[:] = [d for d in dirs if d != ".tmp"]
            for name in files:
                if name.endswith(".part"):
                    continue
                fp = Path(root_dir) / name
                count += 1
                total_bytes += fp.stat().st_size
        return count, total_bytes

    def log_milestone(self, text: str) -> None:
        with open(self.milestones_log, "a", encoding="utf-8") as f:
            f.write(text.rstrip() + "\n\n")

    def mark_offloaded(self, chunk_id: str, dest: str, keep_local: bool = False) -> dict[str, Any]:
        chunk = self.get_chunk(chunk_id)
        if chunk["status"] == "offloaded":
            return chunk
        stage = self.get_staging_dir(chunk_id)
        file_count, total_bytes = self.compute_staging_stats(chunk_id)
        if not keep_local and stage.exists():
            shutil.rmtree(stage)
        chunk["status"] = "offloaded"
        chunk["offloaded_to"] = dest
        chunk["offloaded_at"] = utc_now()
        chunk["updated_at"] = utc_now()
        if file_count > 0:
            chunk["staging_bytes"] = total_bytes
        self.save_manifest()
        self.log_milestone(
            f"[{utc_now()}] OFFLOADED {chunk_id} -> {dest} "
            f"(files={chunk['completed_items']}, size={fmt_bytes(chunk['staging_bytes'])}, "
            f"local_deleted={not keep_local})"
        )
        return chunk
