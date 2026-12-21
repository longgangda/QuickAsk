import unittest
from codex_session import quota_windows


class TestQuota(unittest.TestCase):
    def test_remaining_by_window_length(self):
        week = dict(windowDurationMins=10080, usedPercent=21, resetsAt=1800000000)
        short = dict(windowDurationMins=300, usedPercent=100)
        data = {"rateLimitsByLimitId": {"codex": {"primary": week, "secondary": short}}}
        self.assertEqual(quota_windows(data), {
            "five": {"left": 0, "reset": None},
            "week": {"left": 79, "reset": 1800000000},
        })

    def test_missing_invalid_and_other_limits(self):
        self.assertEqual(quota_windows({}), {})
        for minutes, used in [(60, 25), (300, -1), (300, 105), (300, None), (300, False)]:
            self.assertEqual(quota_windows({"rateLimits": {"primary": {
                "windowDurationMins": minutes, "usedPercent": used}}}), {})
        self.assertEqual(quota_windows({"rateLimits": {"limitId": "other", "primary": {
            "windowDurationMins": 300, "usedPercent": 15}}}), {})
