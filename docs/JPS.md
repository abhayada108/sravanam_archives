# Jayapataka Swami Archive — Complete Method & Agent Guide

This document details how `sravanam_archives` downloads, verifies, normalizes, tags, and builds the standalone offline **`JAYAPATAKA_SWAMI_ARCHIVE/`**.

---

## 1. Sources & Milestone Chunks

| Chunk ID | Source | Scope | Items | Est. Size |
| :--- | :--- | :--- | ---: | ---: |
| `jps-idt-core` | ISKCON Desire Tree | English, Bengali, Hindi & Bhajans | 1,259 | `19.30 GiB` |
| `jps-arch-b1` | `jayapatakaswamiarchives.net` | Pages `1`–`10` (newest) | ~1,000 | `~30–35 GiB` |
| `jps-arch-b2` | `jayapatakaswamiarchives.net` | Pages `11`–`20` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b3` | `jayapatakaswamiarchives.net` | Pages `21`–`30` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b4` | `jayapatakaswamiarchives.net` | Pages `31`–`40` | ~1,000 | `~30–35 GiB` |
| `jps-arch-b5` | `jayapatakaswamiarchives.net` | Pages `41`–`55` (oldest back to 1980) | ~1,474 | `~45–50 GiB` |
| **Total** | | | **~6,730** | **`~185–210 GiB`** |

**Intentionally skipped:** Foreign-language translation folders on IDT (Italian, Thai, Tamil, etc.).

**Disk space tip:** Because `jps-arch-b1`..`b5` total **`~165–190 GiB`**, check free space via `./progress.py` (or `df -h .`) before each batch and offload completed chunks to an external SSD if local free space drops below `~100 GiB`.

---

## 2. Download Method (Technical Details)

All download logic lives in `dl_lib/sources.py` and `dl_lib/naming.py`, orchestrated by `sync.py`:

### A. ISKCON Desire Tree (`jps-idt-core`)
- Base: `https://audio.iskcondesiretree.com`
- Leaf folders configured in `MILESTONES` (`dl_lib/state.py`):
  - `/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/English_Lectures`
  - `/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/Bengali_Lectures`
  - `/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/Hindi_Lectures`
  - `/02_-_ISKCON_Swamis/ISKCON_Swamis_-_D_to_P/His_Holiness_Jayapataka_Swami/Bhajans`
- Uses Andromeda's playlist endpoint: `index.php?q=p&p=<url-encoded-folder>` (capped at 5,000 lines per query, so leaf subfolders are queried individually).
- Rewrites `http://audio.iskcondesiretree.com:443` → `https://audio.iskcondesiretree.com`.
- Normalizes staging filenames using `format_jps_idt_rel_path()` in `dl_lib/naming.py` (`YYYY/MM/YYYY-MM-DD_<Topic>.mp3`, avoiding collisions with `_2`, `_3` suffixes).
- Downloads via resumable `curl -C -`.

### B. `jayapatakaswamiarchives.net` (`jps-arch-b1`..`b5`)
- **Why standard downloads fail:**
  - Embedded `api.soundcloud.com/.../download?client_id=...` links return **`401 Unauthorized`**.
  - Python's default `urllib` User-Agent gets **`406 Not Acceptable`** (all HTML fetches use `curl`).
- **Working method (`build_jps_archives_catalog()` + `ytdlp_download_mp3()`):**
  1. Fetches listing pages `https://jayapatakaswamiarchives.net/?p=<page>` via `curl`.
  2. Extracts SoundCloud track IDs (`api.soundcloud.com/tracks/<ID>`) directly from listing blocks when present.
  3. Otherwise fetches the item detail `.html` page via `curl` (4 concurrent threads) and extracts either `api.soundcloud.com/tracks/<ID>` or `youtube.com/embed/<ID>`. Items with neither are counted as `skipped_no_audio`.
  4. Saves page-by-page catalog progress incrementally in `state/catalog/<chunk_id>.json` so cataloging can be interrupted and resumed cleanly.
  5. Formats staging paths with `format_jps_arch_rel_path()` (`YYYY/MM/YYYY-MM-DD_<Topic>_<scID|ytID>.mp3`).
  6. Downloads audio via `yt-dlp` (`http_mp3_0_0/bestaudio` for SoundCloud, `bestaudio/best` for YouTube) with `-x --audio-format mp3 --audio-quality 0` into `.tmp/` inside the staging folder, then atomically moves completed `.mp3` files into place and records them in `state/completed.jsonl`.

---

## 3. Step-by-Step Commands

```bash
# 1. Check progress & free disk space
./progress.py --speaker jps

# 2. (Optional) Pre-build catalog only before downloading
./sync.py fetch jps-arch-b1 --catalog-only

# 3. Download chunks one milestone at a time (live progress bars in terminal)
./sync.py fetch jps-idt-core --workers 4
./sync.py fetch jps-arch-b1 --workers 4
./sync.py fetch jps-arch-b2 --workers 4
./sync.py fetch jps-arch-b3 --workers 4
./sync.py fetch jps-arch-b4 --workers 4
./sync.py fetch jps-arch-b5 --workers 4

# 4. Monitor live in another terminal
./progress.py --speaker jps --watch 5

# 5. Offload completed raw chunk if local disk gets tight
rsync -av --info=progress2 "./staging/Jayapataka_Swami_IDT_English_Bengali_Hindi_Bhajans/" "/mnt/your-ssd/raw_jps/Jayapataka_Swami_IDT_English_Bengali_Hindi_Bhajans/"
./sync.py mark-offloaded jps-idt-core --dest "/mnt/your-ssd/raw_jps/Jayapataka_Swami_IDT_English_Bengali_Hindi_Bhajans"

# 6. Build final standalone archive on SSD with lossless ID3v2.3 tags & offline INDEX.html
./organize_archive.py \
  --dest "/mnt/your-ssd/JAYAPATAKA_SWAMI_ARCHIVE" \
  --speaker jps \
  --extra-dir "/mnt/your-ssd/raw_jps" \
  --mode copy \
  --tag-id3
```

*(Omit `--extra-dir` if all completed chunks are still inside `./staging/`.)*

---

## 4. Postprocessing, Categorization & `INDEX.html`

Handled by `dl_lib/metadata.py` (`resolve_jayapataka_swami()`) and `dl_lib/organizer.py`:

1. **Option B Folder Taxonomy (when `--speaker jps`):**
   - `01_Bhagavad_Gita/Ch_01..18`
   - `02_Srimad_Bhagavatam/Canto_01..12`
   - `03_Caitanya_Caritamrta/1_Adi`, `2_Madhya`, `3_Antya`
   - `04_Seminars_&_Festivals/` (festivals, Vyasa-puja, Gaura-purnima, parikrama, seminars, etc.)
   - `05_Darshans_&_Meetings/` (darshans, disciple meetings)
   - `06_General_Classes/`
   - `07_Bengali_&_Hindi_Classes/` (`Bengali/`, `Hindi/`)
   - `08_Bhajans/`
2. **Date-First Filenames:**
   - `YYYY-MM-DD_<TAG-OR-VERSE>_<Title>.mp3` (strips trailing `__slug_scID`/`ytID` suffixes for clean display and sorting).
3. **ID3v2.3 Tagging (`--mode copy --tag-id3`):**
   - Single-pass lossless `ffmpeg -c copy -map 0 -id3v2_version 3`.
   - Tags written: `artist` (`Jayapataka Swami`), `album_artist`, `album` (book + chapter/canto or category), `date`, `title`, `genre`.
4. **Standalone Deliverables:**
   - `INDEX.html`: self-contained offline HTML5 player with embedded `ARCHIVE_DATA` (no `fetch()`), single-speaker UI (hides Speaker filter/column), BG/SB/CC śāstra sub-filters, bidirectional Date & natural Verse sorting, auto-tick on full play + manual tick with date logging in `localStorage`, and `heard_log.json` Export/Import.
   - `00_Playlists/`: relative-path `.m3u8` playlists (`00_All_Chronological.m3u8`, `By_Year/*.m3u8`, `By_Scripture_&_Topic/*.m3u8`).
   - `archive_catalog.csv`: original-to-organized provenance mapping.
   - `README.md`: end-user guide inside the archive folder.

---

## 5. Guide for AI Agents Modifying the JPS Pipeline

- **Chunk config / page ranges:** Edit `jps-*` entries in `MILESTONES` inside `dl_lib/state.py`.
- **Scraping & `yt-dlp` logic:** `build_idt_catalog()`, `build_jps_archives_catalog()`, `ytdlp_download_mp3()`, and `fetch_milestone()` in `dl_lib/sources.py`.
- **Staging path normalization:** `abbreviate_scripture()`, `format_jps_arch_rel_path()`, and `format_jps_idt_rel_path()` in `dl_lib/naming.py`.
- **Option B categorization:** `resolve_jayapataka_swami()` and `parse_verse_tag()` in `dl_lib/metadata.py`.
- **ID3 tags, playlists & HTML UI:** `build_id3_tags()`, `_write_m3u8()`, and `_build_index_html()` in `dl_lib/organizer.py`.
- **Gotchas:**
  - Always keep `curl` for `jayapatakaswamiarchives.net` (do not switch to `urllib` — gets `406`).
  - Keep `yt-dlp` up to date if YouTube/SoundCloud change extractors.
  - Keep `all_audio_last_jps` / `all_audio_heard_jps` `localStorage` keys intact so existing users retain heard-log state.
  - Note: `organize_archive.py` still accepts `--chunks` if you want to build/test a subset (e.g., `--chunks jps-idt-core`) before the remaining batches finish.
