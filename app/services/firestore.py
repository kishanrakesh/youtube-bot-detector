# app/services/firestore.py
from __future__ import annotations

from typing import Iterable, List, Dict, Optional
from datetime import datetime
from google.cloud import firestore

# ---------- client (singleton) ----------
_db: Optional[firestore.Client] = None
def db() -> firestore.Client:
    global _db
    if _db is None:
        _db = firestore.Client()
    return _db

# ---------- videos ----------
def save_video_if_new(video: Dict) -> None:
    """
    Store a trending video doc if it doesn't exist.
    Expects a minimal YT item: {"id": "...", "snippet": {"title": "...", "publishedAt": "..."}}
    """
    vid = video["id"]
    title = video.get("snippet", {}).get("title")
    published_at = video.get("snippet", {}).get("publishedAt")

    ref = db().collection("videos").document(vid)
    snap = ref.get()
    if not snap.exists:
        ref.set({
            "title": title,
            "publishedAt": published_at,
            "is_comments_fetched": False,
            "total_fetched_comments": 0,
            "first_seen": firestore.SERVER_TIMESTAMP,
        }, merge=True)

def load_new_videos(limit: int = 50) -> List[Dict]:
    """Return videos where comments are not fetched yet."""
    q = (db().collection("videos")
         .where("is_comments_fetched", "==", False)
         .limit(limit))
    out = []
    for d in q.stream():
        item = d.to_dict()
        item["id"] = d.id
        out.append(item)
    return out

def mark_video_comments_fetched(video_id: str, total: int) -> None:
    db().collection("videos").document(video_id).set({
        "is_comments_fetched": True,
        "total_fetched_comments": total,
        "comments_fetched_at": firestore.SERVER_TIMESTAMP,
    }, merge=True)

# ---------- comments ----------
def save_comments(video_id: str, comments: Iterable[Dict]) -> int:
    """
    Save minimal comment docs (id, videoId, authorChannelId, likeCount, authorProfileImageUrl, publishedAt).
    """
    batch = db().batch()
    count = 0
    for c in comments:
        cid = c["id"]
        ref = db().collection("comments").document(cid)
        batch.set(ref, {
            "id": cid,
            "videoId": video_id,
            "authorChannelId": c.get("authorChannelId"),
            "authorProfileImageUrl": c.get("authorProfileImageUrl"),
            "likeCount": int(c.get("likeCount", 0)),
            "publishedAt": c.get("publishedAt"),
            "fetchedAt": firestore.SERVER_TIMESTAMP,
        }, merge=True)
        count += 1
        if count % 400 == 0:
            batch.commit()
            batch = db().batch()
    batch.commit()
    return count

# ---------- channels: flags & metadata ----------
def _ensure_first_flagged_txn(transaction, ref: firestore.DocumentReference, reason: str):
    snap = ref.get(transaction=transaction)
    data = snap.to_dict() if snap.exists else {}
    reasons = set(data.get("flagReasons", [])) if data else set()
    reasons.add(reason)
    update = {
        "suspectedBot": True,
        "flagReasons": list(reasons),
        "updatedAt": firestore.SERVER_TIMESTAMP,
    }
    if not data or not data.get("firstFlaggedAt"):
        update["firstFlaggedAt"] = firestore.SERVER_TIMESTAMP
    transaction.set(ref, update, merge=True)

def flag_channel(channel_id: str, reason: str) -> None:
    """Mark a channel as suspected bot and add a reason (idempotent)."""
    ref = db().collection("channels").document(channel_id)
    txn = db().transaction()
    txn.call(_ensure_first_flagged_txn, ref, reason)

def flag_channel_with_links(channel_id: str, links: List[str]) -> None:
    """Flag channel for external links and store them."""
    ref = db().collection("channels").document(channel_id)
    txn = db().transaction()

    @firestore.transactional
    def _tx(transaction):
        snap = ref.get(transaction=transaction)
        existing = snap.to_dict() if snap.exists else {}
        domains = list({*(existing.get("externalLinks", []) or []), *links})
        transaction.set(ref, {
            "externalLinks": domains,
            "linksCheckedAt": firestore.SERVER_TIMESTAMP,
        }, merge=True)
        _ensure_first_flagged_txn(transaction, ref, "EXTERNAL_LINK")

    _tx(txn)

def append_screenshot(channel_id: str, evidence_type: str, gcs_uri: str) -> None:
    db().collection("channels").document(channel_id).set({
        "screenshots": firestore.ArrayUnion([{
            "type": evidence_type,
            "gcsUri": gcs_uri,
            "capturedAt": firestore.SERVER_TIMESTAMP
        }])
    }, merge=True)

def update_channel(channel_id: str, fields: Dict) -> None:
    """Generic merge update for a channel doc."""
    db().collection("channels").document(channel_id).set(fields, merge=True)

def update_channel_batch(youtube_channel_items: List[Dict]) -> None:
    """
    Batch upsert minimal channel metadata from YouTube channels.list items.
    Only writes what we actually use.
    """
    batch = db().batch()
    count = 0
    for item in youtube_channel_items:
        cid = item["id"]
        snip = item.get("snippet", {}) or {}
        ref = db().collection("channels").document(cid)
        payload = {
            "title": snip.get("title"),
            "publishedAt": snip.get("publishedAt"),  # channel creation
            "existsNow": True,
            "lastCheckedAt": firestore.SERVER_TIMESTAMP,
            "lastMetadataRefreshAt": firestore.SERVER_TIMESTAMP,
        }
        batch.set(ref, payload, merge=True)
        count += 1
        if count % 400 == 0:
            batch.commit()
            batch = db().batch()
    batch.commit()

def get_flagged_channels(limit: int = 500) -> List[str]:
    """IDs of channels already suspected as bots."""
    q = (db().collection("channels")
         .where("suspectedBot", "==", True)
         .limit(limit))
    return [d.id for d in q.stream()]

def get_flagged_channels_needing_status_check(limit: int = 500) -> List[str]:
    """
    Channels suspected as bots that are still marked as existing (or missing the flag).
    """
    q = (db().collection("channels")
         .where("suspectedBot", "==", True)
         .where("existsNow", "in", [True, None])
         .limit(limit))
    return [d.id for d in q.stream()]

def mark_channel_removed(channel_id: str, screenshot_uri: Optional[str] = None) -> None:
    payload = {
        "existsNow": False,
        "takenDownAt": firestore.SERVER_TIMESTAMP,
        "lastCheckedAt": firestore.SERVER_TIMESTAMP,
    }
    ref = db().collection("channels").document(channel_id)
    if screenshot_uri:
        # append screenshot evidence in same write
        payload["screenshots"] = firestore.ArrayUnion([{
            "type": "takedown_evidence",
            "gcsUri": screenshot_uri,
            "capturedAt": firestore.SERVER_TIMESTAMP
        }])
    ref.set(payload, merge=True)
