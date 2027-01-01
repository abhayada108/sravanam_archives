#!/usr/bin/env python3
"""Organize downloaded lectures into Option B thematic folders (date-first filenames), ID3 tags, M3U8 playlists, and offline INDEX.html."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dl_lib.organizer import organize_archive
from dl_lib.state import ArchiveState, fmt_bytes

ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build standalone Option B folder tree (YYYY-MM-DD_<VERSE>_<Title>), ID3 tags, .m3u8 playlists, and offline INDEX.html."
    )
    parser.add_argument(
        "--dest",
        default=str(ROOT / "ARCHIVE"),
        help="Destination root folder (default: ./ARCHIVE).",
    )
    parser.add_argument(
        "--speaker",
        choices=("all", "prabhupada", "jps"),
        default="all",
        help="Build archive for a single speaker (standalone root) or both together (default: all).",
    )
    parser.add_argument(
        "--mode",
        choices=("hardlink", "copy", "move"),
        default="hardlink",
        help="How to place files into --dest (default: hardlink; use copy with --tag-id3 for standalone/SSD builds).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Parallel workers for --mode copy/move (default: 4).",
    )
    parser.add_argument(
        "--extra-dir",
        action="append",
        default=[],
        help="Additional directory where offloaded chunks live (can pass multiple times).",
    )
    parser.add_argument(
        "--chunks",
        nargs="*",
        default=None,
        help="Optional specific chunk IDs to organize (default: all completed/ready chunks).",
    )
    parser.add_argument(
        "--include-in-progress",
        action="store_true",
        help="Also include already-verified files from currently in-progress chunks.",
    )
    parser.add_argument(
        "--tag-id3",
        action="store_true",
        help="Write Artist/Album/Year/Title ID3v2.3 tags via ffmpeg -c copy (requires --mode copy or move).",
    )
    parser.add_argument(
        "--refresh-cache",
        action="store_true",
        help="Re-fetch Vanisource + IDT verse/title metadata cache.",
    )
    args = parser.parse_args()

    state = ArchiveState(ROOT)
    result = organize_archive(
        state=state,
        dest_root=Path(args.dest).resolve(),
        mode=args.mode,
        speaker_scope=args.speaker,
        extra_roots=[Path(p).resolve() for p in args.extra_dir],
        include_in_progress=args.include_in_progress,
        tag_id3=args.tag_id3,
        refresh_cache=args.refresh_cache,
        chunk_filter=set(args.chunks) if args.chunks else None,
        workers=args.workers,
    )
    print(
        f"\nArchive organized cleanly:\n"
        f"  Destination : {result['dest_root']}\n"
        f"  Total files : {result['total_organized']} ({fmt_bytes(result['total_bytes'])})\n"
        f"  Placed now  : {result['placed_now']}\n"
        f"  Open browser: {result['dest_root']}/INDEX.html\n"
        f"  Playlists   : {result['dest_root']}/00_Playlists/\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
