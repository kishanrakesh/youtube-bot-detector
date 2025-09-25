# app/pipelines/vision.py
from __future__ import annotations

from typing import Dict, Tuple, Iterable
from collections import OrderedDict

from google.cloud import vision

from app.services.firestore import flag_channel, append_screenshot
# will add this file later in the guide:
from app.services.screenshots import capture_channel_screenshot  # noqa: F401

VISION_BATCH_SIZE = 16

# Buffer: channel_id -> thumbnail_url (dedup by channel_id)
_thumbnail_buffer: "OrderedDict[str, str]" = OrderedDict()

_client: vision.ImageAnnotatorClient | None = None
def _client_lazy() -> vision.ImageAnnotatorClient:
    global _client
    if _client is None:
        _client = vision.ImageAnnotatorClient()
    return _client

def _is_flagged_safe_search(safe: vision.SafeSearchAnnotation) -> bool:
    """
    Return True if adult or racy is LIKELY/VERY_LIKELY.
    Likelihood enum: UNKNOWN=0, VERY_UNLIKELY=1, UNLIKELY=2, POSSIBLE=3, LIKELY=4, VERY_LIKELY=5
    """
    if not safe:
        return False
    return (safe.adult >= 4) or (safe.racy >= 4)

def queue_thumbnail(channel_id: str, thumbnail_url: str) -> None:
    """
    Queue a channel thumbnail for SafeSearch detection. Deduplicates per channel_id.
    Flushes automatically when the buffer reaches VISION_BATCH_SIZE.
    """
    if channel_id not in _thumbnail_buffer:
        _thumbnail_buffer[channel_id] = thumbnail_url
    if len(_thumbnail_buffer) >= VISION_BATCH_SIZE:
        flush_thumbnail_buffer()

def flush_thumbnail_buffer() -> Dict[str, bool]:
    """
    Flush the current buffer to Vision API in a single batch.
    Returns {channel_id: flagged_bool} for processed entries.
    """
    global _thumbnail_buffer
    if not _thumbnail_buffer:
        return {}

    # Build request list
    reqs = []
    keys = list(_thumbnail_buffer.keys())
    vals = list(_thumbnail_buffer.values())
    for url in vals:
        reqs.append(vision.AnnotateImageRequest(
            image=vision.Image(source=vision.ImageSource(image_uri=url)),
            features=[vision.Feature(type_=vision.Feature.Type.SAFE_SEARCH_DETECTION)]
        ))

    flagged_map: Dict[str, bool] = {}
    try:
        responses = _client_lazy().batch_annotate_images(requests=reqs).responses
    except Exception as e:
        # If the whole batch failed, keep buffer intact so caller can retry later.
        print(f"[vision] batch_annotate_images error: {e}")
        return {}

    # Process results 1:1 with buffer order
    for idx, res in enumerate(responses):
        cid = keys[idx]
        if res.error and res.error.message:
            print(f"[vision] item error channel={cid}: {res.error.message}")
            flagged_map[cid] = False
            continue

        if _is_flagged_safe_search(res.safe_search_annotation):
            flagged_map[cid] = True
            # Mark as suspected bot with reason
            flag_channel(cid, "VISION_RACY")
            # Capture and attach evidence screenshot
            try:
                gcs_uri = capture_channel_screenshot(cid, evidence_type="flag_evidence")
                append_screenshot(cid, "flag_evidence", gcs_uri)
            except Exception as se:
                # Screenshot failures shouldn't block flagging
                print(f"[vision] screenshot failed for {cid}: {se}")
        else:
            flagged_map[cid] = False

    # Clear buffer after processing
    _thumbnail_buffer = OrderedDict()
    return flagged_map

def process_pairs(pairs: Iterable[Tuple[str, str]]) -> Dict[str, bool]:
    """
    Convenience: feed an iterable of (channel_id, thumbnail_url) and ensure all are flushed.
    Returns a map of channel_id -> flagged_bool.
    """
    flagged_total: Dict[str, bool] = {}
    for cid, url in pairs:
        queue_thumbnail(cid, url)
    # final flush to process any stragglers < batch size
    res = flush_thumbnail_buffer()
    flagged_total.update(res)
    return flagged_total
