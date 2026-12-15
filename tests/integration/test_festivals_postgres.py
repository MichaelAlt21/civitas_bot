import asyncio
from datetime import date, timedelta

import pytest

from civitas.app.city import CityError
from test_city_postgres import G, AUTHOR, EDITOR, setup


@pytest.mark.asyncio
async def test_annual_calendar_revisions_permissions_and_historical_dates(pg_engine):
    _, _, clock, _, city = await setup(pg_engine)
    before = clock.now
    settings = dict(kind="foundation", revision=0, day="29.02")
    assert (await city.calendar(G))[-1].day is None
    with pytest.raises(CityError, match="denied"):
        await city.set_holiday(G, EDITOR, administrator=False, **settings)
    with pytest.raises(CityError, match="denied"):
        await city.set_holiday(G+1, AUTHOR, administrator=True, **settings)
    with pytest.raises(CityError, match="denied"):
        await city.calendar(G+1)
    for day in ("31.04", "19.13", "", "01/02"):
        with pytest.raises(CityError, match="holiday_invalid"):
            await city.set_holiday(G, AUTHOR, administrator=True, **{**settings, "day": day})
    clock.now += timedelta(minutes=1)
    first = clock.now
    race = await asyncio.gather(*(city.set_holiday(G, actor, administrator=True, **settings)
                                  for actor in (AUTHOR, EDITOR)), return_exceptions=True)
    assert sorted(map(str, race)) == ["None", "holiday_stale"]
    entry = (await city.calendar(G))[-1]
    assert entry.day == date(2000, 2, 29) and entry.revision > 0
    clock.now += timedelta(minutes=1)
    await city.set_holiday(G, AUTHOR, administrator=True, kind=entry.kind, revision=entry.revision, day=None)
    assert (await city.calendar(G))[-1].day is None
    assert (await city.calendar(G, before))[-1].day is None
    assert (await city.calendar(G, first))[-1] == entry
    with pytest.raises(CityError, match="holiday_stale"):
        await city.set_holiday(G, AUTHOR, administrator=True, **settings)
