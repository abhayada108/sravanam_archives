#!/usr/bin/env python3
"""Checkpointable milestone downloader & offload tracker for Srila Prabhupada and Jayapataka Swami lectures."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dl_lib.progress import render_status_dashboard
from dl_lib.sources import fetch_milestone, retry_all_failures
from dl_lib.state import ArchiveState

ROOT = Path(__file__).resolve().parent


def print_status(state: ArchiveState) -> None:
    print("\n" + render_status_dashboard(state) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Checkpointable milestone audio archive downloader for Srila Prabhupada & Jayapataka Swami."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show all milestones, progress bars, and chunks ready to offload.")

    p_next = sub.add_parser("next", help="Download the next pending/in-progress milestone and stop.")
    p_next.add_argument("--limit", type=int, default=None, help="Download at most N new files (for testing).")
    p_next.add_argument("--workers", type=int, default=4, help="Parallel download workers (default: 4).")
    p_next.add_argument("--catalog-only", action="store_true", help="Only build/cache the item catalog.")
    p_next.add_argument("--no-progress", action="store_true", help="Disable live terminal progress bars.")

    p_fetch = sub.add_parser("fetch", help="Download a specific milestone chunk and stop when done.")
    p_fetch.add_argument("chunk_id", help="Milestone chunk ID (see 'status').")
    p_fetch.add_argument("--limit", type=int, default=None, help="Download at most N new files (for testing).")
    p_fetch.add_argument("--workers", type=int, default=4, help="Parallel download workers (default: 4).")
    p_fetch.add_argument("--catalog-only", action="store_true", help="Only build/cache the item catalog.")
    p_fetch.add_argument("--no-progress", action="store_true", help="Disable live terminal progress bars.")

    p_retry = sub.add_parser(
        "retry-all",
        help="Retry failed items across all completed_with_failures chunks, skipping permanent failures from logs.",
    )
    p_retry.add_argument("--workers", type=int, default=4, help="Parallel download workers (default: 4).")
    p_retry.add_argument("--no-progress", action="store_true", help="Disable live terminal progress bars.")
    p_retry.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="Non-interrupt failed attempts in state/failed.jsonl before classifying as permanent (default: 3).",
    )
    p_retry.add_argument(
        "--include-permanent",
        action="store_true",
        help="Force retry of items already classified as permanent failures.",
    )

    p_off = sub.add_parser("mark-offloaded", help="Record a chunk as moved to persistent storage and clean staging.")
    p_off.add_argument("chunk_id", help="Milestone chunk ID.")
    p_off.add_argument("--dest", required=True, help="Destination path where the chunk was saved on your drive.")
    p_off.add_argument("--keep-local", action="store_true", help="Keep local staging files instead of deleting them.")

    args = parser.parse_args()
    state = ArchiveState(ROOT)

    if args.cmd == "status":
        print_status(state)
        return 0

    if args.cmd == "next":
        nxt = state.next_pending_chunk()
        if not nxt:
            print("No pending or in-progress milestones left.")
            print_status(state)
            return 0
        fetch_milestone(
            state,
            nxt["id"],
            limit=args.limit,
            catalog_only=args.catalog_only,
            workers=args.workers,
            show_progress=not args.no_progress,
        )
        return 0

    if args.cmd == "fetch":
        fetch_milestone(
            state,
            args.chunk_id,
            limit=args.limit,
            catalog_only=args.catalog_only,
            workers=args.workers,
            show_progress=not args.no_progress,
        )
        return 0

    if args.cmd == "retry-all":
        retry_all_failures(
            state,
            workers=args.workers,
            show_progress=not args.no_progress,
            max_attempts=args.max_attempts,
            include_permanent=args.include_permanent,
        )
        return 0

    if args.cmd == "mark-offloaded":
        chunk = state.mark_offloaded(args.chunk_id, dest=args.dest, keep_local=args.keep_local)
        print(f"Marked '{chunk['id']}' as offloaded -> {chunk['offloaded_to']}")
        print_status(state)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
