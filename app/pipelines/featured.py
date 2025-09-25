# app/pipelines/featured.py
from __future__ import annotations

from typing import Iterable, List, Set, Dict

from app.services.youtube import fetch_featured_channels
from app.pipelines.channels import queue_many
from app.services.firestore import db, append_screenshot
from app.services.screenshots import capture_channel_screenshot


def _record_edges(src: str, dsts: Iterable[str]) -> int:
    """
    Upsert edges src -> dst into Firestore collection 'channel_featured_edges'.
    Doc ID: '{src}_{dst}' so repeated crawls are idempotent.
    """
    batch = db().batch()
    count = 0
    for dst in dsts:
        if not dst or dst == src:
            continue
        doc_id = f"{src}_{dst}"
        ref = db().collection("channel_featured_edges").document(doc_id)
        batch.set(ref, {
            "srcChannelId": src,
            "dstChannelId": dst,
            "observedAt": db().SERVER_TIMESTAMP if hasattr(db(), "SERVER_TIMESTAMP") else None,  # fallback safe
        }, merge=True)
        count += 1
        if count % 400 == 0:
            batch.commit()
            batch = db().batch()
    batch.commit()
    return count


def expand_featured(
    seed_channel_ids: List[str],
    depth: int = 2,
    max_fanout: int = 15,
    screenshot_featured: bool = True,
) -> List[str]:
    """
    BFS over 'featured channels' edges with guardrails:
      - depth: max hops from seeds (default 2)
      - max_fanout: at most N neighbors per node (default 15)
    Effects:
      - Records edges in Firestore
      - Queues discovered channels for batched metadata fetch
      - (Optional) Captures screenshots of discovered featured channels as evidence
    Returns:
      - List of all discovered channel IDs (excluding seeds)
    """
    if not seed_channel_ids:
        print("[featured] No seeds provided.")
        return []

    seen: Set[str] = set(seed_channel_ids)
    frontier: Set[str] = set(seed_channel_ids)
    discovered: Set[str] = set()

    for d in range(depth):
        if not frontier:
            break
        print(f"[featured] depth={d+1}/{depth} frontier={len(frontier)}")

        next_frontier: Set[str] = set()

        for src in list(frontier):
            try:
                neighbors = fetch_featured_channels(src)
            except Exception as e:
                print(f"[featured] fetch error src={src}: {e}")
                continue

            # Apply fanout cap + dedupe against already seen
            fresh = []
            for cid in neighbors:
                if cid and cid not in seen:
                    fresh.append(cid)
                    seen.add(cid)
                    discovered.add(cid)
                    if len(fresh) >= max_fanout:
                        break

            if not fresh:
                continue

            # Record edges and queue channels for batched metadata fetch
            _record_edges(src, fresh)
            queue_many(fresh)
            next_frontier.update(fresh)

            # Optional: capture screenshots for evidence
            if screenshot_featured:
                for cid in fresh:
                    try:
                        uri = capture_channel_screenshot(cid, evidence_type="flag_evidence", page="channel")
                        append_screenshot(cid, "flag_evidence", uri)
                    except Exception as se:
                        print(f"[featured] screenshot failed for {cid}: {se}")

        frontier = next_frontier

    print(f"[featured] discovered={len(discovered)} channels (depth≤{depth}, fanout≤{max_fanout})")
    return list(discovered)
