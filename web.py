"""FastAPI web dashboard."""
import os
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Request, Form, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from src import db, recommender, llm
from src import tidal_client as tc
from src import sync as s
from src import scheduler as sched

logger = logging.getLogger(__name__)
db.init_db()

# Server-side state for async operations (single-user personal app)
_generation_status: dict = {"running": False, "last_result": None}
_preview_state: dict = {"tracks": [], "params": {}}


@asynccontextmanager
async def lifespan(app: FastAPI):
    sched.start()
    yield
    sched.stop()


app = FastAPI(title="Tidal Work Playlist Recommender", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


def _get_session():
    return tc.get_session()


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    last_sync = db.get_last_sync()
    tracks = db.get_all_scored_tracks()
    playlists = db.get_generated_playlists(10)
    bl = db.blacklist_get_all()
    llm_available = llm.is_available()

    return templates.TemplateResponse(request, "index.html", {
        "last_sync": last_sync,
        "track_count": len(tracks),
        "playlists": playlists,
        "blacklist": bl,
        "llm_available": llm_available,
        "generation_status": _generation_status,
        "preview": _preview_state if _preview_state["tracks"] else None,
        "schedule_day": os.getenv("SCHEDULE_DAY_OF_WEEK", "mon"),
        "schedule_hour": os.getenv("SCHEDULE_HOUR", "8"),
    })


@app.post("/sync")
async def run_sync(background_tasks: BackgroundTasks, discover: str = Form(default="")):
    def do_sync():
        try:
            session = _get_session()
            s.sync(session)
            if discover == "true":
                s.discover(session)
        except Exception as e:
            logger.error("Sync failed: %s", e)

    background_tasks.add_task(do_sync)
    return RedirectResponse("/", status_code=303)


@app.post("/generate/preview")
async def preview_playlist(
    background_tasks: BackgroundTasks,
    length: int = Form(60),
    mood: str = Form(""),
    name: str = Form(""),
    use_llm: str = Form(default=""),
    no_explicit: str = Form(default=""),
    replace_mode: str = Form(default=""),
    archive_before: str = Form(default=""),
):
    mood_val = mood or None
    name_val = name or (
        os.getenv("DEFAULT_PLAYLIST_NAME", "Work Mix")
        if replace_mode == "true"
        else f"{os.getenv('DEFAULT_PLAYLIST_NAME', 'Work Mix')} — {datetime.now().strftime('%b %d')}"
    )

    def do_preview():
        _generation_status["running"] = True
        _preview_state["tracks"] = []
        try:
            tracks = db.get_all_scored_tracks()
            if not tracks:
                tracks = db.get_all_tracks()
            if not tracks:
                session = _get_session()
                s.sync(session)
                tracks = db.get_all_tracks()

            bl = db.blacklist_ids()
            selected = recommender.generate(
                tracks,
                length_minutes=length,
                mood=mood_val,
                use_llm=use_llm == "true",
                exclude_explicit=no_explicit == "true",
                blacklist=bl,
                recent_penalty=True,
            )
            _preview_state["tracks"] = selected
            _preview_state["params"] = {
                "name": name_val,
                "mood": mood_val,
                "replace_mode": replace_mode == "true",
                "archive_before": archive_before == "true",
                "length": length,
            }
        except Exception as e:
            logger.error("Preview failed: %s", e, exc_info=True)
            _generation_status["last_result"] = {"error": str(e)}
        finally:
            _generation_status["running"] = False

    background_tasks.add_task(do_preview)
    return RedirectResponse("/", status_code=303)


@app.post("/generate/confirm")
async def confirm_playlist(background_tasks: BackgroundTasks):
    if not _preview_state["tracks"]:
        return RedirectResponse("/", status_code=303)

    tracks = list(_preview_state["tracks"])
    params = dict(_preview_state["params"])
    _preview_state["tracks"] = []
    _preview_state["params"] = {}

    def do_create():
        _generation_status["running"] = True
        try:
            session = _get_session()
            name_val = params["name"]
            track_ids = [t["id"] for t in tracks]

            if params.get("replace_mode"):
                managed_id = db.get_managed_playlist_id(name_val)
                playlist = tc.find_user_playlist_by_id(session, managed_id) if managed_id else None

                if playlist:
                    if params.get("archive_before"):
                        archive_name = f"{name_val} Archive"
                        current_ids = [str(t.id) for t in playlist.tracks(limit=None)]
                        tc.archive_current_tracks(session, current_ids, archive_name)
                    tc.replace_playlist_tracks(playlist, track_ids)
                else:
                    playlist = tc.create_playlist(
                        session, name_val, "Managed work playlist", track_ids
                    )
                    db.set_managed_playlist(name_val, str(playlist.id))
            else:
                playlist = tc.create_playlist(
                    session, name_val,
                    f"Generated work playlist ({params.get('mood') or 'taste-matched'})",
                    track_ids,
                )

            db.log_generated_playlist(name_val, str(playlist.id), params.get("mood"), tracks)
            total_seconds = sum(t.get("duration_seconds", 0) for t in tracks)
            _generation_status["last_result"] = {
                "name": name_val,
                "track_count": len(tracks),
                "duration_minutes": total_seconds // 60,
                "tracks": [{"title": t["title"], "artist": t["artist"]} for t in tracks],
            }
        except Exception as e:
            logger.error("Confirm failed: %s", e, exc_info=True)
            _generation_status["last_result"] = {"error": str(e)}
        finally:
            _generation_status["running"] = False

    background_tasks.add_task(do_create)
    return RedirectResponse("/", status_code=303)


@app.post("/generate/discard")
async def discard_preview():
    _preview_state["tracks"] = []
    _preview_state["params"] = {}
    return RedirectResponse("/", status_code=303)


@app.post("/blacklist/add")
async def web_blacklist_add(
    track_id: str = Form(...),
    title: str = Form("Unknown"),
    artist: str = Form("Unknown"),
    reason: str = Form(""),
):
    db.blacklist_add(track_id, artist, title, reason)
    return RedirectResponse("/", status_code=303)


@app.post("/blacklist/remove")
async def web_blacklist_remove(track_id: str = Form(...)):
    db.blacklist_remove(track_id)
    return RedirectResponse("/", status_code=303)


@app.get("/api/status")
async def api_status():
    return JSONResponse({
        "generation": _generation_status,
        "has_preview": bool(_preview_state["tracks"]),
        "preview_count": len(_preview_state["tracks"]),
        "llm_available": llm.is_available(),
        "track_count": len(db.get_all_scored_tracks()),
        "last_sync": db.get_last_sync(),
    })


@app.get("/api/playlists")
async def api_playlists():
    return JSONResponse(db.get_generated_playlists(20))


@app.post("/schedule/trigger")
async def trigger_schedule(background_tasks: BackgroundTasks):
    background_tasks.add_task(sched.trigger_now)
    return RedirectResponse("/", status_code=303)
