from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.agenda import Agenda
from civitas.app.city import Article, City, CityService, Draft, Section, Site
from civitas.bot.city import add_city_commands
from civitas.bot.localization import message
from civitas.bot.menu import MainMenu
from civitas.bot.press_art import front_page
from civitas.bot.treasury import add_treasury_commands
from civitas.bot.waterfront import waterfront
from civitas.domain.treasury import ContractStatus, Project
from test_interactive_paths import GUILD, USER, button, click, form, pick, submit, view
from test_main_menu import bot, interaction
from test_job_commands import NOW

pytestmark = pytest.mark.asyncio


@pytest.fixture
def setup():
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    service, treasury = Mock(spec=CityService), AsyncMock()
    add_treasury_commands(tree, guild_scope=GUILD, treasury_service=treasury)
    add_city_commands(tree, guild_scope=GUILD, service=service, treasury=treasury, symbol="₵")
    return tree.get_command("city", guild=GUILD), service, treasury


async def test_president_can_create_from_theatre_and_other_citizens_see_only_summary(setup):
    group, service, treasury = setup
    service.city.return_value = City((), True, False, frozenset())
    treasury.propose_contract.return_value = SimpleNamespace(id=123)
    opening = click()
    await group.get_command("projects").callback(opening)
    detail = await pick(view(opening), 1)
    selection = click()
    await button(view(detail), "Предложить стройку").callback(selection)
    modal = await form(view(selection), "Заказать компании")
    done = await submit(modal, "42", "Афиша", "75", "72", "Премьера")
    assert "123" in done.followup.send.await_args.args[0]
    data = treasury.propose_contract.await_args.kwargs
    assert data["project"] == Project.THEATRE and data["recipient_company_id"] == 42 and data["amount"] == 75
    service.city.return_value = City((Site(Project.THEATRE, ContractStatus.RESERVED, 123, 75, None),),
                                     False, False, frozenset())
    spectator = await pick(view(opening), 1)
    assert "Строительство" in spectator.followup.send.await_args.args[0]
    assert {item.label for item in view(spectator).children} == {"Написать об объекте", "Проекты города", "Газета"}


async def test_article_from_site_preview_edit_publish_and_return(setup):
    group, service, _ = setup
    service.city.return_value = City((), False, False, frozenset())
    start = click()
    await group.get_command("projects").callback(start)
    project = await pick(view(start), 0)
    options = click()
    await button(view(project), "Написать об объекте").callback(options)
    category = await pick(view(options), 2)
    draft = category.response.send_modal.await_args.args[0]
    preview = await submit(draft, "Парк", "Текст @everyone")
    service.publish.assert_not_awaited()
    assert not await view(preview).interaction_check(click(USER+1))
    edit = await form(view(preview), "Исправить")
    assert edit.inputs[0][1].default == "Парк"
    revised = await submit(edit, "Новый парк", "Слово @everyone")
    expected = Draft(Section.SATIRE, "Новый парк", "Слово @everyone", Project.PARK)
    service.publish.return_value = Article(3, USER, NOW, expected)
    result = click()
    await button(view(revised), "Опубликовать").callback(result)
    service.publish.assert_awaited_once_with(GUILD.id, USER, expected, str(revised.id))
    assert button(view(result), "К проекту")
    assert "@everyone" not in result.followup.send.await_args.args[0]
    assert button(view(result), "Снять с публикации")


@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_city_is_in_main_menu_and_newspaper_fallback(bot, locale):
    city = Mock(spec=CityService)
    add_city_commands(bot.tree, guild_scope=GUILD, service=city, treasury=Mock(), symbol="₵")
    request = interaction(bot, locale=locale)
    menu = MainMenu(request, bot.tree, GUILD, bot.guide_staff, AsyncMock())
    site = Site(Project.PARK, ContractStatus.PAID, 5, 60, NOW)
    menu._populate(request, Agenda(registered=True, sites=(site,)))
    embed = menu.render()
    assert menu.to_components() and button(menu, message(locale, "ui.projects"))
    card = await menu.presentation(request, embed)
    assert Image.open(card["file"].fp).height > 546
    items = (Article(13, USER, NOW, Draft(Section.NEWS, "Новости", "Some news", Project.PARK)),)
    city.page.return_value = items, False
    assert Image.open(BytesIO(front_page(locale, items))).width == 1080
    reader = interaction(bot, locale=locale)
    reader.app_permissions = discord.Permissions.none()
    await button(menu, message(locale, "ui.paper")).callback(reader)
    assert "Новости" in reader.followup.send.await_args.args[0]
    assert button(view(reader), message(locale, "paper.write"))
    assert len({waterfront(locale, (s, "empty", "empty")) for s in
                ("empty", "proposed", "reserved", "submitted", "paid")}) == 5
