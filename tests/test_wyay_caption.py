"""Forwarded «شاهد وياي» files carry their own series/episode/quality data."""

import unittest

from app.handlers.admin_tags import _episode_from_caption, _normalize
from app.utils import DEFAULT_QUALITY, clean_caption, parse_quality, parse_series_marker

WYAY_576 = "مـسـ ❪ #بـخـمـس_ارواح ❫ | حـ ❪26❫ | [ 576p HQ ]"
WYAY_1080 = "مـسـ ❪ #حـب_اسـود ❫ | حـ ❪60❫ | [ 1080p HQ ]"
WYAY_432 = "مـسـ ❪ #سـكـرة_الحـب ❫ | حـ ❪8❫ | [ 432p HQ ]"
TITLES = ("بخمس أرواح", "حب اسود", "سكرة الحب")


class WyayCaptionTest(unittest.TestCase):
    def test_normalize_strips_stretching_and_punctuation(self) -> None:
        self.assertEqual(_normalize(WYAY_576), "مس بخمس ارواح ح 26 576p hq")
        self.assertEqual(_normalize("سكرة الحب"), "سكره الحب")
        self.assertIn("سكره الحب", _normalize(WYAY_432))

    def test_episode_from_forwarded_caption(self) -> None:
        self.assertEqual(_episode_from_caption(_normalize(WYAY_576)), 26)
        self.assertEqual(_episode_from_caption(_normalize(WYAY_1080)), 60)
        self.assertEqual(_episode_from_caption(_normalize(WYAY_432)), 8)

    def test_quality_from_real_resolution(self) -> None:
        self.assertEqual(parse_quality(WYAY_576), "480")
        self.assertEqual(parse_quality(WYAY_1080), "1080")
        self.assertEqual(parse_quality(WYAY_432), "480")
        self.assertEqual(
            parse_quality("مـسـ ❪ #حـب_اسـود ❫ | حـ ❪26❫ | [ 720p HQ ]"), "720"
        )

    def test_quality_markers_still_win(self) -> None:
        self.assertEqual(parse_quality("#s2e59 720"), "720")
        self.assertEqual(parse_quality("#s2e59 480p"), "480")
        self.assertEqual(parse_quality("#s2e59"), DEFAULT_QUALITY)
        self.assertEqual(parse_series_marker("#s2e480"), (2, 480))

    def test_series_title_is_found_in_forwarded_caption(self) -> None:
        for caption, expected in zip((WYAY_576, WYAY_1080, WYAY_432), TITLES):
            normalized = _normalize(caption)
            found = max(
                (title for title in TITLES if _normalize(title) in normalized),
                key=lambda title: len(_normalize(title)),
                default=None,
            )
            self.assertEqual(found, expected)

    def test_clean_caption_drops_the_resolution(self) -> None:
        self.assertNotIn("576p", clean_caption(WYAY_576))


if __name__ == "__main__":
    unittest.main()
