"""Map local game time to weather shared by all the city's views."""

from datetime import UTC, datetime

from civitas.app.seasons import DEFAULT_HOLIDAYS, city_time, conditions

from .localization import message


def local_time(click, at=None):
    offset = getattr(getattr(click, "client", None), "city_utc_offset", 3)
    return city_time(at or getattr(click, "created_at", None) or datetime.now(UTC), offset)


async def scenery(click, at=None):
    loader = getattr(getattr(click, "client", None), "city_calendar", None)
    holidays = await loader(click.guild_id, at) if loader else DEFAULT_HOLIDAYS
    return conditions(local_time(click, at), holidays)


def forecast(loc, scene):
    icons = {"clear": "✨", "clouds": "☁️", "mist": "🌫️", "rain": "🌧️", "snow": "❄️"}
    label = icons[scene.weather] + " " + message(loc, "weather."+scene.weather)
    return "  ·  ".join([label, *("🎉 "+message(loc, "holiday."+key) for key in scene.holidays)])
