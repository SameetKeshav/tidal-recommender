"""APScheduler job definitions."""
import os
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def _run_scheduled_generation():
    from src import tidal_client as tc, recommender, sync, db

    length = int(os.getenv("DEFAULT_PLAYLIST_LENGTH_MINUTES", "60"))
    name = os.getenv("DEFAULT_PLAYLIST_NAME", "Work Mix")

    try:
        session = tc.get_session()
        tracks = sync.get_all_tracks_for_recommendation(session)

        if not tracks:
            logger.warning("Scheduler: no tracks available for playlist generation")
            return

        selected = recommender.generate(tracks, length_minutes=length)
        if not selected:
            logger.warning("Scheduler: recommender returned no tracks")
            return

        from datetime import datetime
        dated_name = f"{name} — {datetime.now().strftime('%b %d')}"
        track_ids = [t["id"] for t in selected]
        playlist = tc.create_playlist(session, dated_name, "Auto-generated work playlist", track_ids)
        db.log_generated_playlist(dated_name, str(playlist.id), None, selected)
        logger.info("Scheduler: created playlist '%s' with %d tracks", dated_name, len(selected))

    except Exception as e:
        logger.error("Scheduler: generation failed: %s", e, exc_info=True)


def start(app_context=None) -> BackgroundScheduler:
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler

    _scheduler = BackgroundScheduler()
    _scheduler.add_job(
        _run_scheduled_generation,
        trigger=CronTrigger(
            day_of_week=os.getenv("SCHEDULE_DAY_OF_WEEK", "mon"),
            hour=int(os.getenv("SCHEDULE_HOUR", "8")),
            minute=int(os.getenv("SCHEDULE_MINUTE", "0")),
        ),
        id="weekly_playlist",
        name="Weekly work playlist generation",
        replace_existing=True,
    )
    _scheduler.start()
    logger.info(
        "Scheduler started: %s at %s:%s",
        os.getenv("SCHEDULE_DAY_OF_WEEK", "mon"),
        os.getenv("SCHEDULE_HOUR", "8"),
        os.getenv("SCHEDULE_MINUTE", "0"),
    )
    return _scheduler


def stop():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown()
        _scheduler = None


def trigger_now():
    _run_scheduled_generation()
