import os
import subprocess
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from datetime import datetime
from typing import List

from backend.database import get_db
from backend.models import SyncLog
from backend.schemas import SyncNowResponse, SyncLogRead

router = APIRouter()

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PYTHON = os.path.join(_PROJECT_ROOT, "backend", ".venv", "bin", "python3")
_NODE = os.path.expanduser("~/.nvm/versions/node/v22.12.0/bin/node")
_VERCEL = os.path.expanduser("~/.nvm/versions/node/v22.12.0/bin/vercel")


@router.post("/admin/sync-now", response_model=SyncNowResponse)
def sync_now():
    from backend.scheduler import trigger_sync_now
    job_id = trigger_sync_now()
    return SyncNowResponse(message="Sync triggered", job_id=job_id)


@router.post("/admin/sync-now/series", response_model=SyncNowResponse)
def sync_now_series():
    from backend.scheduler import trigger_sync_series_now
    job_id = trigger_sync_series_now()
    return SyncNowResponse(message="Series sync triggered", job_id=job_id)


@router.post("/admin/sync-now/reprints", response_model=SyncNowResponse)
def sync_now_reprints():
    from backend.scheduler import trigger_sync_reprints_now
    job_id = trigger_sync_reprints_now()
    return SyncNowResponse(message="Reprints sync triggered", job_id=job_id)


@router.post("/admin/sync-now/artists", response_model=SyncNowResponse)
def sync_now_artists():
    from backend.scheduler import trigger_sync_artists_now
    job_id = trigger_sync_artists_now()
    return SyncNowResponse(message="Artists sync triggered", job_id=job_id)


@router.post("/admin/publish")
def publish_to_vercel():
    """Export static data, commit, and deploy to Vercel. Runs synchronously (~60s)."""
    try:
        # 1. Export static JSON files
        r = subprocess.run(
            [_PYTHON, "backend/scripts/export_static.py"],
            cwd=_PROJECT_ROOT, capture_output=True, text=True, timeout=60
        )
        if r.returncode != 0:
            raise HTTPException(status_code=500, detail=f"Export failed: {r.stderr}")

        # 2. Stage data files
        subprocess.run(
            ["git", "add", "frontend/public/data/", "config/watchlist.yaml"],
            cwd=_PROJECT_ROOT, check=True
        )

        # 3. Commit only if there are staged changes
        diff = subprocess.run(
            ["git", "diff", "--staged", "--quiet"],
            cwd=_PROJECT_ROOT
        )
        if diff.returncode != 0:
            subprocess.run(
                ["git", "commit", "-m", "chore: update static data"],
                cwd=_PROJECT_ROOT, check=True
            )

        # 4. Deploy to Vercel
        r = subprocess.run(
            [_NODE, _VERCEL, "--prod", "--yes"],
            cwd=_PROJECT_ROOT, capture_output=True, text=True, timeout=180
        )
        if r.returncode != 0:
            raise HTTPException(status_code=500, detail=f"Vercel deploy failed: {r.stderr}")

        return SyncNowResponse(message="Published to Vercel ✓", job_id="publish")

    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Publish timed out")


@router.post("/admin/locg-login")
def locg_login():
    """
    Open a headed real Chrome browser so the user can log into LoCG manually.
    Waits up to 5 minutes for a successful login, then saves the session to disk.
    """
    import asyncio
    from backend.locg.browser import capture_locg_session
    loop = asyncio.new_event_loop()
    try:
        success = loop.run_until_complete(capture_locg_session(timeout_seconds=300))
        if success:
            return {"message": "LoCG session captured — syncs will now reuse this session"}
        raise HTTPException(
            status_code=408,
            detail="Chrome is already open or login timed out. Close Chrome and try again, or paste cookies manually below.",
        )
    finally:
        loop.close()


class SetSessionRequest(BaseModel):
    ci_session: str
    cf_clearance: str


@router.post("/admin/set-session")
def set_session(body: SetSessionRequest):
    """
    Accept ci_session and cf_clearance cookie values pasted from the user's browser
    and write them to the saved session file so syncs can reuse them.
    """
    import json, time, math
    from backend.locg.browser import _SESSION_PATH

    # One year from now as UNIX timestamp (cookies expire in browser anyway)
    expires = math.floor(time.time()) + 365 * 24 * 3600

    session = {
        "cookies": [
            {
                "name": "ci_session",
                "value": body.ci_session.strip(),
                "domain": ".leagueofcomicgeeks.com",
                "path": "/",
                "expires": expires,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            },
            {
                "name": "cf_clearance",
                "value": body.cf_clearance.strip(),
                "domain": ".leagueofcomicgeeks.com",
                "path": "/",
                "expires": expires,
                "httpOnly": True,
                "secure": True,
                "sameSite": "None",
            },
        ],
        "origins": [],
    }

    os.makedirs(os.path.dirname(_SESSION_PATH), exist_ok=True)
    with open(_SESSION_PATH, "w") as f:
        json.dump(session, f, indent=2)

    return {"message": "Session saved — run a sync to verify it works"}


@router.get("/admin/sync-log", response_model=List[SyncLogRead])
def get_sync_log(db: Session = Depends(get_db)):
    return (
        db.query(SyncLog)
        .order_by(SyncLog.started_at.desc())
        .limit(50)
        .all()
    )
