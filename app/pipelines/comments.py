# app/pipelines/comments.py
from __future__ import annotations

from typing import List, Dict

from app.services.firestore import (
    load_new_videos,
    save_comments,
    mark_video_comments_fetched,
)
from app.services.youtube import fetch_comments
from app.pipelines.vision import queue_thumbnail, flush_thumbnail_buffer


def _collect_vision_candidates(comments: List[Dict], like_threshold: int) -> int:
    """
    Push author thumbnails from high-like comments into the Vision queue.
    Returns how many candidates were queued.
    """
    queued = 0
    for c in comments:
        try:
            if int(c.get("likeCount", 0)) < like_threshold:
                continue
            channel_id = c.get("authorChannelId")
            thumb_url = c.get("authorProfileImageUrl")
            if not channel_id or not thumb_url:
                continue
            queue_thumbnail(channel_id, thumb_url)
            queued += 1
        except Exception:
            # Skip any malformed comment safely
            continue
    return queued


def run_for_new_videos(limit: int = 25, like_threshold: int = 10) -> None:
    """
    Fetch comments for videos where is_comments_fetched == False.
    Stops early per video when fetch_comments detects a low-like page.
    Queues Vision checks for author thumbnails meeting the like threshold.
    """
    videos = load_new_videos(limit=limit)
    if not videos:
        print("[comments] No new videos to process.")
        return

    print(f"[comments] Processing {len(videos)} videos (limit={limit})")

    for v in videos:
        vid = v["id"]
        print(f"[comments] → video {vid}")

        comments = fetch_comments(video_id=vid, like_threshold=like_threshold)
        total_saved = save_comments(vid, comments)
        queued = _collect_vision_candidates(comments, like_threshold=like_threshold)

        mark_video_comments_fetched(video_id=vid, total=total_saved)
        print(f"[comments] video={vid} saved={total_saved} queued_for_vision={queued}")

    # Ensure any remainder (<16) gets processed by Vision
    flush_thumbnail_buffer()
