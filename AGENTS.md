# AGENTS.md — Guide for Future Coding Agents

`sravanam_archives` downloads, verifies, and organizes the complete **essential** lecture & bhajan audio archives of **Srila Prabhupada** and **Jayapataka Swami** into standalone, zero-dependency offline archives (`SRILA_PRABHUPADA_ARCHIVE/` and `JAYAPATAKA_SWAMI_ARCHIVE/`).

See also:
- [docs/PRABHUPADA.md](docs/PRABHUPADA.md) — Prabhupada sources, enrichment, folder taxonomy & HTML setup
- [docs/JPS.md](docs/JPS.md) — Jayapataka Swami sources, scraping rules, folder taxonomy & HTML setup
- [README.md](README.md) — User workflow, CLI requirements & disk space table

---

## 1. User Preferences & Locked Decisions

- **Scope:** Essential sets only (`sp-yandex-q1`..`q4`, `sp-idt-extra`, `jps-idt-core`, `jps-arch-b1`..`b5`). Skip Prabhupada IDT English `Month_wise`/`Topic_wise` (redundant with Yandex unedited) and skip foreign-language voiceover translation folders (`04_-_Translation`, JPS Italian/Thai/Tamil/etc.).
- **Zero Python `pip` deps:** Everything must remain **Python 3.10+ standard library only** (`curl`, `yt-dlp`, `ffmpeg`, `rsync` are external CLI tools).
- **Terminal Progress UI:**
  - `sync.py next` / `sync.py fetch` render live Unicode progress bars via `dl_lib/progress.py` (`LiveDownloadTracker`) when running in a TTY, and fall back to plain-text lines when redirected/piped or when `--no-progress` is passed.
  - `progress.py` is the standalone dashboard script (`--watch`, `--speaker`, `--no-color`, `--no-disk`) and `sync.py status` uses the same `render_status_dashboard()` function.
  - `dl_lib/organizer.py` prints a progress bar during file placement/tagging when running in a TTY.
- **Checkpointing & Milestones:** Every download chunk is a **milestone** (`./sync.py next` or `./sync.py fetch <chunk_id>`). Stop after each milestone and report what is `ready_to_offload`.
- **Disk / Offload Workflow:** The user offloads completed chunks to an external SSD periodically. Never delete `state/completed.jsonl` or `state/manifest.json` — `completed.jsonl` is the permanent deduplication ledger across offloads. Both `state/`, `staging/`, and `logs/` are `.gitignore`d.
- **Organization Scheme (Option B + Date-First):**
  - Physical folders: **Thematic / Scripture hierarchy** (`01_Bhagavad_Gita/Ch_01..18`, `02_Srimad_Bhagavatam/Canto_01..12`, `03_Caitanya_Caritamrta/1_Adi..3_Antya`, `05_Morning_Walks`, `06_Room_Conversations`, etc., per speaker root).
  - Filenames: **Date-first** with zero-padded verse/type tags: `YYYY-MM-DD_<TAG-OR-VERSE>_<Title>.mp3`.
  - **Standalone deliverables** (must work without Antigravity or Python, built per speaker via `--speaker prabhupada` / `--speaker jps`):
    - `00_Playlists/` — relative-path `.m3u8` playlists (`00_All_Chronological.m3u8`, `By_Year/*.m3u8`, `By_Scripture_&_Topic/*.m3u8`)
    - `INDEX.html` — self-contained offline HTML5 player & instant search (embedded `ARCHIVE_DATA` JS array, no `fetch()`, works over `file://`; single-speaker mode hides Speaker dropdown/column; includes BG/SB/CC śāstra sub-filters, bidirectional Date & natural Verse sorting, auto-tick on full play + manual tick with date logging in `localStorage` + `heard_log.json` Export/Import)
    - `archive_catalog.csv` — full provenance table (`original_file` → `organized_path`)
    - `README.md` — archive usage guide inside the output folder
    - **ID3v2.3 metadata (`--mode copy --tag-id3`):** Single-pass `ffmpeg -c copy -id3v2_version 3` tagging `artist`, `album_artist`, `album` (book + chapter), `date`, `title`, and `genre`.
    - **Local extras:** If `NOD lectures/` exists at workspace root, `organize_archive.py` automatically includes it under `04_Other_Scriptures/Nectar_of_Devotion/Curated_Series/` for Prabhupada builds.

---

## 2. Architecture & File Map

| File / Dir | Role |
| :--- | :--- |
| `sync.py` | CLI for milestone downloading & offload tracking (`status`, `next`, `fetch`, `mark-offloaded`) |
| `progress.py` | Standalone visual progress bar dashboard (`--watch`, `--speaker`, `--no-color`, `--no-disk`) |
| `organize_archive.py` | CLI to build the Option B tree, `.m3u8` playlists, `archive_catalog.csv`, ID3 tags, and `INDEX.html` |
| `dl_lib/state.py` | `MILESTONES` definitions, atomic JSON writes, `fcntl.flock` manifest locking, `completed.jsonl` / `failed.jsonl`, offload accounting |
| `dl_lib/progress.py` | Stdlib-only ANSI Unicode progress bars, `LiveDownloadTracker`, and `render_status_dashboard()` |
| `dl_lib/sources.py` | Checkpointed catalogers & parallel/resumable downloaders (`YandexClient`, `curl_download_resumable`, `ytdlp_download_mp3`) |
| `dl_lib/metadata.py` | Fetches & caches `state/metadata_cache.json` (Vanisource MediaWiki API + IDT English index) and resolves zero-padded verse/topic tags |
| `dl_lib/naming.py` | Chronological & scripture filename formatters (used during JPS cataloging) |
| `dl_lib/organizer.py` | Places files (`hardlink`/`copy`/`move`), writes `.m3u8` playlists, `archive_catalog.csv`, `INDEX.html`, optional `ffmpeg` ID3 tags |
| `state/` *(gitignored)* | `manifest.json`, `catalog/<chunk>.json`, `completed.jsonl`, `failed.jsonl`, `metadata_cache.json` |
| `staging/` *(gitignored)* | Active/completed raw chunk folders waiting for offload |
| `logs/` *(gitignored)* | `milestones.log` and `<chunk_id>.log` |

---

## 3. Critical Technical Gotchas (Do Not Break These)

1. **Check for running processes before modifying code or `staging/`:**
   Always run `ps aux | grep -E "sync\.py|organize_archive"` and `./progress.py`. Never touch `in_progress` `.part` or `.tmp` files.
2. **Yandex Disk (`sp-yandex-q1`..`q4`):**
   - Public API signed `href` URLs expire. Always resolve a fresh `href` right before downloading (already implemented in `sources.py`).
   - Yandex resets TLS (`curl (35)`) or stalls half-open sockets if not guarded. Keep `--retry-all-errors --speed-limit 1024 --speed-time 30 --max-time 300` + Python `subprocess.run(..., timeout=330)` + MD5 check.
   - Use `--workers 4` to `8` (`./sync.py next --workers 8`).
3. **ISKCON Desire Tree (`sp-idt-extra`, `jps-idt-core`):**
   - Directory URLs serve an empty Wimpy JS page to `wget -r`. Always use Andromeda's playlist endpoint `index.php?q=p&p=<folder>` and rewrite `http://audio.iskcondesiretree.com:443` → `https://audio.iskcondesiretree.com`.
   - Andromeda caps `q=p` at 5,000 lines, so always query leaf subfolders (already configured in `MILESTONES`).
4. **Jayapataka Swami Archives (`jps-arch-b1`..`b5`):**
   - Built-in `api.soundcloud.com/.../download?client_id=...` links on the site return `401 Unauthorized`.
   - Python's default `urllib` User-Agent gets `406 Not Acceptable` (use `curl`).
   - Working method (implemented in `sources.py`): parse `api.soundcloud.com/tracks/<ID>` from listing pages (or `youtube.com/embed/<ID>` from detail `.html` pages) and download via `yt-dlp`.
   - Note: `jps-arch-b1`..`b5` total `~165–190 GiB`. Watch free disk space (`./progress.py` or `df -h .`).
5. **Reorganizing after offloading:**
   If some chunks were already moved to an external drive and deleted from `staging/`, pass `--extra-dir "/path/to/drive"` to `organize_archive.py` so it locates all offloaded files alongside remaining `staging/` files.
6. **Hardlinks vs `--tag-id3`:**
   `organize_archive.py --tag-id3` intentionally skips tagging when `--mode hardlink` is used (so raw `staging/` files aren't mutated). Run `--mode copy --tag-id3 --dest "/mnt/ssd/..."` for standalone SSD builds.
7. **Browser `localStorage` keys in `INDEX.html`:**
   `dl_lib/organizer.py` intentionally uses `all_audio_last_<scope>` and `all_audio_heard_<scope>`. Do **not** rename those keys without migrating existing user `localStorage` / `heard_log.json` data.
8. **Git safety:**
   Never commit `staging/`, `state/`, `logs/`, `*.mp3`, or `TODO.md`. `state/failed.jsonl` may contain expired signed URLs and `state/manifest.json` stores machine-specific absolute paths.

---

## 4. Common Agent Commands

```bash
# Visual progress dashboard (one-shot or live watch)
./progress.py
./progress.py --watch 5

# Check active worker processes
ps aux | grep -E "sync\.py|organize_archive" | grep -v grep

# Resume or start next milestone (stops automatically at milestone end)
python3 -u ./sync.py next --workers 8

# Check live log for a chunk
tail -n 30 logs/sp-yandex-q4.log

# Build final standalone copies onto external SSD with ID3v2.3 tags
./organize_archive.py --dest "/mnt/your-ssd/SRILA_PRABHUPADA_ARCHIVE" --speaker prabhupada --mode copy --tag-id3
./organize_archive.py --dest "/mnt/your-ssd/JAYAPATAKA_SWAMI_ARCHIVE" --speaker jps --mode copy --tag-id3

# Mark a chunk offloaded after rsyncing raw staging/ to drive
./sync.py mark-offloaded <chunk_id> --dest "/mnt/drive/<folder>"
```
