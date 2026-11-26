"""The tutorial behind the Home Tutorial button, and the Customer Care community link (owner
decision D-155, change requests #20 and #21).

* **Tutorial.** Up to three slots (1-3), each a heading with an optional text and an optional
  MP4 video; a slot exists only once SUPER_ADMIN gave it text or a video, from the Super Admin
  app. A video goes straight from the phone to the private tutorials bucket through a short-lived
  signed PUT; the admin API then checks the stored object (size, MP4 signature). Members get each
  video through a short-lived signed GET, so a change reaches every app on its next refresh, with
  no app release. ``content_version`` changes whenever anything changes, so the app can show its
  unread dot. Nothing is public and no bucket name or object key is returned.
* **Community link.** The Customer Care Telegram button opens ``support.community_link``
  (remote config, set by SUPER_ADMIN), or the owner's link of D-154 until one is set.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.envelope import StrictModel
from strading.db.models.support import TutorialItem
from strading.runtime_config import get_remote_config
from strading.runtime_config.service import COMMUNITY_LINK_KEY
from strading.storage.services import StorageServices

logger = logging.getLogger(__name__)

SLOTS: Final = (1, 2, 3)
VIDEO_CONTENT_TYPE: Final = "video/mp4"
# A tutorial is short; this bounds storage and the phone's download, not the owner's choice.
MAX_VIDEO_BYTES: Final = 300 * 1024 * 1024
MAX_BODY_CHARS: Final = 4000
UPLOAD_TTL: Final = timedelta(minutes=30)
# Long enough to watch the three videos once; the app asks again on every visit.
PLAYBACK_TTL: Final = timedelta(hours=1)
DEFAULT_COMMUNITY_URL: Final = "https://t.me/+ECFGOe8BAiBiY2M1"  # owner, D-154
COMMUNITY_URL_PATTERN: Final = re.compile(r"^https://t\.me/[A-Za-z0-9_+/-]{2,100}$")


def object_key(slot: int, upload_id: uuid.UUID) -> str:
    return f"tutorials/slot{slot}/{upload_id}.mp4"


def is_mp4_header(head: bytes) -> bool:
    """An ISO base media file starts with a box whose type, at bytes 4-7, is ``ftyp``."""
    return len(head) >= 12 and head[4:8] == b"ftyp"


class TutorialOut(StrictModel):
    slot: int
    heading: str
    body: str | None
    video_url: str | None
    updated_at: datetime


class HelpResourcesOut(StrictModel):
    community_url: str
    tutorials: list[TutorialOut]
    # Changes whenever the Super Admin changes anything (the app's unread dot); null when empty.
    content_version: str | None
    expires_at: datetime | None


async def community_url(session: AsyncSession) -> str:
    value = await get_remote_config(session, COMMUNITY_LINK_KEY)
    if isinstance(value, str) and COMMUNITY_URL_PATTERN.fullmatch(value):
        return value
    return DEFAULT_COMMUNITY_URL


async def current_items(session: AsyncSession) -> list[TutorialItem]:
    return list((await session.execute(select(TutorialItem).order_by(TutorialItem.slot))).scalars())


def content_version(items: list[TutorialItem]) -> str | None:
    """One string for the whole tutorial: the slots and when each last changed."""
    if not items:
        return None
    return ";".join(f"{item.slot}:{item.updated_at.isoformat()}" for item in items)


async def help_resources(
    session: AsyncSession, storage: StorageServices | None, *, now: datetime
) -> HelpResourcesOut:
    """What a signed-in member's app shows. Without the tutorials bucket a slot's video is left
    out (its text still shows); a slot with only a video then disappears. Never an error."""
    bucket = storage.buckets.tutorials if storage is not None else None
    rows = await current_items(session)
    items: list[TutorialOut] = []
    videos = 0
    for row in rows:
        url = None
        if row.object_key is not None and storage is not None and bucket is not None:
            try:
                url = storage.signer.signed_get(bucket=bucket, key=row.object_key, ttl=PLAYBACK_TTL)
            except Exception:  # signing failed: leave this video out, never fail the page
                logger.exception("tutorial_url_failed", extra={"slot": row.slot})
        if url is None and row.body is None:
            continue
        videos += url is not None
        items.append(
            TutorialOut(
                slot=row.slot,
                heading=row.heading,
                body=row.body,
                video_url=url,
                updated_at=row.updated_at,
            )
        )
    return HelpResourcesOut(
        community_url=await community_url(session),
        tutorials=items,
        content_version=content_version(rows) if items else None,
        expires_at=now + PLAYBACK_TTL if videos else None,
    )
