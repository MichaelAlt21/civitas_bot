"""Shared, reproducible game weather and recurring civic holidays."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import blake2s


@dataclass(frozen=True, slots=True)
class Holiday:
    kind: str
    # The leap year 2000 is only a month/day carrier.
    day: date | None
    revision: int = 0

    def next_date(self, today: date):
        if self.day:
            for year in range(today.year, today.year + 9):
                try:
                    candidate = self.day.replace(year=year)
                except ValueError:  # February 29
                    continue
                if candidate >= today:
                    return candidate
        return None


DEFAULT_HOLIDAYS = (
    Holiday("new_year", date(2000, 1, 1)),
    Holiday("museum", date(2000, 5, 18)),
    Holiday("port", date(2000, 7, 1)),
    Holiday("lights", date(2000, 10, 1)),
    Holiday("foundation", None),
)


@dataclass(frozen=True, slots=True)
class Conditions:
    weather: str = "clear"
    holidays: tuple[str, ...] = ()


def city_time(at: datetime, offset: int):
    return at.astimezone(UTC).replace(tzinfo=None) + timedelta(hours=offset)


def conditions(local: datetime, holidays=DEFAULT_HOLIDAYS) -> Conditions:
    """Four local six-hour blocks. The same game date always gives the same forecast."""
    day = local.date()
    events = tuple(h.kind for h in holidays if h.day == day.replace(year=2000))
    slot = f"civitas-v1/{day.isoformat()}/{local.hour//6}"
    roll = blake2s(slot.encode(), digest_size=2).digest()[0]
    winter = day.month in (12, 1, 2)
    if roll < (86 if winter else 125):
        weather = "clear"
    elif roll < 170:
        weather = "clouds"
    elif roll < 190:
        weather = "mist"
    else:
        weather = "snow" if winter else "rain"
    return Conditions(weather, events)
