"""Window calculation, including the re-enable no-backfill rule."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .utils import ensure_aware


@dataclass(frozen=True)
class WindowPlan:
    resumed: bool
    window_start: datetime
    initial_start: datetime
    widened_start: datetime
    end: datetime
    initial_start_day: date
    widened_start_day: date
    end_day: date


def local_midnight(now: datetime, tz) -> datetime:
    local = now.astimezone(tz)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def build_window_plan(
    *,
    now: datetime,
    tz,
    initial_window_hours: int,
    max_window_days: int,
    last_was_enabled: bool | None,
) -> WindowPlan:
    """Build the initial and widened search windows.

    Normal runs use a lower guardrail of ``now - max_window_days`` so that the
    first 48-hour window can be widened to seven days.  A run immediately after
    ``PUSH_ENABLED`` was false uses today's local midnight as the absolute lower
    bound, which is what prevents backfilling while push was disabled.
    """

    now = ensure_aware(now)
    resumed = last_was_enabled is False
    end = now

    if resumed:
        window_start = local_midnight(now, tz)
    else:
        window_start = now - timedelta(days=max_window_days)

    initial_start = max(now - timedelta(hours=initial_window_hours), window_start)
    widened_start = max(now - timedelta(days=max_window_days), window_start)

    # Defensive clamps: never search after "now", never let widening be later
    # than the initial window.
    initial_start = min(initial_start, end)
    widened_start = min(widened_start, initial_start)

    return WindowPlan(
        resumed=resumed,
        window_start=window_start,
        initial_start=initial_start,
        widened_start=widened_start,
        end=end,
        initial_start_day=initial_start.astimezone(tz).date(),
        widened_start_day=widened_start.astimezone(tz).date(),
        end_day=end.astimezone(tz).date(),
    )
