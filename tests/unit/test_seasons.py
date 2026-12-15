from datetime import UTC, date, datetime, timedelta

from civitas.app.seasons import Holiday, city_time, conditions


def test_holiday_uses_local_midnight_and_is_repeatable():
    tick = datetime(2026, 12, 31, 21, tzinfo=UTC)
    local = city_time(tick, 3)
    assert not conditions(city_time(tick-timedelta(seconds=1), 3)).holidays
    assert conditions(local).holidays == ("new_year",)
    assert conditions(local) == conditions(local+timedelta(hours=5, minutes=59))
    assert not conditions(city_time(tick, -5)).holidays
    assert not conditions(local+timedelta(days=1)).holidays


def test_leap_day_overlapping_and_missing_dates():
    a = Holiday("port", date(2000, 2, 29))
    b = Holiday("foundation", a.day)
    assert a.next_date(date(2096, 3, 1)) == date(2104, 2, 29)
    assert a.next_date(date(2028, 2, 29)) == date(2028, 2, 29)
    assert Holiday("port", None).next_date(date.today()) is None
    assert conditions(datetime(2028, 2, 29), (a, b)).holidays == ("port", "foundation")


def test_winter_precipitation_is_snow_and_summer_rain():
    def weather(month):
        return {conditions(datetime(2027, month, day, hour)).weather
                for day in range(1, 29) for hour in (0, 6, 12, 18)}
    assert weather(1) == {"clear", "clouds", "snow", "mist"}
    assert weather(7) == {"clear", "clouds", "rain", "mist"}
