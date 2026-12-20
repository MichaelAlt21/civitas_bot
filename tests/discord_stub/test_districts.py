from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.agenda import Agenda, Notice
from civitas.app.districts import DistrictView, Facade, Monument, Tower
from civitas.bot.city import add_city_commands
from civitas.bot.district_art import gallery
from civitas.bot.localization import message
from civitas.bot.menu import MainMenu
from civitas.bot.portraits import Portrait
from test_interactive_paths import GUILD, USER, button, click, pick, submit, view
from test_main_menu import bot, interaction
from test_job_commands import NOW

pytestmark = pytest.mark.asyncio
TOWER = Tower(11, "Maya", "News", Facade.JADE, 2, 3, 1)
HONOUR = Monument(42, USER+1, USER, "Festival", "For the music", None, None)


@pytest.fixture
def districts():
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    service = Mock(districts=AsyncMock())
    add_city_commands(tree, guild_scope=GUILD, service=service, treasury=None, symbol="₵")
    return tree.get_command("city", guild=GUILD), service.districts


async def test_facade_picker_owner_and_fallback(districts):
    group, service = districts
    service.towers.return_value = (TOWER,)
    start = click()
    await group.get_command("towers").callback(start)
    assert "Maya" in start.followup.send.await_args.args[0]
    detail = await pick(view(start), TOWER.id)
    preview = click()
    await button(view(detail), "Сменить фасад").callback(preview)
    service.design.assert_not_awaited()
    chosen = await pick(view(preview), 2)
    service.design.assert_awaited_once_with(GUILD.id, USER, TOWER, Facade.SAPPHIRE, str(chosen.id))
    service.towers.return_value = (replace(TOWER, remaining=None),)
    outsider = await pick(view(start), TOWER.id)
    assert not any(item.label == "Сменить фасад" for item in view(outsider).children)


async def test_nomination_form_and_private_consent(districts):
    group, service = districts
    service.gallery.return_value = ()
    start = click(USER+1)
    await group.get_command("history").callback(start)
    choose = click(USER+1)
    await button(view(start), "Предложить памятник").callback(choose)
    picker = next(item for item in view(choose).children if isinstance(item, discord.ui.UserSelect))
    picker._values = [SimpleNamespace(id=USER)]
    selection = click(USER+1)
    await picker.callback(selection)
    modal = selection.response.send_modal.await_args.args[0]
    service.nominate.return_value = 42
    service.plaque.return_value = HONOUR, ("cancel",)
    nomination = await submit(modal, HONOUR.title, HONOUR.inscription, user=USER+1)
    service.nominate.assert_awaited_once_with(GUILD.id, USER+1, USER, HONOUR.title, HONOUR.inscription, str(nomination.id))
    service.plaque.return_value = HONOUR, ("consent", "decline")
    entry = click()
    await group.get_command("history").callback(entry, monument_id=42)
    consent = click()
    await button(view(entry), "Согласиться").callback(consent)
    request = consent.response.send_message.await_args
    assert request.kwargs["ephemeral"] and HONOUR.inscription in request.args[0]
    assert not await request.kwargs["view"].interaction_check(click(USER+1))
    service.decide.assert_not_awaited()
    service.plaque.return_value = replace(HONOUR, consent=NOW), ("decline",)
    await button(request.kwargs["view"], "Подтвердить").callback(click())
    service.decide.assert_awaited_once_with(GUILD.id, USER, 42, "consent", "proposed")


@pytest.mark.parametrize("loc", [discord.Locale.russian, discord.Locale.american_english])
async def test_menu_panorama_and_public_gallery(bot, loc):
    city = Mock(districts=AsyncMock())
    add_city_commands(bot.tree, guild_scope=GUILD, service=city, treasury=Mock(), symbol="₵")
    request = interaction(bot, locale=loc)
    panel = MainMenu(request, bot.tree, GUILD, bot.guide_staff, AsyncMock())
    overview = DistrictView(((Facade.AMBER, 4),), 1)
    panel._populate(request, Agenda(registered=True, items=(Notice("monument_consent", 42),), districts=overview))
    payload = await panel.presentation(request, panel.render())
    assert panel.to_components() and Image.open(payload["file"].fp).height > 546
    assert message(loc, "ui.history_lane") in payload["file"].description
    assert HONOUR.inscription not in payload["file"].description
    items = (replace(HONOUR, opened=NOW, consent=NOW),)
    image = gallery(loc, items, 1, {USER: Portrait("Alex", b"bad data")})
    assert Image.open(BytesIO(image)).width == 1080
    assert gallery(loc, (TOWER,), 1) != gallery(loc, (replace(TOWER, level=4),), 1)


async def test_market_decor_and_display_art():
    from civitas.app.districts import DistrictView, Facade
    from civitas.bot.district_art import skyline
    from civitas.bot.property_library import _DISPLAY, PROPERTIES
    from civitas.bot.residence_art import exhibit_card

    base = ((Facade.JADE, 2),)
    fancy = DistrictView(base, 0, (("badge", "neon", "crown", "ad"),))
    assert skyline("ru", fancy).tobytes() != skyline("ru", DistrictView(base)).tobytes()
    for item in _DISPLAY[len(PROPERTIES):]:
        if item.kind.value == "equipment":
            assert exhibit_card("en", item.art, item.en, 1, "2026", 0).startswith(b"\x89PNG")
