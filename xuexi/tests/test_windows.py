from __future__ import annotations

import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from pubmed_digest.windows import build_window_plan


class WindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tz = ZoneInfo("Asia/Shanghai")

    def test_normal_run_starts_with_48h_and_can_widen_to_7d(self) -> None:
        # 08:07 Beijing = 00:07 UTC
        now = datetime(2026, 12, 7, 0, 7, tzinfo=timezone.utc)
        plan = build_window_plan(
            now=now,
            tz=self.tz,
            initial_window_hours=48,
            max_window_days=7,
            last_was_enabled=True,
        )
        self.assertFalse(plan.resumed)
        self.assertEqual(plan.initial_start_day.isoformat(), "2026-12-05")
        self.assertEqual(plan.widened_start_day.isoformat(), "2026-11-30")
        self.assertEqual(plan.end_day.isoformat(), "2026-12-07")

    def test_reenable_starts_at_local_midnight_and_does_not_widen_earlier(self) -> None:
        # 20:00 Beijing = 12:00 UTC
        now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        plan = build_window_plan(
            now=now,
            tz=self.tz,
            initial_window_hours=48,
            max_window_days=7,
            last_was_enabled=False,
        )
        self.assertTrue(plan.resumed)
        self.assertEqual(plan.initial_start_day.isoformat(), "2026-12-06")
        self.assertEqual(plan.widened_start_day.isoformat(), "2026-12-06")
        self.assertEqual(plan.initial_start, plan.window_start)
        self.assertEqual(plan.widened_start, plan.window_start)
        self.assertEqual(
            plan.window_start.astimezone(timezone.utc).isoformat(),
            "2026-12-05T16:00:00+00:00",
        )

    def test_missing_state_is_not_treated_as_reenable(self) -> None:
        now = datetime(2026, 12, 7, 0, 7, tzinfo=timezone.utc)
        plan = build_window_plan(
            now=now,
            tz=self.tz,
            initial_window_hours=48,
            max_window_days=7,
            last_was_enabled=None,
        )
        self.assertFalse(plan.resumed)


if __name__ == "__main__":
    unittest.main()
