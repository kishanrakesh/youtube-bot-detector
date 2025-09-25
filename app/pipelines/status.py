# app/pipelines/status.py
from __future__ import annotations

from typing import List
from google.cloud import firestore as gcf

from app.services.youtube import check_channels_exist
from app.services.firestore import (
    db,
    get_flagged_channels_needing_status_check,
    mark_channel_removed,
)
from app.services.screenshots import capture_channel_screenshot


def _mark_exists_now(channel_id: str) -> None:
    """Set existsNow=True and bump lastCheckedAt."""
    db().collection("channels").document(channel_id).set({
        "existsNow": True,
        "lastCheckedAt": gcf.SERVER_TIMESTAMP,
    }, merge=True)


def run_status_check(limit: int = 500, take_takedown_screenshot: bool = True) -> None:
    """
    Periodic task:
      - Load suspected bots that still appear 'existing'
      - Batch-check existence via channels.list
      - For those now gone, mark takenDownAt and capture 'takedown_evidence' screenshot
    """
    ids: List[str] = get_flagged_channels_needing_status_check(limit=limit)
    if not ids:
        print("[status] No flagged channels need checking.")
        return

    print(f"[status] Checking {len(ids)} flagged channels for takedown...")
    exists_map = check_channels_exist(ids)  # batches of 50 under the hood

    gone = 0
    alive = 0
    for cid in ids:
        exists = bool(exists_map.get(cid, False))
        if exists:
            _mark_exists_now(cid)
            alive += 1
        else:
            screenshot_uri = None
            if take_takedown_screenshot:
                try:
                    screenshot_uri = capture_channel_screenshot(
                        cid,
                        evidence_type="takedown_evidence",
                        page="channel",
                        full_page=True,
                    )
                except Exception as se:
                    print(f"[status] screenshot failed for {cid}: {se}")
            mark_channel_removed(cid, screenshot_uri=screenshot_uri)
            gone += 1

    print(f"[status] done → alive={alive}, taken_down={gone}")
