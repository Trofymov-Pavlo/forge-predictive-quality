"""Production calendar: working windows in UTC from local shifts and pauses.

Shifts and pauses are local wall-clock times (``calendar.timezone``, default
``Europe/Paris``). Each working day is converted to UTC with ``zoneinfo``, so a
scenario that crosses a daylight-saving change keeps 06:00 local as the shift
start while the UTC instant moves by one hour. Contiguous shifts (06:00-14:00,
14:00-22:00) merge into one window; pauses cut windows.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from forge.config import Calendar


@dataclass(frozen=True)
class Window:
    """A period during which a machine may produce, ``[start, end)`` in UTC."""

    day_index: int  # days since calendar.start_date
    local_date: date
    start: datetime
    end: datetime
    first_of_day: bool  # True: opens with a warm-up; False: restart after a pause


def _utc(day: date, clock, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, clock, tzinfo=zone).astimezone(UTC)


def working_windows(calendar: Calendar) -> list[Window]:
    zone = ZoneInfo(calendar.timezone)
    windows: list[Window] = []
    for index in range(calendar.days):
        day = calendar.start_date + timedelta(days=index)
        if day.weekday() not in calendar.working_weekdays:
            continue
        # Merge contiguous or overlapping shifts, then subtract pauses.
        spans: list[list] = []
        for shift in sorted(calendar.shifts, key=lambda s: s.start):
            if spans and shift.start <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], shift.end)
            else:
                spans.append([shift.start, shift.end])
        pieces: list[tuple] = []
        for start, end in spans:
            cursor = start
            for pause in sorted(calendar.pauses, key=lambda p: p.start):
                if pause.end <= cursor or pause.start >= end:
                    continue
                if pause.start > cursor:
                    pieces.append((cursor, pause.start))
                cursor = max(cursor, pause.end)
            if cursor < end:
                pieces.append((cursor, end))
        for position, (start, end) in enumerate(pieces):
            windows.append(
                Window(
                    day_index=index,
                    local_date=day,
                    start=_utc(day, start, zone),
                    end=_utc(day, end, zone),
                    first_of_day=position == 0,
                )
            )
    return windows
