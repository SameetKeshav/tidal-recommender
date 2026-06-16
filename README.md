# Tidal Work Playlist Recommender

Generates personalized work playlists in your Tidal account, based on your actual listening history and favorites. Fully local and free — no paid API costs.

---

## Table of Contents

- [How It Works](#how-it-works)
  - [Data Sources](#data-sources)
  - [Scoring Algorithm](#scoring-algorithm)
  - [Mood & BPM Filtering](#mood--bpm-filtering)
  - [Discovery Mode](#discovery-mode)
  - [Blacklist](#blacklist)
  - [Replace & Archive Mode](#replace--archive-mode)
  - [AI Curation (Optional)](#ai-curation-optional)
  - [Architecture](#architecture)
    - [System Components](#system-components)
    - [Playlist Generation Flow](#playlist-generation-flow)
    - [Scoring Algorithm](#scoring-algorithm-1)
    - [Authentication & First-Run Sequence](#authentication--first-run-sequence)
- [Setup](#setup)
  - [1. Install Dependencies](#1-install-dependencies)
  - [2. Configure Environment](#2-configure-environment)
  - [3. Authenticate with Tidal](#3-authenticate-with-tidal)
  - [4. Sync Your Data](#4-sync-your-data)
- [Using the CLI](#using-the-cli)
- [Using the Web Dashboard](#using-the-web-dashboard)
- [Auto-Scheduler](#auto-scheduler)
- [LM Studio Setup (Optional AI Curation)](#lm-studio-setup-optional-ai-curation)
- [Last.fm Setup (Optional Mood Filtering)](#lastfm-setup-optional-mood-filtering)
- [Configuration Reference](#configuration-reference)
- [Running Tests](#running-tests)
- [Troubleshooting](#troubleshooting)
- [Project Structure](#project-structure)

---

## How It Works

### Data Sources

Tidal does not expose a raw chronological play log through its API. Instead, the recommender pulls from five sources that together build a rich preference profile:

| Source | What it is | Score weight |
|--------|-----------|-------------|
| **Favorites** | Tracks you've explicitly liked | 3.0 |
| **History Mix (Monthly)** | Tidal's curated top tracks from this month | 2.5 |
| **History Mix (Yearly)** | Tidal's curated top tracks from this year | 1.5 |
| **History Mix (All-time)** | Tidal's curated all-time top tracks | 1.0 |
| **Artist top tracks** | Top tracks from your favorite artists | 0.5 |
| **Discovery** | Similar artists found via Last.fm | 0.2 |

All data is cached locally in SQLite (`data/cache.db`). After the first sync, playlist generation works offline.

### Scoring Algorithm

Every track gets a composite score:

```
score = source_weight + (popularity / 100 × 0.5)
```

If a track appears in **both** your favorites **and** a history mix, it gets a **1.4× multiplier** — tracks you liked intentionally and kept listening to.

Tracks that appeared in your **last 3 generated playlists** receive a **0.3× penalty** — they stay in the pool but are deprioritized, ensuring each new playlist feels fresh.

### Mood & BPM Filtering

When you specify a mood, tracks are filtered using two complementary signals:

**1. Genre tags** (via Last.fm API):

| Mood | Matching tags (sample) |
|------|----------------------|
| `focus` | instrumental, ambient, lo-fi, classical, post-rock, jazz, piano, acoustic, chillout |
| `energized` | electronic, dance, edm, hip-hop, rock, funk, house, techno, drum and bass |
| `chill` | chill, lo-fi, acoustic, indie pop, folk, bedroom pop, mellow, sad |

**2. BPM range** (from Tidal's track metadata, when available):

| Mood | BPM range |
|------|----------|
| `focus` | 50–125 BPM |
| `chill` | 50–105 BPM |
| `energized` | 110–200 BPM |

A track passes the filter if it matches **either** signal. BPM is supplemental — missing BPM data is never treated as a failure. If fewer than 20 tracks pass the combined filter, the system relaxes it to prevent empty playlists.

### Discovery Mode

Run `python main.py sync --discover` (or enable in the web dashboard) to expand your catalog beyond known artists:

1. Takes your top 20 favorite artists
2. Queries Last.fm for similar artists (5 per known artist)
3. Searches Tidal for top tracks by each new artist
4. Adds them to your cache with a low `discovery` weight (0.2)

Discovery tracks appear in playlists at a lower priority than your known favorites — they're a consistent way to encounter new music that fits your taste without replacing what you already love. Requires a Last.fm API key.

### Blacklist

Any track can be permanently excluded from all generated playlists:

```bash
python main.py blacklist add <track_id> --title "Song" --artist "Artist"
```

Blacklisted tracks are filtered out before scoring runs. The web dashboard also lets you manage the blacklist. Track IDs are visible in Tidal's share URL.

### Replace & Archive Mode

By default, each generation creates a new dated playlist. With `--replace`, the system maintains a **single persistent playlist** that gets refreshed:

```bash
python main.py generate --replace --name "Work Mix"
```

Add `--archive` to save the current tracks to `"{name} Archive"` before overwriting:

```bash
python main.py generate --replace --archive
```

The archive playlist grows over time — a running record of what you listened to at work. The managed playlist ID is stored in SQLite so replace mode works reliably across sessions.

### AI Curation (Optional)

When LM Studio is running locally, the recommender sends the top 80 candidate tracks (with their scores and tags) to your local LLM and asks it to select the best playlist tracks. The prompt instructs the model to:

- Prioritize high-score tracks
- Ensure artist variety
- Maintain consistent energy for a work session
- Return a JSON array of track IDs

If LM Studio is not running, the system falls back gracefully to the algorithmic selection — no error, no disruption. LM Studio is always optional.

### Architecture

#### System Components

```mermaid
graph TD
    subgraph Interfaces
        CLI["CLI<br/><code>main.py</code>"]
        WEB["Web Dashboard<br/><code>web.py · FastAPI</code>"]
        SCHED["Scheduler<br/><code>APScheduler</code>"]
    end

    subgraph Core Engine
        SYNC["<b>sync.py</b><br/>Tidal data pull orchestrator"]
        REC["<b>recommender.py</b><br/>Scoring · filtering · selection"]
        LFM["<b>lastfm.py</b><br/>Tag enrichment"]
        LLM["<b>llm.py</b><br/>LM Studio curation"]
        DB["<b>db.py</b><br/>SQLite cache"]
    end

    subgraph External Services
        TIDAL["Tidal API<br/><i>tidalapi · OAuth session</i>"]
        LASTFM["Last.fm API<br/><i>free · read-only</i>"]
        LMSTUDIO["LM Studio<br/><i>localhost:1234</i>"]
    end

    CLI --> SYNC
    CLI --> REC
    WEB --> SYNC
    WEB --> REC
    SCHED --> SYNC
    SCHED --> REC

    SYNC --> DB
    SYNC --> TIDAL
    REC --> DB
    REC --> LFM
    REC --> LLM
    REC --> TIDAL

    LFM --> LASTFM
    LFM --> DB
    LLM --> LMSTUDIO

    style Interfaces fill:#1a1a2e,stroke:#6060ff,color:#e8e8f0
    style Core Engine fill:#0f1923,stroke:#40c0ff,color:#e8e8f0
    style External Services fill:#1a1a2e,stroke:#40c080,color:#e8e8f0
```

#### Playlist Generation Flow

```mermaid
flowchart TD
    START([User triggers generation]) --> CACHE{Local cache\npopulated?}
    CACHE -- No --> SYNC[Sync from Tidal\nfavorites · history mixes\nartist top tracks]
    SYNC --> WRITE[(SQLite\ncache.db)]
    WRITE --> READ
    CACHE -- Yes --> READ[Load all scored\ntracks from cache]

    READ --> SCORE[Compute composite score\nweight + popularity bonus\n+ dual-source multiplier]
    SCORE --> SORT[Sort by score DESC\nDeduplicate by track ID]
    SORT --> TOP[Take top 150 candidates]

    TOP --> TAGS{Last.fm\nAPI key set?}
    TAGS -- Yes --> FETCH[Fetch genre/mood tags\ncached 72h per track]
    FETCH --> MOOD
    TAGS -- No --> MOOD{Mood filter\nspecified?}

    MOOD -- Yes --> FILTER[Filter by mood tags\nfocus · energized · chill]
    FILTER --> FALLBACK{≥20 tracks\npass filter?}
    FALLBACK -- No --> RELAX[Relax filter\nuse full catalog]
    FALLBACK -- Yes --> CURATE
    RELAX --> CURATE
    MOOD -- No --> CURATE

    CURATE{LM Studio\nrunning?}
    CURATE -- Yes --> LLM[Send top 80 candidates\nto local LLM\nreceive JSON track IDs]
    LLM --> VALID{Enough valid\ntracks returned?}
    VALID -- Yes --> CREATE
    VALID -- No --> ALGO
    CURATE -- No --> ALGO[Algorithmic selection\nartist diversity cap\nlight shuffle]

    ALGO --> CREATE[Create Tidal playlist\nPOST track IDs]
    CREATE --> LOG[(Log to\ncache.db)]
    LOG --> DONE([Playlist live in Tidal])

    style DONE fill:#1a3a2a,stroke:#40c080,color:#e8e8f0
    style START fill:#1a1a3a,stroke:#6060ff,color:#e8e8f0
    style LLM fill:#2a1a3a,stroke:#c060ff,color:#e8e8f0
    style ALGO fill:#1a2a3a,stroke:#40c0ff,color:#e8e8f0
```

#### Scoring Algorithm

```mermaid
flowchart LR
    subgraph Sources["Data Sources → Base Weight"]
        FAV["Favorite track · <b>3.0</b>"]
        MON["History monthly · <b>2.5</b>"]
        YR["History yearly · <b>1.5</b>"]
        ALL["History alltime · <b>1.0</b>"]
        ART["Artist top track · <b>0.5</b>"]
    end

    subgraph Bonus["Adjustments"]
        POP["Popularity bonus<br/><code>+( pop/100 × 0.5 )</code>"]
        MULTI["Dual-source multiplier<br/><code>× 1.4</code> if favorite<br/>AND any history mix"]
    end

    FAV --> SUM
    MON --> SUM
    YR  --> SUM
    ALL --> SUM
    ART --> SUM
    POP --> SUM

    SUM["Σ accumulated score"] --> MULTI
    MULTI --> FINAL["Final score\n→ sort · select"]

    style Sources fill:#0f1923,stroke:#40c0ff,color:#e8e8f0
    style Bonus fill:#1a1a2e,stroke:#6060ff,color:#e8e8f0
    style FINAL fill:#1a3a2a,stroke:#40c080,color:#e8e8f0
```

#### Authentication & First-Run Sequence

```mermaid
sequenceDiagram
    actor User
    participant CLI as CLI / Web
    participant TC as tidal_client.py
    participant Tidal as Tidal OAuth
    participant DB as SQLite cache
    participant LFM as Last.fm API

    Note over User,DB: First-time setup
    User->>CLI: python main.py auth
    CLI->>TC: get_session()
    TC->>Tidal: request device code
    Tidal-->>TC: verification URL
    TC-->>User: print URL to terminal
    User->>Tidal: visit URL · log in · approve
    Tidal-->>TC: access + refresh tokens
    TC->>DB: save tidal-session.json

    Note over User,DB: Sync (run once, re-run to refresh)
    User->>CLI: python main.py sync
    CLI->>TC: fetch_favorite_tracks()
    TC->>Tidal: GET /favorites/tracks
    Tidal-->>TC: up to 500 tracks
    CLI->>TC: fetch_history_mix(alltime/monthly/yearly)
    TC->>Tidal: GET /mixes → filter history types
    Tidal-->>TC: curated top tracks
    CLI->>TC: fetch_artist_top_tracks() × 30 artists
    Tidal-->>TC: artist catalogs
    TC->>DB: upsert_tracks()

    Note over User,DB: Generate playlist
    User->>CLI: python main.py generate --mood focus
    CLI->>DB: get_all_scored_tracks()
    DB-->>CLI: scored track list
    CLI->>LFM: get_track_tags() × top 150 tracks
    LFM-->>CLI: genre/mood tags (cached)
    Note over CLI: filter by mood · select tracks
    CLI->>TC: create_playlist() + add()
    TC->>Tidal: POST /playlists · PUT /tracks
    Tidal-->>TC: playlist created
    CLI->>DB: log_generated_playlist()
    CLI-->>User: "Playlist live in Tidal"
```

---

## Setup

### 1. Install Dependencies

```bash
# Clone / download the project, then:
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Requires Python 3.11+.

### 2. Configure Environment

```bash
cp .env.example .env
```

Open `.env` and fill in what you need (everything is optional except Tidal auth, which happens interactively):

```env
# Required for mood filtering
LASTFM_API_KEY=your_key_here

# LM Studio (if you want AI curation)
LM_STUDIO_BASE_URL=http://localhost:1234/v1
LM_STUDIO_MODEL=your-loaded-model-name

# Scheduler
SCHEDULE_DAY_OF_WEEK=mon
SCHEDULE_HOUR=8
SCHEDULE_MINUTE=0

# Playlist defaults
DEFAULT_PLAYLIST_LENGTH_MINUTES=60
DEFAULT_PLAYLIST_NAME=Work Mix
```

### 3. Authenticate with Tidal

```bash
python main.py auth
```

This opens a Tidal OAuth URL in your terminal. Visit the URL, log in to Tidal, and approve the connection. Your session is saved to `data/tidal-session.json` — you won't need to log in again unless the token expires (refresh is automatic).

```
Authenticating with Tidal...
Please visit https://link.tidal.com/XXXXX to log in
Logged in as: Jane Smith (jane@example.com)
Session saved. You won't need to log in again.
```

### 4. Sync Your Data

```bash
python main.py sync
```

This fetches your favorites, history mixes, and top tracks from your favorite artists. Takes 1–2 minutes depending on catalog size.

```
Syncing your data...
Sync complete:
  Favorite tracks:   347
  History (alltime): 200
  History (monthly):  50
  History (yearly):  200
  Total cached:      1420
```

Re-run sync whenever you want to refresh the data (new favorites, updated history).

---

## Using the CLI

All commands use the virtual environment Python:

```bash
source .venv/bin/activate
python main.py <command>
```

### `auth`
Authenticate with Tidal (run once, or to re-authenticate).
```bash
python main.py auth
python main.py auth --force    # Force re-login even if session exists
```

### `sync`
Pull your Tidal data into the local cache.
```bash
python main.py sync
python main.py sync --no-expand          # Skip artist top tracks (faster)
python main.py sync --discover           # Also pull similar-artist discovery tracks
```

### `generate`
Generate a playlist and add it to your Tidal account.

```bash
# Basic — 60-minute taste-matched playlist
python main.py generate

# Mood filters
python main.py generate --mood focus
python main.py generate --mood energized
python main.py generate --mood chill

# Custom length and name
python main.py generate --length 90 --name "Monday Deep Work"

# Exclude explicit tracks
python main.py generate --no-explicit

# Include discovery tracks (similar artists via Last.fm)
python main.py generate --discover

# Replace mode — refresh a single persistent playlist
python main.py generate --replace
python main.py generate --replace --archive    # archive current before replacing

# Preview only — see tracklist without creating Tidal playlist
python main.py generate --no-save

# Skip LM Studio
python main.py generate --no-llm

# Sync then generate in one step
python main.py generate --sync-first --discover

# Full example
python main.py generate --mood focus --length 120 --replace --archive --name "Work Mix"
```

Output shows BPM and explicit tags inline:
```
Selected 17 tracks (61 min 04 sec):
   1. Comptine d'un autre été — Yann Tiersen  76bpm
   2. Strobe — deadmau5  128bpm
   3. DNA — Kendrick Lamar  80bpm [E]
  ...
```

### `blacklist`
Permanently exclude tracks from all generated playlists.

```bash
# Add a track by its Tidal ID
python main.py blacklist add 12345678 --title "Distracting Song" --artist "Artist" --reason "too loud"

# List all blacklisted tracks
python main.py blacklist list

# Remove from blacklist
python main.py blacklist remove 12345678
```

> **Finding track IDs:** Open a track in Tidal, hit Share, and copy the URL — the numeric ID is at the end (e.g., `tidal.com/track/12345678`).

### `status`
Show cache info, blacklist size, recent playlists, and LM Studio status.
```bash
python main.py status
```

### `web`
Start the web dashboard.
```bash
python main.py web
python main.py web --port 9000    # Custom port
```

---

## Using the Web Dashboard

```bash
python main.py web
```

Then open `http://localhost:8000` in your browser.

The dashboard has four panels:

**Data Status** — shows last sync time and cached track counts. Hit "Sync Now" to refresh from Tidal in the background.

**Generate Playlist** — configure and generate a playlist:
- Set length in minutes (15–240)
- Choose a mood or leave blank for taste-matching
- Name the playlist (defaults to "Work Mix — {date}")
- Toggle AI curation (auto-disabled if LM Studio isn't running)
- Generation runs in the background; page auto-refreshes when done

**Auto-Scheduler** — shows the current schedule and lets you trigger a manual run.

**LM Studio** — shows whether LM Studio is detected on localhost.

**Blacklist** — add tracks by ID to permanently exclude them from all generated playlists. Remove entries with the ✕ button.

**Recent Playlists** — table of previously generated playlists with dates, track counts, and durations.

**Generate form options:**
- **Length** — playlist duration in minutes
- **Mood** — optional energy filter
- **Playlist name** — defaults to "Work Mix — {date}"
- **AI curation** — toggle LM Studio (auto-disabled if not running)
- **Exclude explicit** — filter out tracks marked explicit in Tidal
- **Replace existing playlist** — refresh a single persistent playlist instead of creating new ones; reveals the **Archive current tracks first** sub-option
- **Preview Playlist** — generates a preview tracklist first; you confirm before it's saved to Tidal

---

## Auto-Scheduler

The scheduler runs inside the web app process (started automatically when you run `python main.py web`). It generates a new work playlist on a configurable schedule.

Configure via `.env`:
```env
SCHEDULE_DAY_OF_WEEK=mon      # mon, tue, wed, thu, fri, sat, sun
SCHEDULE_HOUR=8               # 24-hour format
SCHEDULE_MINUTE=0
DEFAULT_PLAYLIST_LENGTH_MINUTES=60
DEFAULT_PLAYLIST_NAME=Work Mix
```

The scheduled job:
1. Connects to Tidal using the saved session (no login prompt)
2. Uses cached track data (or re-syncs if cache is empty)
3. Generates a taste-matched playlist (no mood filter by default)
4. Names it "{DEFAULT_PLAYLIST_NAME} — {Month Day}" (e.g., "Work Mix — Jun 16")
5. Adds it to your Tidal account

To keep it running persistently, use a process manager:

```bash
# Using nohup (simple)
nohup .venv/bin/python web.py &

# Or create a launchd plist (macOS) / systemd service (Linux)
```

To trigger the scheduled job immediately without waiting (useful for testing):

```bash
# Via web UI: click "Run Now" in the Auto-Scheduler panel
# Via CLI: 
python main.py generate
```

---

## LM Studio Setup (Optional AI Curation)

LM Studio provides a local OpenAI-compatible API. When running, it replaces the algorithmic selection with LLM-guided curation.

1. Download LM Studio from [lmstudio.ai](https://lmstudio.ai)
2. Open LM Studio → **Discover** → search for and download a model
   - Recommended: `Mistral 7B Instruct`, `Llama 3.1 8B Instruct`, or any instruction-tuned model
   - Smaller models (3B–7B) work fine for this task
3. Load the model: click it in **My Models**
4. Enable Local Server: go to **Local Server** tab → click **Start Server**
   - Default URL: `http://localhost:1234/v1`
5. Set the model name in `.env`:
   ```env
   LM_STUDIO_MODEL=mistral-7b-instruct-v0.3
   ```
   The exact model ID is shown in the LM Studio Local Server tab.

The system auto-detects LM Studio on each generation attempt. If it's off, algorithmic selection runs instead — no configuration change needed.

---

## Last.fm Setup (Optional — Mood Filtering & Discovery)

Last.fm provides free genre/mood tag data and similar-artist data. Required for `--mood` filtering and `--discover` mode.

1. Create a free account at [last.fm](https://www.last.fm/join)
2. Get a free API key at [last.fm/api/account/create](https://www.last.fm/api/account/create)
   - App name: anything (e.g., "Tidal Recommender")
   - Callback URL: leave blank
3. Add to `.env`:
   ```env
   LASTFM_API_KEY=your_api_key_here
   ```

Tag data is cached in SQLite for 72 hours to stay within Last.fm's rate limit (~5 requests/second).

---

## Configuration Reference

All configuration lives in `.env`. Copy `.env.example` to get started.

| Variable | Default | Description |
|----------|---------|-------------|
| `LASTFM_API_KEY` | _(empty)_ | Last.fm API key for mood tag enrichment |
| `LM_STUDIO_BASE_URL` | `http://localhost:1234/v1` | LM Studio local server URL |
| `LM_STUDIO_MODEL` | `local-model` | Name of the loaded LM Studio model |
| `SCHEDULE_DAY_OF_WEEK` | `mon` | Day scheduler runs (mon/tue/wed/thu/fri/sat/sun) |
| `SCHEDULE_HOUR` | `8` | Hour scheduler runs (24h format) |
| `SCHEDULE_MINUTE` | `0` | Minute scheduler runs |
| `DEFAULT_PLAYLIST_LENGTH_MINUTES` | `60` | Default playlist length |
| `DEFAULT_PLAYLIST_NAME` | `Work Mix` | Base name for auto-generated playlists |

---

## Running Tests

```bash
source .venv/bin/activate
pytest tests/ -v
```

The test suite covers all logic that doesn't require live credentials:

| File | Coverage |
|------|---------|
| `tests/test_db.py` | SQLite cache: tracks, scores, Last.fm tags, sync log, generated playlists, **blacklist CRUD**, **recent track IDs**, **managed playlists** |
| `tests/test_recommender.py` | Scoring weights, dual-source multiplier, **recent penalty**, **explicit filter**, **BPM mood filter**, duration-based selection, diversity selection, full `generate()` pipeline with LLM path + fallback |
| `tests/test_lastfm.py` | `tags_match_mood` (all moods, edge cases, case insensitivity), HTTP calls (mocked), cache reuse |
| `tests/test_llm.py` | Availability check, JSON parsing, markdown fence stripping, error fallback, prompt content |
| `tests/test_tidal_client.py` | `_track_to_dict`: all fields including **BPM** and **explicit**, None edge cases |

Tidal auth, live API calls, and the web routes require credentials and are not unit tested.

---

## Troubleshooting

**"No cached data found. Run 'sync' first."**
Run `python main.py sync`. This fetches your Tidal data into the local SQLite cache before generation can work.

**"Tidal authentication failed"**
Your session token may have expired. Run `python main.py auth --force` to re-authenticate.

**Mood filter returns same tracks as no filter**
The mood filter fell back because fewer than 20 tracks matched. Either your Last.fm API key is missing/invalid, or your catalog genuinely doesn't have many tagged tracks in that mood. Check `LASTFM_API_KEY` in `.env`.

**LM Studio shows "not running" even though it's open**
Make sure you've clicked **Start Server** in the Local Server tab — opening LM Studio alone doesn't start the API. The server runs on `http://localhost:1234/v1` by default.

**Generated playlist has many tracks from the same artist**
This is the algorithmic diversity logic at work — it caps per-artist tracks at `max(2, target ÷ 5)`. If you see heavy repetition, your catalog may be heavily concentrated around a few artists. Run `sync` with artist expansion (the default) to pull more catalog variety.

**History mixes return 0 tracks**
Tidal only shows history mixes after you've built up meaningful listening history. Favorites will still work. If you're a newer Tidal user, rely on favorites + artist expansion.

**Scheduler doesn't fire**
The scheduler runs inside the web process. Ensure `python main.py web` is running when the scheduled time arrives. Check terminal output for `Scheduler started:` confirmation on startup.

**Discovery returns 0 tracks**
Discovery requires `LASTFM_API_KEY` in `.env`. If the key is set but returns nothing, your favorite artists may be niche enough that Last.fm doesn't have similarity data for them — this is expected and won't break anything.

**Replace mode creates a new playlist instead of updating**
The managed playlist ID is stored in `data/cache.db`. If you deleted the playlist in Tidal or cleared the DB, the ID is stale — the system automatically creates a new one and registers it. The next `--replace` run will update the newly created playlist.

**Blacklisted tracks still appearing**
Track IDs in the blacklist must match Tidal's track IDs exactly (numeric string). Verify the ID in Tidal's share URL (`tidal.com/track/12345678`) matches what's in `python main.py blacklist list`.

---

## Project Structure

```
tidal-recommender/
│
├── main.py                 # CLI entry point (auth, sync, generate, status, web)
├── web.py                  # FastAPI web dashboard
├── requirements.txt
├── .env.example            # Configuration template
├── .gitignore
│
├── src/
│   ├── tidal_client.py     # Tidal API: auth, fetch, create/replace/archive playlists
│   ├── sync.py             # Orchestrates Tidal data pull + discovery → SQLite
│   ├── recommender.py      # Scoring, BPM/mood/explicit filtering, diversity selection
│   ├── lastfm.py           # Last.fm tag enrichment, similar artists, tags_match_mood()
│   ├── llm.py              # LM Studio curation (OpenAI-compatible, optional)
│   ├── db.py               # SQLite: tracks, scores, tags, playlists, blacklist, managed playlists
│   └── scheduler.py        # APScheduler job for weekly auto-generation
│
├── templates/
│   ├── base.html           # HTML shell
│   └── index.html          # Dashboard page
│
├── static/
│   ├── style.css           # Dark theme UI
│   └── app.js              # Generation status polling
│
├── tests/
│   ├── test_db.py
│   ├── test_recommender.py
│   ├── test_lastfm.py
│   ├── test_llm.py
│   └── test_tidal_client.py
│
└── data/                   # Created automatically, gitignored
    ├── cache.db            # SQLite: all cached Tidal data + scores
    └── tidal-session.json  # Tidal OAuth tokens (keep private)
```
