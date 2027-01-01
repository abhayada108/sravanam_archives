# Srila Prabhupada Archive — Complete Method & Agent Guide

This document details how `sravanam_archives` downloads, verifies, enriches, tags, and builds the standalone offline **`SRILA_PRABHUPADA_ARCHIVE/`** (complete essential set + optional curated Nectar of Devotion lectures).

---

## 1. Sources & Milestone Chunks

| Chunk ID | Source | Scope | Files | Size |
| :--- | :--- | :--- | ---: | ---: |
| `sp-yandex-q1` | Yandex Disk `SP Daily` | Unedited Months `01`–`03` | 903 | `21.69 GiB` |
| `sp-yandex-q2` | Yandex Disk `SP Daily` | Unedited Months `04`–`06` | 968 | `25.45 GiB` |
| `sp-yandex-q3` | Yandex Disk `SP Daily` | Unedited Months `07`–`09` | 949 | `25.17 GiB` |
| `sp-yandex-q4` | Yandex Disk `SP Daily` | Unedited Months `10`–`12` | 921 | `24.18 GiB` |
| `sp-idt-extra` | ISKCON Desire Tree | Bengali, Hindi, Bhajans & Japa | 293 | `1.13 GiB` |
| *(optional local)* | `NOD lectures/` | Curated Nectar of Devotion MP3s | 40 | `~0.79 GiB` |
| **Total** | | | **4,074** | **`~98.41 GiB`** |

**Intentionally skipped:** IDT English `Month_wise/` and `Topic_wise/` (redundant with the unedited Yandex Disk archive) and foreign-language voiceover translation folders (`04_-_Translation`).

---

## 2. Download Method (Technical Details)

All download logic lives in `dl_lib/sources.py`, orchestrated by `sync.py`:

### A. Yandex Disk (`sp-yandex-q1`..`q4`)
- Public key: `https://disk.yandex.com/d/-fFAOT44_FE9jg`
- Cataloger: `build_yandex_catalog()` calls `GET https://cloud-api.yandex.net/v1/disk/public/resources` per month (`01`..`12`) and caches file path, exact byte `size`, and `md5` into `state/catalog/<chunk_id>.json`.
- Downloader:
  1. Resolves a **fresh signed `href`** via `/v1/disk/public/resources/download` immediately before each file (signed URLs expire quickly).
  2. Runs resumable `curl -L --fail -C - --retry 4 --retry-delay 3 --retry-all-errors --connect-timeout 20 --speed-limit 1024 --speed-time 30 --max-time 300` with a Python subprocess timeout of `330s` (prevents TLS resets and half-open socket stalls).
  3. Verifies exact byte size **and** MD5 checksum before replacing `.part` and logging to `state/completed.jsonl`.
- Recommended workers: `--workers 8`.

### B. ISKCON Desire Tree (`sp-idt-extra`)
- Base: `https://audio.iskcondesiretree.com`
- Leaf folders queried via `MILESTONES` in `dl_lib/state.py`:
  - `/01_-_Srila_Prabhupada/01_-_Lectures/02_-_Bengali`
  - `/01_-_Srila_Prabhupada/01_-_Lectures/03_-_Hindi`
  - `/01_-_Srila_Prabhupada/02_-_Bhajans`
  - `/01_-_Srila_Prabhupada/03_-_Japa`
- Queries Andromeda playlist endpoint: `index.php?q=p&p=<url-encoded-folder>` (plain directory URLs only return an empty Wimpy JS shell).
- Rewrites `http://audio.iskcondesiretree.com:443` → `https://audio.iskcondesiretree.com`.
- Downloads with resumable `curl -C -`.

---

## 3. Step-by-Step Commands

```bash
# 1. Check progress dashboard (bars + disk space)
./progress.py --speaker prabhupada

# 2. Download each milestone (live progress bars in terminal)
./sync.py fetch sp-yandex-q1 --workers 8
./sync.py fetch sp-yandex-q2 --workers 8
./sync.py fetch sp-yandex-q3 --workers 8
./sync.py fetch sp-yandex-q4 --workers 8
./sync.py fetch sp-idt-extra --workers 4

# 3. Monitor live if running in another terminal
./progress.py --speaker prabhupada --watch 5

# 4. (Optional) Drop curated Nectar of Devotion MP3s into ./NOD lectures/
#    organize_archive.py picks them up automatically under 04_Other_Scriptures/Nectar_of_Devotion/Curated_Series/

# 5. Build standalone archive with ID3v2.3 tags, .m3u8 playlists & offline INDEX.html
./organize_archive.py \
  --dest "/mnt/your-ssd/SRILA_PRABHUPADA_ARCHIVE" \
  --speaker prabhupada \
  --mode copy \
  --tag-id3

# 6. If chunks were already moved off ./staging/, point to them:
./organize_archive.py \
  --dest "/mnt/your-ssd/SRILA_PRABHUPADA_ARCHIVE" \
  --speaker prabhupada \
  --extra-dir "/mnt/your-drive/offloaded_sp_chunks" \
  --mode copy \
  --tag-id3

# 7. After copying/verifying raw chunks on SSD, mark them offloaded to free local disk:
./sync.py mark-offloaded sp-yandex-q1 --dest "/mnt/your-ssd/SRILA_PRABHUPADA_ARCHIVE"
```

---

## 4. Postprocessing, Metadata Enrichment & `INDEX.html`

Handled by `dl_lib/metadata.py` and `dl_lib/organizer.py`:

1. **Verse & Title Enrichment (`state/metadata_cache.json`):**
   - Queries **Vanisource MediaWiki API** (`https://vanisource.org/w/api.php`) for `66`–`77` date-prefixed titles.
   - Queries **IDT English `Month_wise` playlist index** for human-readable lecture titles.
   - Rebuilt only on first run or with `--refresh-cache`.
2. **Option B Folder Taxonomy (when `--speaker prabhupada`):**
   - `01_Bhagavad_Gita/Ch_01..18` (`Ch_00_General` fallback)
   - `02_Srimad_Bhagavatam/Canto_01..12` (`Canto_00_General` fallback)
   - `03_Caitanya_Caritamrta/1_Adi`, `2_Madhya`, `3_Antya` (`0_General` fallback)
   - `04_Other_Scriptures/Nectar_of_Devotion`, `Sri_Isopanisad`, `Nectar_of_Instruction`, `Brahma_Samhita`
   - `05_Morning_Walks/`
   - `06_Room_Conversations/`
   - `07_General_Lectures_&_Festivals/`
   - `08_Hindi_&_Bengali_Lectures/`
   - `09_Bhajans_&_Japa/`
3. **Date-First Filenames:**
   - `YYYY-MM-DD_<ZERO-PADDED-TAG>_<City-and-Title>.mp3`
   - Example: `1966-03-28_BG-02.46-47_New-York_Soul's-Constitutional-Position.mp3`
4. **ID3v2.3 Tagging (`--mode copy --tag-id3`):**
   - Single-pass lossless `ffmpeg -c copy -map 0 -id3v2_version 3`.
   - Tags written: `artist` (`Srila Prabhupada`), `album_artist`, `album` (book + chapter/canto), `date`, `title`, `genre`.
5. **Standalone Deliverables:**
   - `INDEX.html`: self-contained offline HTML5 player with embedded `ARCHIVE_DATA` (no `fetch()`), single-speaker UI (hides Speaker filter/column), BG/SB/CC śāstra sub-filters, bidirectional Date & natural Verse sorting, auto-tick on full playback, manual tick + date log in `localStorage`, and `heard_log.json` Export/Import.
   - `00_Playlists/`: relative-path `.m3u8` files (`00_All_Chronological.m3u8`, `By_Year/*.m3u8`, `By_Scripture_&_Topic/*.m3u8`).
   - `archive_catalog.csv`: original-to-organized provenance mapping.
   - `README.md`: end-user guide inside the archive folder.

---

## 5. Guide for AI Agents Modifying the Prabhupada Pipeline

- **Chunk config:** Edit `sp-*` entries in `MILESTONES` inside `dl_lib/state.py`.
- **Yandex download / retry / MD5 logic:** `YandexClient`, `build_yandex_catalog()`, `curl_download_resumable()`, and `fetch_milestone()` in `dl_lib/sources.py`.
- **Verse / title parsing:** `parse_verse_tag()`, `resolve_prabhupada_yandex()`, `resolve_prabhupada_idt_extra()`, and `resolve_local_nod_lecture()` in `dl_lib/metadata.py`.
- **ID3 tags, playlists & HTML UI:** `build_id3_tags()`, `_write_m3u8()`, and `_build_index_html()` in `dl_lib/organizer.py`.
- **Gotchas:**
  - Always check `ps aux | grep -E "sync\.py|organize_archive"` before editing code or touching `staging/`.
  - Never cache Yandex signed `href` URLs in `state/catalog/*.json` — they expire.
  - Keep `all_audio_last_prabhupada` / `all_audio_heard_prabhupada` `localStorage` keys intact so existing users keep their listening history.
