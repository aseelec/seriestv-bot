from __future__ import annotations

import re
from typing import Sequence, TypeVar

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
SERIES_MARKER_RE = re.compile(
    r"#\s*(?:s|س)\s*(\d+)(?:\s*(?:e|ep|ح)?\s*[-_:]?\s*(\d+))?",
    re.IGNORECASE,
)

T = TypeVar("T")


def _normalize_caption(text: str) -> str:
    """Remove bidi/zero-width marks and convert Arabic-Indic digits to ASCII."""
    return _INVISIBLE_CHARS_RE.sub("", text).translate(_ARABIC_DIGITS)


def chunk(items: Sequence[T], size: int) -> list[list[T]]:
    """Split items into rows of at most `size` (for inline keyboards laid out sideways)."""
    size = max(1, size)
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def extract_media(message) -> tuple[str, str] | None:
    """Return (media_type, file_id) for a Telegram message with a playable payload."""
    if getattr(message, "video", None):
        return "video", message.video.file_id
    if getattr(message, "animation", None):
        return "animation", message.animation.file_id
    if getattr(message, "document", None):
        return "document", message.document.file_id
    return None


def parse_series_marker(caption: str | None) -> tuple[int | None, int | None]:
    """Parse #s<series_id> or #s<series_id>e<episode_number> from a caption."""
    if not caption:
        return None, None
    match = SERIES_MARKER_RE.search(_normalize_caption(caption))
    if not match:
        return None, None
    series_id = int(match.group(1))
    episode_number = int(match.group(2)) if match.group(2) else None
    return series_id, episode_number


def clean_caption(caption: str | None) -> str:
    text = SERIES_MARKER_RE.sub("", _normalize_caption(caption or ""))
    text = " ".join(text.split())
    return text[:300]


def truncate(text: str, limit: int = 36) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"
