import unittest

from app.utils import clean_caption, extract_media, parse_series_marker, truncate


class FakeMessage:
    def __init__(self, **kwargs):
        self.video = kwargs.get("video")
        self.animation = kwargs.get("animation")
        self.document = kwargs.get("document")


class FakeMedia:
    def __init__(self, file_id):
        self.file_id = file_id


class UtilsTest(unittest.TestCase):
    def test_parse_marker_full(self):
        self.assertEqual(parse_series_marker("#s1e5"), (1, 5))
        self.assertEqual(parse_series_marker("الحلقة الخامسة #S12E34"), (12, 34))

    def test_parse_marker_series_only(self):
        self.assertEqual(parse_series_marker("جديد #s2"), (2, None))

    def test_no_marker(self):
        self.assertEqual(parse_series_marker("بدون رمز"), (None, None))
        self.assertEqual(parse_series_marker(None), (None, None))

    def test_clean_caption(self):
        self.assertEqual(clean_caption("#s1e5 الحلقة الخامسة"), "الحلقة الخامسة")
        self.assertEqual(clean_caption("نص عادي"), "نص عادي")

    def test_truncate(self):
        self.assertEqual(truncate("abc", 10), "abc")
        self.assertEqual(len(truncate("a" * 50, 10)), 10)

    def test_extract_media(self):
        self.assertEqual(
            extract_media(FakeMessage(video=FakeMedia("vid"))), ("video", "vid")
        )
        self.assertEqual(
            extract_media(FakeMessage(document=FakeMedia("doc"))), ("document", "doc")
        )
        self.assertIsNone(extract_media(FakeMessage()))


if __name__ == "__main__":
    unittest.main()
