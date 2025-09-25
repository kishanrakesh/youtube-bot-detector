# app/services/youtube.py
from __future__ import annotations

import os
from typing import Dict, List, Optional
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ---------- config ----------
_API_KEY = (
    os.getenv("YOUTUBE_API_KEY")
    or os.getenv("GCLOUD_API_KEY")  # fallback if you already use this name
)
_SERVICE = "youtube"
_VERSION = "v3"

_client = None
def yt():
    """Singleton YouTube client."""
    global _client
    if _client is None:
        if not _API_KEY:
            raise RuntimeError("Missing YOUTUBE_API_KEY (or GCLOUD_API_KEY) env var")
        _client = build(_SERVICE, _VERSION, developerKey=_API_KEY)
    return _client


# ---------- trending videos ----------
def fetch_trending_videos(
    region: str = "US",
    category_ids: Optional[List[str]] = None,
    max_pages: int = 1,
    page_size: int = 50,
) -> List[Dict]:
    """
    Minimal trending fetch.
    Returns a list of YT items with ONLY the fields we care about (id, snippet).
    Quota-friendly: by default fetches just the first page per category.
    """
    results: List[Dict] = []
    cats = category_ids or [None]

    for cat in cats:
        page_token = None
        for _ in range(max_pages):
            try:
                resp = yt().videos().list(
                    part="id,snippet",
                    chart="mostPopular",
                    regionCode=region,
                    videoCategoryId=cat if cat else None,
                    maxResults=page_size,
                    pageToken=page_token,
                ).execute()
            except HttpError as e:
                # Skip category/page on error (keeps pipeline moving)
                print(f"[trending] API error: {e}")
                break

            items = resp.get("items", [])
            # keep minimal shape
            for it in items:
                results.append({
                    "id": it.get("id"),
                    "snippet": {
                        "title": it.get("snippet", {}).get("title"),
                        "publishedAt": it.get("snippet", {}).get("publishedAt"),
                    }
                })
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

    return results


# ---------- comments (stop early when no high-like comments) ----------
def fetch_comments(
    video_id: str,
    like_threshold: int = 10,
    page_size: int = 100,
) -> List[Dict]:
    """
    Fetch commentThreads for a video.
    Stops as soon as we hit a page with NO comments having likeCount >= like_threshold.
    Returns minimal dicts used by Firestore + Vision queue:
      {id, authorChannelId, authorProfileImageUrl, likeCount, publishedAt}
    """
    out: List[Dict] = []
    page_token = None

    while True:
        try:
            resp = yt().commentThreads().list(
                part="id,snippet",
                videoId=video_id,
                maxResults=page_size,
                pageToken=page_token,
                order="relevance",
            ).execute()
        except HttpError as e:
            print(f"[comments] API error video={video_id}: {e}")
            break

        items = resp.get("items", [])
        has_high_like = False

        for it in items:
            top = (it.get("snippet") or {}).get("topLevelComment", {}).get("snippet", {})  # type: ignore
            cid = (it.get("snippet") or {}).get("topLevelComment", {}).get("id")  # type: ignore
            like_count = int(top.get("likeCount", 0))
            if like_count >= like_threshold:
                has_high_like = True

            out.append({
                "id": cid or it.get("id"),
                "authorChannelId": top.get("authorChannelId"),
                "authorProfileImageUrl": top.get("authorProfileImageUrl"),
                "likeCount": like_count,
                "publishedAt": top.get("publishedAt"),
            })

        # Stop when the current page lacks any high-like comments
        if not has_high_like:
            break

        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return out


# ---------- channels metadata (batched by caller) ----------
def fetch_channels(channel_ids: List[str]) -> List[Dict]:
    """
    Batch fetch channel metadata (up to 50 IDs per request).
    Returns full API items; caller writes minimal fields to Firestore.
    """
    if not channel_ids:
        return []

    results: List[Dict] = []
    # chunk manually to be explicit; caller can also pre-batch
    for i in range(0, len(channel_ids), 50):
        batch = channel_ids[i:i + 50]
        try:
            resp = yt().channels().list(
                part="id,snippet,statistics",
                id=",".join(batch),
                maxResults=50,
            ).execute()
        except HttpError as e:
            print(f"[channels] API error: {e}")
            continue
        results.extend(resp.get("items", []))
    return results


# ---------- featured channels ----------
def fetch_featured_channels(channel_id: str) -> List[str]:
    """
    Return featured channel IDs for a given channel.
    Quota: 1 call per source channel.
    """
    try:
        resp = yt().channelSections().list(
            part="contentDetails",
            channelId=channel_id
        ).execute()
    except HttpError as e:
        print(f"[featured] API error channel={channel_id}: {e}")
        return []

    featured: List[str] = []
    for it in resp.get("items", []):
        details = it.get("contentDetails", {}) or {}
        chans = details.get("channels") or []
        # channels is already a list of channel IDs
        for cid in chans:
            featured.append(cid)
    return featured


# ---------- status check (existence) ----------
def check_channels_exist(channel_ids: List[str]) -> Dict[str, bool]:
    """
    Return {channel_id: True/False} for existence using channels.list.
    (If item not returned, treat as removed/suspended.)
    """
    exists_map: Dict[str, bool] = {cid: False for cid in channel_ids}
    if not channel_ids:
        return exists_map

    fetched: List[str] = []
    for i in range(0, len(channel_ids), 50):
        batch = channel_ids[i:i + 50]
        try:
            resp = yt().channels().list(
                part="id",
                id=",".join(batch),
                maxResults=50,
            ).execute()
        except HttpError as e:
            print(f"[status] API error: {e}")
            continue

        items = resp.get("items", []) or []
        for it in items:
            cid = it.get("id")
            if cid:
                exists_map[cid] = True
                fetched.append(cid)

    # Others remain False by default
    return exists_map
