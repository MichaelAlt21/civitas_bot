from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.assets import AssetService
from civitas.app.residences import Address, Interior, Piece, ResidenceError, ResidenceService
from civitas.bot.assets import add_asset_commands
from civitas.bot.localization import message
from civitas.bot.property_library import PROPERTIES
from test_asset_commands import NOW
from test_interactive_paths import GUILD, USER, button, click, pick, view

pytestmark = pytest.mark.asyncio
HOST = Address(12, PROPERTIES[0].name, USER, True)
GLOBE = PROPERTIES[-1]
ITEM = Piece(35, GLOBE.name, GLOBE.purpose, GLOBE.kind, NOW, 2)
ROOM = Interior(HOST, "amber", 28, (), inventory=(ITEM,))


@pytest.fixture
def commands():
    service = Mock(spec=AssetService)
    service.resale_enabled = True
    service.homes = Mock(spec=ResidenceService)
    service.homes.addresses.return_value = (HOST,)
    service.homes.visit.return_value = ROOM
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    add_asset_commands(tree, guild_scope=GUILD, asset_service=service)
    return service.homes, tree.get_command("assets", guild=GUILD).get_command("homes")


async def press(request, label):
    action = click()
    await button(view(request), label).callback(action)
    return action


async def test_arrange_move_and_clear_with_buttons(commands):
    homes, command = commands
    directory = click()
    await command.callback(directory)
    room = await pick(view(directory), HOST.id)
    choose = await press(room, "Расставить вещи")
    slot = await press(choose, "Витрина")
    homes.visit.assert_awaited_with(GUILD.id, USER, HOST.id, inventory=True, guests=False)
    homes.visit.return_value = replace(ROOM, revision=29, display=(replace(ITEM, slot=2),))
    placed = await pick(view(slot), ITEM.id)
    homes.furnish.assert_awaited_once_with(GUILD.id, USER, HOST.id, 28, 2, ITEM.id)
    assert GLOBE.ru in placed.followup.send.await_args.args[0]
    style = await press(placed, "Интерьер")
    await press(style, "Зелёный салон")
    homes.style.assert_awaited_once_with(GUILD.id, USER, HOST.id, 29, "jade")
    slot = await press(await press(placed, "Расставить вещи"), "Витрина")
    await press(slot, "Убрать в коллекцию")
    homes.furnish.assert_awaited_with(GUILD.id, USER, HOST.id, 29, 2, None)


async def test_invite_and_revoke_need_confirmation(commands):
    homes, command = commands
    room = click()
    await command.callback(room, HOST.id)
    guest_list = await press(room, "Гости")
    invite = next(c for c in view(guest_list).children if isinstance(c, discord.ui.UserSelect))
    invite._values = [SimpleNamespace(id=USER+1)]
    selected = click()
    await invite.callback(selected)
    homes.invite.assert_not_awaited()
    confirm = selected.response.send_message.await_args.kwargs["view"]
    assert not await confirm.interaction_check(click(USER+1))
    homes.visit.return_value = replace(ROOM, revision=29, guests=(USER+1,))
    updated = click()
    await button(confirm, "Подтвердить").callback(updated)
    homes.invite.assert_awaited_once_with(GUILD.id, USER, HOST.id, 28, USER+1)
    revoke = await pick(view(updated), USER+1)
    homes.remove.assert_not_awaited()
    await button(revoke.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(click())
    homes.remove.assert_awaited_once_with(GUILD.id, USER, HOST.id, 29, USER+1)


@pytest.mark.parametrize("locale", [discord.Locale.american_english, discord.Locale.russian])
async def test_guest_art_and_access_rechecked_when_inspecting(commands, locale):
    homes, command = commands
    homes.visit.return_value = replace(ROOM, address=replace(HOST, mine=False, owner=USER+1),
                                       display=(replace(ITEM, slot=1),), inventory=())
    guest = click(locale=locale)
    guest.app_permissions = discord.Permissions(embed_links=True, attach_files=True)
    await command.callback(guest, HOST.id)
    payload = guest.followup.send.await_args.kwargs
    assert Image.open(payload["file"].fp).size == (1080, 620)
    assert GLOBE.copy(locale)[0] in payload["embed"].description
    panel = view(guest)
    assert {c.label for c in panel.children if isinstance(c, discord.ui.Button)} == {
        message(locale, "home.leave"), message(locale, "home.title"),
    }
    picker = next(c for c in panel.children if isinstance(c, discord.ui.Select))
    picker._values = [str(ITEM.id)]
    inspect = click(locale=locale)
    inspect.app_permissions = guest.app_permissions
    await picker.callback(inspect)
    data = inspect.followup.send.await_args.kwargs
    assert Image.open(BytesIO(data["file"].fp.read())).size == (1080, 306)
    assert GLOBE.copy(locale)[1] in data["embed"].description
    homes.visit.side_effect = ResidenceError("denied")
    stale = click(locale=locale)
    await picker.callback(stale)
    assert stale.followup.send.await_args.args[0] == message(locale, "home.denied")
    homes.collection.assert_not_awaited()


async def test_collection_available_without_housing(commands):
    homes, command = commands
    homes.addresses.return_value = ()
    homes.collection.return_value = tuple(replace(ITEM, id=i) for i in range(1, 12))
    start = click()
    await command.callback(start)
    collection = await press(start, "Коллекция")
    second = await press(collection, message(start.locale, "guide.next"))
    piece = await pick(view(second), 11)
    assert "Экземпляр № 11" in piece.followup.send.await_args.args[0]
    assert "Перепродаж — 2" in piece.followup.send.await_args.args[0]
    homes.visit.assert_not_awaited()
