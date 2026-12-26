from __future__ import annotations

import re
from typing import Sequence, TypeVar

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
SERIES_MARKER_RE = re.compile(
    r"#\s*(?:s|س)\s*(\d+)(?:\s*(?:e|ep|ح)?\s*[-_:]?\s*(\d+))?",
    re.IGNORECASE,
)
QUALITY_RE = re.compile(r"[\s_\-:]*(?<!\d)(1080|720|480)\s*p?(?!\d)", re.IGNORECASE)
# Any "<pixels>p" marker, as forwarded files carry ("576p HQ", "432p").
QUALITY_PX_RE = re.compile(r"(?<!\d)(\d{3,4})\s*p(?![\w])", re.IGNORECASE)
DEFAULT_QUALITY = "720"
KNOWN_QUALITIES = ("1080", "720", "480")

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


def quality_from_pixels(pixels: int) -> str:
    """Fold a real resolution (576p, 432p, 1080p ...) onto a known quality bucket."""
    if pixels >= 1000:
        return "1080"
    if pixels >= 600:
        return "720"
    return "480"


def parse_quality(caption: str | None) -> str:
    """Read a quality from a caption, tag message or forwarded file; default 720."""
    if not caption:
        return DEFAULT_QUALITY
    normalized = _normalize_caption(caption)
    rest = SERIES_MARKER_RE.sub(" ", normalized)
    pixels = QUALITY_PX_RE.search(rest)
    if pixels:
        return quality_from_pixels(int(pixels.group(1)))
    match = QUALITY_RE.search(rest)
    return match.group(1) if match else DEFAULT_QUALITY


def normalize_quality(raw: str | None) -> str | None:
    """Turn an admin argument like '1080', '720' or '480' into a quality; None if invalid."""
    if raw is None:
        return None
    text = _normalize_caption(str(raw)).strip().lower()
    if not text:
        return None
    match = re.fullmatch(r"(1080|720|480)\s*p?", text)
    return match.group(1) if match else None


def quality_sort_key(quality: str | None) -> tuple[int, str]:
    value = str(quality or "")
    order = KNOWN_QUALITIES.index(value) if value in KNOWN_QUALITIES else len(KNOWN_QUALITIES)
    return order, value


def clean_caption(caption: str | None) -> str:
    text = SERIES_MARKER_RE.sub("", _normalize_caption(caption or ""))
    text = QUALITY_PX_RE.sub("", text)
    text = QUALITY_RE.sub("", text)
    text = " ".join(text.split())
    return text[:300]


def truncate(text: str, limit: int = 36) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"
