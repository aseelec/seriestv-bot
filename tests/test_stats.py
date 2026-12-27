import unittest

from app.handlers.admin import format_stats_message


STATS = {
    "users_total": 100,
    "users_today": 5,
    "series_total": 3,
    "series_active": 3,
    "episodes_active": 18,
    "episodes_deleted": 0,
    "deliveries_total": 500,
    "deliveries_today": 40,
}


class StatsMessageTest(unittest.TestCase):
    def test_shows_adexium_requests_with_and_without_ad(self) -> None:
        text = format_stats_message(
            STATS,
            [],
            [],
            {"adex_shown": 12, "adsun_shown": 3, "adex_noad": 495, "adex_fail": 4},
        )
        self.assertIn("إعلانات Adexium", text)
        self.assertIn("الطلبات: 514", text)
        self.assertIn("ردّ بإعلان: 12", text)
        self.assertIn("ردّ بدون إعلان: 498", text)
        self.assertIn("أخطاء: 4", text)
        self.assertIn("AdsUn (بديل) بإعلان: 3", text)

    def test_without_ad_counts_defaults_to_zero(self) -> None:
        text = format_stats_message(STATS, [], [])
        self.assertIn("الطلبات: 0", text)
        self.assertIn("ردّ بإعلان: 0", text)
        self.assertIn("ردّ بدون إعلان: 0", text)
        self.assertNotIn("أخطاء", text)


if __name__ == "__main__":
    unittest.main()
