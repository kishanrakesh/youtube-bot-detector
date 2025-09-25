# app/pipelines/channels.py
from __future__ import annotations

from typing import Iterable, List, Set

from app.services.youtube import fetch_channels
from app.services.firestore import update_channel_batch

CHANNEL_BATCH_SIZE = 50

# In-memory buffer; deduplicates channel IDs across the run
_channel_buffer: Set[str] = set()


def queue_channel(channel_id: str) -> None:
    """
    Add a channel ID to the batch buffer (deduplicated).
    Automatically flushes when the buffer reaches CHANNEL_BATCH_SIZE.
    """
    if not channel_id:
        return
    _channel_buffer.add(channel_id)
    if len(_channel_buffer) >= CHANNEL_BATCH_SIZE:
        flush_once()


def queue_many(channel_ids: Iterable[str]) -> None:
    """Add many channel IDs at once (deduplicated)."""
    for cid in channel_ids:
        if cid:
            _channel_buffer.add(cid)
    if len(_channel_buffer) >= CHANNEL_BATCH_SIZE:
        flush_once()


def flush_once() -> int:
    """
    Flush up to CHANNEL_BATCH_SIZE IDs from the buffer (one API call).
    Returns number of channels processed.
    """
    global _channel_buffer
    if not _channel_buffer:
        return 0

    # Pop up to 50 IDs for this batch
    batch: List[str] = []
    while _channel_buffer and len(batch) < CHANNEL_BATCH_SIZE:
        batch.append(_channel_buffer.pop())

    items = fetch_channels(batch)  # YouTube API (part=id,snippet,statistics)
    if items:
        update_channel_batch(items)  # Firestore upsert (minimal fields)
    return len(items or [])


def flush_all() -> int:
    """
    Flush until the buffer is empty.
    Returns total number of channels processed.
    """
    total = 0
    while _channel_buffer:
        total += flush_once()
    return total


def buffer_size() -> int:
    """For logging/metrics."""
    return len(_channel_buffer)
