from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from PIL import Image, ImageChops

from civitas.app.city import CityService
from civitas.app.seasons import Conditions, DEFAULT_HOLIDAYS
from civitas.bot.city import add_city_commands
from civitas.bot.city_art import atlas
from civitas.bot.weather import scenery
from test_interactive_paths import GUILD, button, view
from test_main_menu import bot, interaction

pytestmark = pytest.mark.asyncio


@pytest.fixture
def calendar(bot):
    service = Mock(spec=CityService)
    service.calendar.return_value = DEFAULT_HOLIDAYS
    add_city_commands(bot.tree, guild_scope=GUILD, service=service, treasury=Mock(), symbol="₵")
    return bot.tree.get_command("city", guild=GUILD).get_command("calendar"), service


async def test_calendar_gif_and_private_previews(bot, calendar):
    command, service = calendar
    opening = interaction(bot, administrator=False)
    opening.created_at = datetime(2026, 12, 31, 21, tzinfo=UTC)
    await command.callback(opening)
    text = opening.followup.send.await_args.kwargs["embed"].description
    assert "Новый год" in text and "01.01.2027 · 00:00" in text
    picker = next(c for c in view(opening).children if isinstance(c, discord.ui.Select))
    picker._values = ["0"]
    preview = interaction(bot, administrator=False)
    preview.created_at = opening.created_at
    await picker.callback(preview)
    assert not any(getattr(c, "label", "") == "Назначить дату" for c in view(preview).children)
    assert preview.followup.send.await_args.kwargs["file"].filename.endswith(".png")
    watch = interaction(bot, administrator=False)
    await button(view(preview), "Смотреть салют").callback(watch)
    assert view(watch)
    payload = watch.followup.send.await_args.kwargs
    assert payload["embed"].image.url == "attachment://civitas.gif"
    file = payload["file"]
    assert file.filename == "civitas.gif" and len(file.fp.getvalue()) < 8_000_000
    gif = Image.open(file.fp)
    assert gif.n_frames == 60 and gif.info["loop"] == 0
    sample = gif.convert("RGB")
    gif.seek(23)
    assert ImageChops.difference(sample, gif.convert("RGB")).getbbox()
    service.set_holiday.assert_not_awaited()


async def test_admin_date_uses_current_permission_and_selected_revision(bot, calendar):
    command, service = calendar
    opening = interaction(bot)
    await command.callback(opening)
    picker = next(c for c in view(opening).children if isinstance(c, discord.ui.Select))
    picker._values = [next(o.value for o in picker.options if "основания" in o.label)]
    admin = interaction(bot)
    await picker.callback(admin)
    choice = interaction(bot)
    await button(view(admin), "Назначить дату").callback(choice)
    modal = choice.response.send_modal.await_args.args[0]
    modal.children[0].component._value = "15.09"
    submit = interaction(bot, administrator=False)
    await modal.on_submit(submit)
    service.set_holiday.assert_awaited_once_with(GUILD.id, submit.user.id, administrator=False,
                                                kind="foundation", revision=0, day="15.09")


async def test_calendar_text_mode_and_archive_uses_past_schedule(bot, calendar):
    command, _ = calendar
    click = interaction(bot, administrator=False, locale=discord.Locale.american_english)
    click.app_permissions = discord.Permissions.none()
    await command.callback(click)
    assert "Annual holidays" in click.followup.send.await_args.args[0]
    assert all(getattr(c, "label", "") != "Watch fireworks" for c in view(click).children)
    past = datetime(2026, 1, 1, 12, tzinfo=UTC)
    bot.city_calendar = AsyncMock(return_value=DEFAULT_HOLIDAYS)
    assert (await scenery(click, past)).holidays == ("new_year",)
    bot.city_calendar.assert_awaited_once_with(click.guild_id, past)


async def test_weather_and_festival_cache_do_not_paint_over_shortcut_labels():
    labels = tuple(enumerate(("Profile", "Wallet", "Jobs", "Market", "Elections", "Court")))
    def picture(scene):
        return Image.open(BytesIO(atlas(labels, phase="night", scene=scene)))
    normal = picture(Conditions())
    snowy = picture(Conditions("snow"))
    festival = picture(Conditions("snow", ("new_year",)))
    assert ImageChops.difference(normal, snowy).getbbox()
    assert ImageChops.difference(snowy, festival).getbbox()
    plaque = (48, 189, 345, 235)
    assert not ImageChops.difference(normal.crop(plaque), festival.crop(plaque)).getbbox()
