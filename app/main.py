# app/main.py
from __future__ import annotations

import argparse
from typing import List, Optional

# Pipelines
from app.pipelines import comments, featured, urls, status
from app.pipelines import channels as ch_batch
# We'll add this file next:
from app.pipelines import trending  # noqa: F401

# Firestore helpers
from app.services.firestore import get_flagged_channels


def _parse_categories(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",")]
    return [p for p in parts if p]


def cmd_detect(args: argparse.Namespace) -> None:
    """
    Detection flow:
      1) Trending → store new videos
      2) Comments on new videos → queue Vision (batched) → mark videos fetched
      3) Fetch channel metadata for flagged channels (batched)
      4) Featured expansion from flagged seeds (depth-limited)
      5) URL checks (scrape /about) for seeds + discovered featured
    """
    # 1) trending (implemented in app/pipelines/trending.py next step)
    print("[main] Step 1/5: fetch trending videos")
    trending.run_trending(
        region=args.region,
        categories=_parse_categories(args.categories),
        max_pages=args.trending_pages,
    )

    # 2) comments + Vision
    print("[main] Step 2/5: fetch comments for new videos (Vision queued inside)")
    comments.run_for_new_videos(limit=args.video_limit, like_threshold=args.like_threshold)

    # 3) fetch metadata for flagged channels (batched)
    print("[main] Step 3/5: fetch metadata for flagged channels (batched)")
    flagged = get_flagged_channels(limit=2000)
    if flagged:
        ch_batch.queue_many(flagged)
        ch_batch.flush_all()
    else:
        print("[main] no flagged channels yet")

    # 4) featured expansion (depth-limited)
    print("[main] Step 4/5: featured expansion from flagged seeds")
    discovered = []
    if flagged:
        discovered = featured.expand_featured(
            seed_channel_ids=flagged,
            depth=args.depth,
            max_fanout=args.fanout,
            screenshot_featured=True,
        )
        # fetch metadata for newly discovered featured channels
        ch_batch.flush_all()

    # 5) external URL checks (seeds + discovered)
    print("[main] Step 5/5: external URL checks (/about) + propagation")
    to_check = list(set((flagged or []) + (discovered or [])))
    if to_check:
        urls.check_urls_and_propagate(to_check, propagate_depth=args.depth)
    else:
        print("[main] nothing to check for URLs")

    print("[main] detection run complete ✅")


def cmd_status(args: argparse.Namespace) -> None:
    """Takedown monitor run."""
    status.run_status_check(limit=args.limit, take_takedown_screenshot=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="YouTube Bot Detector MVP")
    sub = p.add_subparsers(dest="cmd", required=True)

    # detect command
    d = sub.add_parser("detect", help="Run detection flow (trending → comments → vision → channels → featured → urls)")
    d.add_argument("--region", default="US", help="Region for trending videos (default: US)")
    d.add_argument("--categories", default=None, help="Comma-separated category IDs (optional)")
    d.add_argument("--trending-pages", type=int, default=1, help="Pages per category to fetch (default: 1)")
    d.add_argument("--video-limit", type=int, default=25, help="Max new videos to process comments for (default: 25)")
    d.add_argument("--like-threshold", type=int, default=10, help="Min likes to queue a commenter for Vision (default: 10)")
    d.add_argument("--depth", type=int, default=2, help="Featured expansion + propagation depth (default: 2)")
    d.add_argument("--fanout", type=int, default=15, help="Max featured neighbors per node (default: 15)")
    d.set_defaults(func=cmd_detect)

    # status command
    s = sub.add_parser("status", help="Run takedown monitor (batch existence checks + screenshots)")
    s.add_argument("--limit", type=int, default=500, help="Max flagged channels to check (default: 500)")
    s.set_defaults(func=cmd_status)

    return p


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
