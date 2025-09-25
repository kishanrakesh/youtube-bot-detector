# app/services/screenshots.py
from __future__ import annotations

import io
import os
import uuid
from typing import Literal

from google.cloud import storage
from playwright.sync_api import sync_playwright

# --------- config ---------
SCREENSHOT_BUCKET = os.getenv("SCREENSHOT_BUCKET", "yt-bot-screens")
PAGE_TIMEOUT_MS = int(os.getenv("PAGE_TIMEOUT_MS", "20000"))

_storage_client: storage.Client | None = None
def _bucket():
    global _storage_client
    if _storage_client is None:
        _storage_client = storage.Client()
    return _storage_client.bucket(SCREENSHOT_BUCKET)


def _upload_png(channel_id: str, png_bytes: bytes, evidence_type: str, page_kind: str) -> str:
    path = f"screenshots/{channel_id}/{evidence_type}/{page_kind}_{uuid.uuid4().hex}.png"
    blob = _bucket().blob(path)
    blob.upload_from_file(io.BytesIO(png_bytes), content_type="image/png")
    return f"gs://{SCREENSHOT_BUCKET}/{path}"


def _channel_url(channel_id: str, page: Literal["channel", "about"] = "channel") -> str:
    base = f"https://www.youtube.com/channel/{channel_id}"
    return base if page == "channel" else f"{base}/about"


def capture_channel_screenshot(
    channel_id: str,
    evidence_type: Literal["flag_evidence", "takedown_evidence", "link_evidence"] = "flag_evidence",
    page: Literal["channel", "about"] = "channel",
    full_page: bool = True,
) -> str:
    """
    Capture a screenshot of a channel page and upload to GCS.
    Returns the gs:// URI.

    - evidence_type tags where this will be stored in your Firestore ('flag_evidence', 'takedown_evidence', etc.)
    - page='channel' for main page, 'about' for external links evidence
    """
    url = _channel_url(channel_id, page=page)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-setuid-sandbox",
            ],
        )
        try:
            page_obj = browser.new_page()
            page_obj.goto(url, timeout=PAGE_TIMEOUT_MS, wait_until="domcontentloaded")
            png = page_obj.screenshot(full_page=full_page)
        finally:
            browser.close()

    return _upload_png(channel_id, png, evidence_type=evidence_type, page_kind=page)
