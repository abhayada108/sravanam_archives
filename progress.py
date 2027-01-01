#!/usr/bin/env python3
"""Visual progress bar dashboard for sravanam_archives downloads & disk usage."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from dl_lib.progress import render_status_dashboard, supports_color
from dl_lib.state import ArchiveState

ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Show terminal progress bars for Srila Prabhupada & Jayapataka Swami archive downloads."
    )
    parser.add_argument(
        "--speaker",
        choices=("all", "prabhupada", "jps"),
        default="all",
        help="Filter progress view to one speaker (default: all).",
    )
    parser.add_argument(
        "--watch",
        nargs="?",
        const=5.0,
        type=float,
        default=None,
        metavar="SECONDS",
        help="Continuously refresh the dashboard every N seconds (default: 5 when flag given).",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI colors.",
    )
    parser.add_argument(
        "--no-disk",
        action="store_true",
        help="Hide the local disk free-space bar.",
    )
    args = parser.parse_args()

    state = ArchiveState(ROOT)
    speaker_filter = None if args.speaker == "all" else args.speaker
    use_color = False if args.no_color else supports_color()

    if args.watch is None:
        print(
            render_status_dashboard(
                state,
                speaker_filter=speaker_filter,
                use_color=use_color,
                show_disk=not args.no_disk,
            )
        )
        return 0

    interval = max(1.0, args.watch)
    try:
        while True:
            state = ArchiveState(ROOT)
            if sys.stdout.isatty():
                sys.stdout.write("\033[2J\033[H")
            print(
                render_status_dashboard(
                    state,
                    speaker_filter=speaker_filter,
                    use_color=use_color,
                    show_disk=not args.no_disk,
                )
            )
            print(f"\nRefreshing every {interval:.0f}s (Ctrl+C to exit)…", flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped watching.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
