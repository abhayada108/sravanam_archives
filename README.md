# sravanam_archives

Checkpointable, resumable milestone downloader and standalone offline archive builder for the **essential** lecture & bhajan archives of:

1. **His Divine Grace A.C. Bhaktivedanta Swami Prabhupada**
2. **His Holiness Jayapataka Swami**

Each milestone downloads one chunk at a time with **live terminal progress bars**, verifies every file, tracks permanent completion across offloads in a local ledger (`state/completed.jsonl`), and builds a zero-dependency offline archive with:

- Thematic / scripture folders + date-first filenames (`YYYY-MM-DD_<VERSE-OR-TAG>_<Title>.mp3`)
- Lossless **ID3v2.3** tags (`artist`, `album_artist`, `album`, `date`, `title`, `genre`)
- Relative-path `.m3u8` playlists (`00_Playlists/`)
- Full provenance CSV (`archive_catalog.csv`)
- Self-contained offline player & instant search (`INDEX.html`, works over `file://` with no server or internet)

> **Detailed Guides:**
> - **Srila Prabhupada:** [docs/PRABHUPADA.md](docs/PRABHUPADA.md)
> - **Jayapataka Swami:** [docs/JPS.md](docs/JPS.md)
> - **AI Coding Agents:** [AGENTS.md](AGENTS.md)

---

## Requirements

### Software Dependencies

**Zero Python `pip` packages** — all scripts use the **Python 3.10+ standard library only**. See [requirements.txt](requirements.txt) for details.

Required system CLI tools:

| Tool | Purpose |
| :--- | :--- |
| `python3` (`>= 3.10`) | Core downloader, progress UI, organizer, metadata enrichment, and `INDEX.html` generator |
| `curl` | Resumable byte-range downloads (`-C -`) and Yandex / IDT / JPS HTTP requests |
| `yt-dlp` | SoundCloud and YouTube track extraction for `jayapatakaswamiarchives.net` |
| `ffmpeg` | Audio extraction (used by `yt-dlp`) and lossless ID3v2.3 metadata tagging (`-c copy`) |
| `rsync` | Recommended for safely offloading completed chunks to external drives |

Verify everything is installed:

```bash
which python3 curl yt-dlp ffmpeg rsync
python3 --version && yt-dlp --version && ffmpeg -version | head -n 1
```

### Disk Space Requirements

You can either store everything on one large drive or **offload chunk-by-chunk** to an external SSD so your local machine only needs room for the single largest chunk.

| Archive / Scope | Chunks | Est. Final Size | Min Local Staging (if offloading per chunk) |
| :--- | :--- | ---: | ---: |
| **Srila Prabhupada** | `sp-yandex-q1..q4`, `sp-idt-extra` (+ optional 40 NOD files) | **`~98.5 GiB`** | **`~26 GiB`** |
| **Jayapataka Swami** | `jps-idt-core`, `jps-arch-b1..b5` | **`~185–210 GiB`** | **`~50 GiB`** |
| **Both Combined** | All 11 milestones | **`~285–310 GiB`** | **`~50 GiB`** |

> **Important space notes:**
> - **Building on the same filesystem with `--mode hardlink`** uses **`~0 GiB` extra space** (does **not** apply `--tag-id3`).
> - **Building with `--mode copy --tag-id3` directly onto an external SSD** (`--dest /mnt/ssd/...`) writes straight to the SSD and avoids doubling local disk usage.
> - **Building with `--mode copy --tag-id3` on the same disk as `staging/`** temporarily requires **`~2×`** the archive size until raw `staging/` folders are offloaded/deleted.

### All Milestone Chunks (Essential Set)

| Chunk ID | Speaker | Source | Items | Size |
| :--- | :--- | :--- | ---: | ---: |
| `sp-yandex-q1` | Srila Prabhupada | Yandex `SP Daily` Unedited (Months `01`–`03`) | 903 | `21.69 GiB` |
| `sp-yandex-q2` | Srila Prabhupada | Yandex `SP Daily` Unedited (Months `04`–`06`) | 968 | `25.45 GiB` |
| `sp-yandex-q3` | Srila Prabhupada | Yandex `SP Daily` Unedited (Months `07`–`09`) | 949 | `25.17 GiB` |
| `sp-yandex-q4` | Srila Prabhupada | Yandex `SP Daily` Unedited (Months `10`–`12`) | 921 | `24.18 GiB` |
| `sp-idt-extra` | Srila Prabhupada | IDT Bengali, Hindi, Bhajans & Japa | 293 | `1.13 GiB` |
| `jps-idt-core` | Jayapataka Swami | IDT English, Bengali, Hindi & Bhajans | 1,259 | `19.30 GiB` |
| `jps-arch-b1` | Jayapataka Swami | `jayapatakaswamiarchives.net` Pages `1`–`10` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b2` | Jayapataka Swami | `jayapatakaswamiarchives.net` Pages `11`–`20` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b3` | Jayapataka Swami | `jayapatakaswamiarchives.net` Pages `21`–`30` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b4` | Jayapataka Swami | `jayapatakaswamiarchives.net` Pages `31`–`40` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b5` | Jayapataka Swami | `jayapatakaswamiarchives.net` Pages `41`–`55` | ~1,474 | `~45–50 GiB` |

---

## Setup (SSH Clone)

```bash
git clone git@github.com:abhayada108/sravanam_archives.git
cd sravanam_archives
chmod +x sync.py progress.py organize_archive.py
```

---

## Monitoring Progress (`progress.py`)

Use the standalone `progress.py` script at any time to check milestone completion, per-speaker progress bars, active in-flight `.part`/`.tmp` downloads, free disk space, and offload readiness:

```bash
# Snapshot dashboard with progress bars
./progress.py

# Live auto-refreshing dashboard every 5 seconds (Ctrl+C to exit)
./progress.py --watch

# Filter to one speaker or custom refresh interval
./progress.py --speaker prabhupada
./progress.py --speaker jps --watch 10

# Plain text output (no ANSI colors)
./progress.py --no-color
```

`./sync.py status` renders the same progress bar dashboard.

---

## Daily Download Workflow (`sync.py`)

When running interactively in a terminal, `sync.py` renders **live Unicode progress bars** showing:
- Overall milestone bar (`done/total` files, `%`, transfer rate, files/min, elapsed time, ETA)
- Per-worker in-flight progress (`.part` byte bar when exact size is known, or spinner + live size for `yt-dlp`/IDT)
- Non-TTY runs (e.g., redirected to a log file) automatically fall back to clean plain-text lines without ANSI escape codes.

### 1. Download the next milestone (stops automatically at milestone end)

```bash
./sync.py next                 # 4 parallel workers (default)
./sync.py next --workers 8     # recommended for Yandex Disk
```

Or target a specific chunk:

```bash
./sync.py fetch sp-yandex-q1 --workers 8
./sync.py fetch jps-idt-core --workers 4
./sync.py fetch jps-arch-b1 --workers 4
```

Useful flags:
- `--limit N` — download at most `N` new items (useful for testing)
- `--catalog-only` — build/cache `state/catalog/<chunk_id>.json` without downloading audio
- `--no-progress` — disable the live in-place terminal progress bar

### 2. Pause / Resume anytime

Press `Ctrl+C` (or send `SIGTERM`) at any point. Catalog caches, `.part` files, and `state/completed.jsonl` are preserved safely. Re-run the exact same `./sync.py next` or `./sync.py fetch <chunk_id>` command to resume.

### 3. Offload a completed chunk to an external drive

```bash
rsync -av --info=progress2 "./staging/<folder>/" "/mnt/your-ssd/<folder>/"
./sync.py mark-offloaded <chunk_id> --dest "/mnt/your-ssd/<folder>"
```

Use `--keep-local` if you want to keep the local `staging/` copy after recording the offload.

---

## Postprocessing & Standalone `INDEX.html` (`organize_archive.py`)

Build self-contained archives per speaker (or combined with `--speaker all`). During placement/copying/tagging, the script displays a terminal progress bar.

```bash
# Srila Prabhupada standalone archive onto external SSD with ID3v2.3 tags
./organize_archive.py \
  --dest "/mnt/your-ssd/SRILA_PRABHUPADA_ARCHIVE" \
  --speaker prabhupada \
  --mode copy \
  --tag-id3

# Jayapataka Swami standalone archive onto external SSD with ID3v2.3 tags
./organize_archive.py \
  --dest "/mnt/your-ssd/JAYAPATAKA_SWAMI_ARCHIVE" \
  --speaker jps \
  --mode copy \
  --tag-id3

# Local hardlinked preview (0 extra disk space, skips ID3 tagging)
./organize_archive.py --dest "./ARCHIVE" --mode hardlink
```

If some chunks were already offloaded off `staging/`, pass `--extra-dir "/path/to/offloaded/chunks"` (can be repeated).

Each generated archive includes:
- `INDEX.html` — self-contained offline HTML5 player, instant search, śāstra/chapter sub-filters, bidirectional Date & natural Verse sorting, and `localStorage` + `heard_log.json` listening tracker
- `00_Playlists/` — relative-path `.m3u8` playlists (`00_All_Chronological.m3u8`, `By_Year/`, `By_Scripture_&_Topic/`)
- `archive_catalog.csv` — full original-to-organized provenance mapping
- `README.md` — end-user playback instructions

---

## Repository Structure

```text
sravanam_archives/
├── sync.py                 # Milestone downloader & offload CLI (with live progress bars)
├── progress.py             # Standalone progress bar dashboard (--watch, --speaker)
├── organize_archive.py     # Option B tree, ID3v2.3 tags, .m3u8 playlists & INDEX.html builder
├── requirements.txt        # Stdlib-only note & system CLI dependencies
├── README.md               # This file
├── AGENTS.md               # Guide, invariants & gotchas for AI coding agents
├── docs/
│   ├── PRABHUPADA.md       # Full Srila Prabhupada download & postprocessing method
│   └── JPS.md              # Full Jayapataka Swami download & postprocessing method
└── dl_lib/
    ├── __init__.py
    ├── state.py            # Milestone definitions, atomic manifest & completed.jsonl ledger
    ├── progress.py         # Stdlib-only Unicode ANSI progress bars & dashboard renderer
    ├── sources.py          # Checkpointed catalogers & resumable downloaders
    ├── metadata.py         # Vanisource + IDT verse/topic enrichment & cache
    ├── naming.py           # Chronological & scripture filename formatters
    └── organizer.py        # Placement, ID3v2.3 tagging, .m3u8 & embedded INDEX.html generator
```

> Local runtime directories (`staging/`, `state/`, `logs/`, generated `ARCHIVE/` / `SRILA_PRABHUPADA_ARCHIVE/` / `JAYAPATAKA_SWAMI_ARCHIVE/`) are gitignored so large media files, machine paths, and local run logs never enter git history. **Never delete `state/completed.jsonl` or `state/manifest.json` on disk** — they are your permanent deduplication ledger across offloads.
