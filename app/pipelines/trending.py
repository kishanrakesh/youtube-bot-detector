# app/pipelines/trending.py
from __future__ import annotations

from typing import List, Optional, Set

from app.services.youtube import fetch_trending_videos
from app.services.firestore import save_video_if_new


def run_trending(
    region: str = "US",
    categories: Optional[List[str]] = None,
    max_pages: int = 1,
) -> None:
    """
    Fetch mostPopular videos (optionally by category) and store any unseen ones.
    Idempotent: save_video_if_new() skips already-present docs.

    Args:
      region: ISO 3166-1 alpha-2 country code for trending (default: US)
      categories: optional list of category IDs as strings (e.g., ["1","2"])
      max_pages: pages per category to fetch (keep small to save quota)
    """
    print(f"[trending] region={region} categories={categories or ['ALL']} pages={max_pages}")

    vids = fetch_trending_videos(region=region, category_ids=categories, max_pages=max_pages)
    if not vids:
        print("[trending] no videos returned")
        return

    seen: Set[str] = set()
    saved = 0
    for v in vids:
        vid = v.get("id")
        if not vid or vid in seen:
            continue
        seen.add(vid)
        save_video_if_new(v)
        saved += 1

    print(f"[trending] processed={len(seen)} saved_new={saved}")
