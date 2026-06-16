#!/usr/bin/env python3
"""CLI entry point for the Tidal work playlist recommender."""
import os
import sys
import logging
from pathlib import Path

import click
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)

from src import db


@click.group()
def cli():
    """Tidal work playlist recommender."""
    db.init_db()


# ── Auth ───────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--force", is_flag=True, help="Force re-authentication")
def auth(force):
    """Authenticate with Tidal (opens browser)."""
    from src import tidal_client as tc
    click.echo("Authenticating with Tidal...")
    session = tc.get_session(force_reauth=force)
    info = tc.get_user_info(session)
    click.echo(
        f"Logged in as: {info.get('first_name', '')} {info.get('last_name', '')} "
        f"({info.get('email', '')})"
    )
    click.echo("Session saved. You won't need to log in again.")


# ── Sync ───────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--no-expand", is_flag=True, help="Skip expanding favorite artists")
@click.option("--discover", is_flag=True, help="Expand to similar artists via Last.fm")
def sync(no_expand, discover):
    """Sync your Tidal data to the local cache."""
    from src import tidal_client as tc, sync as s
    click.echo("Connecting to Tidal...")
    session = tc.get_session()
    click.echo("Syncing your data...")
    summary = s.sync(session, expand_artists=not no_expand)
    click.echo(f"\nSync complete:")
    click.echo(f"  Favorite tracks:   {summary['favorites']}")
    click.echo(f"  History (alltime): {summary['history_alltime']}")
    click.echo(f"  History (monthly): {summary['history_monthly']}")
    click.echo(f"  History (yearly):  {summary['history_yearly']}")
    if summary.get("daily_mixes"):
        click.echo(f"  Daily mixes:       {summary['daily_mixes']} (used: no history mixes found)")
    click.echo(f"  Total cached:      {summary['total_cached']}")

    if discover:
        click.echo("\nRunning discovery (similar artists via Last.fm)...")
        disc = s.discover(session)
        click.echo(f"  New artists found: {disc['discovery_artists']}")
        click.echo(f"  Discovery tracks:  {disc['discovery_tracks']}")


# ── Generate ───────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--mood", type=click.Choice(["focus", "energized", "chill"]), default=None,
              help="Optional mood/energy filter")
@click.option("--length", default=60, show_default=True, help="Target playlist length in minutes")
@click.option("--name", default=None, help="Playlist name")
@click.option("--no-save", is_flag=True, help="Preview only — don't create Tidal playlist")
@click.option("--no-llm", is_flag=True, help="Skip LM Studio, use algorithmic only")
@click.option("--no-explicit", is_flag=True, help="Exclude explicit tracks")
@click.option("--replace", "replace_mode", is_flag=True,
              help="Replace the existing managed playlist instead of creating a new one")
@click.option("--archive", is_flag=True,
              help="Save current tracks to archive playlist before replacing (requires --replace)")
@click.option("--discover", "with_discover", is_flag=True,
              help="Include discovery tracks (similar artists via Last.fm)")
@click.option("--sync-first", is_flag=True, help="Refresh data from Tidal before generating")
def generate(mood, length, name, no_save, no_llm, no_explicit, replace_mode, archive,
             with_discover, sync_first):
    """Generate a work playlist and add it to Tidal."""
    from src import tidal_client as tc, recommender, sync as s, db, llm
    from datetime import datetime

    session = tc.get_session()

    if sync_first:
        click.echo("Syncing data first...")
        s.sync(session)
        if with_discover:
            click.echo("Running discovery...")
            s.discover(session)

    # Use scored tracks if available (subsequent runs), fall back to raw tracks (first run)
    tracks = db.get_all_scored_tracks()
    if not tracks:
        tracks = db.get_all_tracks()
    if not tracks:
        click.echo("No cached data found. Run 'sync' first or use --sync-first.")
        sys.exit(1)

    blacklist = db.blacklist_ids()
    if blacklist:
        click.echo(f"Blacklist: {len(blacklist)} tracks excluded")

    if not no_llm and llm.is_available():
        click.echo("LM Studio detected — will use AI curation")
    elif not no_llm:
        click.echo("LM Studio not available — using algorithmic selection")

    click.echo(f"Generating {length}-minute playlist from {len(tracks)} cached tracks...")
    if mood:
        click.echo(f"Mood: {mood}")
    if no_explicit:
        click.echo("Excluding explicit tracks")

    selected = recommender.generate(
        tracks,
        length_minutes=length,
        mood=mood,
        use_llm=not no_llm,
        exclude_explicit=no_explicit,
        blacklist=blacklist,
        recent_penalty=True,
    )

    if not selected:
        click.echo("No tracks selected. Try running 'sync' first.")
        sys.exit(1)

    total_seconds = sum(t.get("duration_seconds", 0) for t in selected)
    click.echo(f"\nSelected {len(selected)} tracks ({total_seconds // 60} min {total_seconds % 60} sec):")
    for i, t in enumerate(selected, 1):
        bpm_str = f"  {t['bpm']:.0f}bpm" if t.get("bpm") else ""
        explicit_str = " [E]" if t.get("explicit") else ""
        click.echo(f"  {i:2}. {t['title']} — {t['artist']}{bpm_str}{explicit_str}")

    if no_save:
        click.echo("\n(--no-save: playlist not created in Tidal)")
        return

    playlist_name = name or (
        os.getenv("DEFAULT_PLAYLIST_NAME", "Work Mix")
        if replace_mode
        else f"{os.getenv('DEFAULT_PLAYLIST_NAME', 'Work Mix')} — {datetime.now().strftime('%b %d')}"
    )
    track_ids = [t["id"] for t in selected]

    # Replace mode: update existing managed playlist
    if replace_mode:
        managed_id = db.get_managed_playlist_id(playlist_name)
        playlist = tc.find_user_playlist_by_id(session, managed_id) if managed_id else None

        if playlist:
            if archive:
                archive_name = f"{playlist_name} Archive"
                click.echo(f"Archiving current tracks to '{archive_name}'...")
                current_ids = [str(t.id) for t in playlist.tracks(limit=None)]
                tc.archive_current_tracks(session, current_ids, archive_name)
                click.echo("  Archived.")

            click.echo(f"Replacing playlist '{playlist_name}'...")
            tc.replace_playlist_tracks(playlist, track_ids)
        else:
            click.echo(f"No managed playlist '{playlist_name}' found — creating new...")
            playlist = tc.create_playlist(
                session, playlist_name,
                "Managed work playlist (auto-refreshed)",
                track_ids,
            )
            db.set_managed_playlist(playlist_name, str(playlist.id))

        db.log_generated_playlist(playlist_name, str(playlist.id), mood, selected)
        click.echo(f"Done! Playlist '{playlist_name}' updated.")
    else:
        click.echo(f"\nCreating playlist '{playlist_name}' in Tidal...")
        playlist = tc.create_playlist(
            session, playlist_name,
            f"Generated work playlist ({mood or 'taste-matched'})",
            track_ids,
        )
        db.log_generated_playlist(playlist_name, str(playlist.id), mood, selected)
        click.echo(f"Done! Playlist created.")

    click.echo(f"Tracks: {len(selected)} | Duration: ~{total_seconds // 60} min")


# ── Blacklist ──────────────────────────────────────────────────────────────────

@cli.group()
def blacklist():
    """Manage the track blacklist (never appears in generated playlists)."""


@blacklist.command("add")
@click.argument("track_id")
@click.option("--title", default="Unknown", help="Track title (for display)")
@click.option("--artist", default="Unknown", help="Artist name (for display)")
@click.option("--reason", default="", help="Why this track is blacklisted")
def blacklist_add(track_id, title, artist, reason):
    """Add a track to the blacklist by its Tidal track ID."""
    db.blacklist_add(track_id, artist, title, reason)
    click.echo(f"Blacklisted: {title} — {artist} (ID: {track_id})")


@blacklist.command("remove")
@click.argument("track_id")
def blacklist_remove(track_id):
    """Remove a track from the blacklist."""
    if db.blacklist_remove(track_id):
        click.echo(f"Removed {track_id} from blacklist")
    else:
        click.echo(f"Track {track_id} not in blacklist")


@blacklist.command("list")
def blacklist_list():
    """Show all blacklisted tracks."""
    entries = db.blacklist_get_all()
    if not entries:
        click.echo("Blacklist is empty.")
        return
    click.echo(f"Blacklisted tracks ({len(entries)}):")
    for e in entries:
        reason = f"  ({e['reason']})" if e.get("reason") else ""
        click.echo(f"  {e['track_id']}  {e['title']} — {e['artist']}{reason}")


# ── Status ─────────────────────────────────────────────────────────────────────

@cli.command()
def status():
    """Show cache status, blacklist, and last sync info."""
    from src import db, llm
    last_sync = db.get_last_sync()
    if last_sync:
        click.echo(f"Last sync:       {last_sync['synced_at']}")
        click.echo(f"Favorites:       {last_sync['favorites_count']}")
        click.echo(f"History alltime: {last_sync['history_alltime_count']}")
        click.echo(f"History monthly: {last_sync['history_monthly_count']}")
    else:
        click.echo("No sync recorded yet. Run 'sync' first.")

    tracks = db.get_all_scored_tracks()
    click.echo(f"Cached tracks:   {len(tracks)}")
    click.echo(f"Blacklisted:     {len(db.blacklist_ids())}")

    playlists = db.get_generated_playlists(5)
    if playlists:
        click.echo(f"\nRecent playlists:")
        for p in playlists:
            click.echo(
                f"  [{p['created_at'][:10]}] {p['name']} — "
                f"{p['track_count']} tracks ({p['duration_minutes']:.0f} min)"
            )

    click.echo(f"\nLM Studio:       {'available' if llm.is_available() else 'not running'}")


# ── Web ────────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--port", default=8000, show_default=True)
def web(port):
    """Start the web dashboard."""
    import uvicorn
    click.echo(f"Starting web dashboard at http://localhost:{port}")
    uvicorn.run("web:app", host="0.0.0.0", port=port, reload=True)


if __name__ == "__main__":
    cli()
