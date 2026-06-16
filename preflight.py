#!/usr/bin/env python3
"""Pre-flight check — run this the moment you've filled in .env.

Validates configuration, connectivity, and credentials before your first sync.
Does NOT modify any data or create any Tidal playlists.
"""
import os
import sys
import time
from pathlib import Path

# Load .env before any src imports
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env")

PASS = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"
WARN = "\033[93m!\033[0m"
INFO = "\033[94m·\033[0m"


def check(label: str, ok: bool, detail: str = "", warn_only: bool = False) -> bool:
    symbol = PASS if ok else (WARN if warn_only else FAIL)
    line = f"  {symbol}  {label}"
    if detail:
        line += f"\n       {detail}"
    print(line)
    return ok


def section(title: str):
    print(f"\n{title}")
    print("─" * (len(title) + 2))


# ── 1. Python version ─────────────────────────────────────────────────────────

section("Python")
import sys
ver = sys.version_info
check(
    f"Python {ver.major}.{ver.minor}.{ver.micro}",
    ver >= (3, 11),
    detail="" if ver >= (3, 11) else "Python 3.11+ required",
)

# ── 2. Dependencies ───────────────────────────────────────────────────────────

section("Dependencies")
required_packages = [
    ("tidalapi", "tidalapi"),
    ("fastapi", "fastapi"),
    ("click", "click"),
    ("openai", "openai"),
    ("apscheduler", "apscheduler"),
    ("requests", "requests"),
    ("dotenv", "python-dotenv"),
    ("jinja2", "jinja2"),
    ("uvicorn", "uvicorn"),
]

all_deps_ok = True
for import_name, pkg_name in required_packages:
    try:
        __import__(import_name)
        check(pkg_name, True)
    except ImportError:
        check(pkg_name, False, f"pip install {pkg_name}")
        all_deps_ok = False

if not all_deps_ok:
    print("\n  Run: pip install -r requirements.txt")
    sys.exit(1)

# ── 3. .env configuration ─────────────────────────────────────────────────────

section(".env configuration")

lastfm_key = os.getenv("LASTFM_API_KEY", "")
check(
    "LASTFM_API_KEY set",
    bool(lastfm_key),
    detail="Missing — mood filtering and discovery will be disabled" if not lastfm_key else "",
    warn_only=True,
)

lm_url = os.getenv("LM_STUDIO_BASE_URL", "http://localhost:1234/v1")
lm_model = os.getenv("LM_STUDIO_MODEL", "local-model")
check("LM_STUDIO_BASE_URL", True, detail=lm_url)
check("LM_STUDIO_MODEL", True, detail=lm_model)

length = os.getenv("DEFAULT_PLAYLIST_LENGTH_MINUTES", "60")
check("DEFAULT_PLAYLIST_LENGTH_MINUTES", length.isdigit() and int(length) > 0, detail=length)

schedule_day = os.getenv("SCHEDULE_DAY_OF_WEEK", "mon")
valid_days = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
check("SCHEDULE_DAY_OF_WEEK", schedule_day in valid_days, detail=schedule_day)

schedule_hour = os.getenv("SCHEDULE_HOUR", "8")
check(
    "SCHEDULE_HOUR",
    schedule_hour.isdigit() and 0 <= int(schedule_hour) <= 23,
    detail=schedule_hour,
)

# ── 4. Data directory ─────────────────────────────────────────────────────────

section("Local storage")

data_dir = Path(__file__).parent / "data"
try:
    data_dir.mkdir(exist_ok=True)
    check("data/ directory writable", True, detail=str(data_dir))
except Exception as e:
    check("data/ directory writable", False, detail=str(e))

from src.db import init_db, DB_PATH
try:
    init_db()
    check("SQLite DB initialised", True, detail=str(DB_PATH))
except Exception as e:
    check("SQLite DB initialised", False, detail=str(e))

# ── 5. Last.fm connectivity ───────────────────────────────────────────────────

section("Last.fm API")

if not lastfm_key:
    print(f"  {WARN}  Skipped — no LASTFM_API_KEY in .env")
else:
    import requests
    try:
        resp = requests.get(
            "http://ws.audioscrobbler.com/2.0/",
            params={"method": "chart.getTopArtists", "api_key": lastfm_key,
                    "format": "json", "limit": "1"},
            timeout=10,
        )
        data = resp.json()
        if "error" in data:
            check("API key valid", False, detail=f"Last.fm error {data['error']}: {data.get('message', '')}")
        else:
            check("API key valid", True)
            check("Connectivity", True, detail="http://ws.audioscrobbler.com reachable")
    except requests.exceptions.ConnectionError:
        check("Connectivity", False, detail="Cannot reach Last.fm — check internet connection")
    except Exception as e:
        check("Last.fm check", False, detail=str(e))

# ── 6. LM Studio ──────────────────────────────────────────────────────────────

section("LM Studio (optional)")

try:
    from openai import OpenAI
    client = OpenAI(base_url=lm_url, api_key="lm-studio")
    models = client.models.list()
    model_names = [m.id for m in models.data] if hasattr(models, "data") else []
    check("Local server reachable", True, detail=lm_url)
    if model_names:
        check("Models loaded", True, detail=", ".join(model_names[:3]))
        if lm_model not in model_names and lm_model != "local-model":
            check(
                f"LM_STUDIO_MODEL '{lm_model}' found",
                False,
                detail=f"Loaded models: {', '.join(model_names[:5])}",
                warn_only=True,
            )
        else:
            check(f"LM_STUDIO_MODEL '{lm_model}' found", True)
    else:
        check("Models loaded", False, detail="No models loaded in LM Studio", warn_only=True)
except Exception:
    print(f"  {WARN}  LM Studio not running — AI curation will be skipped (this is fine)")

# ── 7. Tidal session ──────────────────────────────────────────────────────────

section("Tidal session")

session_file = Path(__file__).parent / "data" / "tidal-session.json"
if not session_file.exists():
    print(f"  {WARN}  No saved session — run: python main.py auth")
else:
    try:
        import tidalapi
        session = tidalapi.Session()
        session.login_session_file(session_file, do_pkce=False)
        if session.check_login():
            user = session.user
            name = f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip()
            check("Session valid", True, detail=f"Logged in as: {name}")

            # Quick data probe
            try:
                favs = session.user.favorites.tracks(limit=1)
                check("Favorites accessible", True, detail=f"Returned {len(favs)} track(s)")
            except Exception as e:
                check("Favorites accessible", False, detail=str(e))

            try:
                mixes = session.mixes()
                from tidalapi.mix import MixType
                hist = [m for m in mixes if m.mix_type in (
                    MixType.history_alltime, MixType.history_monthly, MixType.history_yearly
                )]
                check(
                    "History mixes accessible",
                    len(hist) > 0,
                    detail=f"{len(hist)} history mix(es) found" if hist else "No history mixes yet — needs more listening history",
                    warn_only=len(hist) == 0,
                )
            except Exception as e:
                check("History mixes accessible", False, detail=str(e))
        else:
            check("Session valid", False, detail="Token expired — run: python main.py auth --force")
    except Exception as e:
        check("Session file readable", False, detail=str(e))

# ── Summary ───────────────────────────────────────────────────────────────────

print("\n" + "═" * 48)
print("  Pre-flight complete.")
print()
print("  Next steps:")
if not session_file.exists():
    print("    1. python main.py auth")
    print("    2. python main.py sync")
    print("    3. python main.py generate --no-save")
else:
    print("    1. python main.py sync")
    print("    2. python main.py generate --no-save  (preview)")
    print("    3. python main.py generate             (create in Tidal)")
    print("    4. python main.py web                  (dashboard)")
print("═" * 48 + "\n")
