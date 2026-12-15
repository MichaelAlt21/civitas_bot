from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.agenda import Agenda
from civitas.app.chronicle import Capsule, Chronicle, Milestone, Panorama, Presidency
from civitas.app.districts import DistrictView
from civitas.app.city import Article, City, CityService, Draft, Section, Site
from civitas.bot.city import add_city_commands
from civitas.bot.chronicle import album
from civitas.bot.localization import message
from civitas.bot.menu import MainMenu
from civitas.bot.press_art import front_page
from civitas.bot.treasury import add_treasury_commands
from civitas.bot.waterfront import DISTRICTS, overview, waterfront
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


@pytest.mark.parametrize("district,index,project", [("port", 1, Project.MARINA), ("culture", 2, Project.GALLERY)])
async def test_new_district_picker_and_return_preserve_project(setup, district, index, project):
    group, service, _ = setup
    service.city.return_value = City((), True, True, frozenset())
    opening, panel, back = click(), click(), click()
    await group.get_command("projects").callback(opening)
    label = message(panel.locale, "city."+district)
    await button(view(opening), label).callback(panel)
    detail = await pick(view(panel), index)
    assert message(panel.locale, "city."+project.value+".brief") in detail.followup.send.await_args.args[0]
    assert button(view(detail), "Предложить стройку")
    await button(view(detail), "Проекты города").callback(back)
    assert label in back.followup.send.await_args.args[0]
    assert button(view(back), "Летопись города")


async def test_chronicle_picker_toggle_timeline_and_return_without_images(setup):
    group, service, _ = setup
    term = Presidency(42, USER+1, NOW, NOW+timedelta(days=28), False)
    service.presidencies.return_value = ((term,), False)
    before = Panorama((), DistrictView())
    after = Panorama(((Project.LIGHTHOUSE, ContractStatus.PAID),), DistrictView())
    events = (Milestone(NOW, "tower"),)*8 + (Milestone(NOW, "paid", Project.LIGHTHOUSE),)
    record = Chronicle(term, term.end, before, after, events)
    service.chronicle.return_value = record
    opening, start, timeline, second, back = (click() for _ in range(5))
    await group.get_command("chronicle").callback(opening)
    assert not await view(opening).interaction_check(click(USER+1))
    selected = await pick(view(opening), 42)
    service.chronicle.assert_awaited_with(GUILD.id, USER, 42)
    assert "Маяк — Открыто" in selected.followup.send.await_args.args[0]
    await button(view(selected), "В начале срока").callback(start)
    assert "Маяк — Свободный участок" in start.followup.send.await_args.args[0]
    await button(view(start), "События").callback(timeline)
    await button(view(timeline), message(start.locale, "guide.next")).callback(second)
    assert "Маяк · Открыто" in second.followup.send.await_args.args[0]
    await button(view(second), "Панорама").callback(back)
    assert button(view(back), "В конце срока")
    assert album("ru", record, False, "Имя") != album("ru", record, True, "Имя")


async def test_chronicle_before_elections_and_all_project_illustrations(setup):
    group, service, _ = setup
    service.presidencies.return_value = ((), False)
    service.chronicle.return_value = Chronicle(None, NOW, None, Panorama((), DistrictView()), ())
    opening, events = click(), click()
    await group.get_command("chronicle").callback(opening)
    assert "До первого президента" in opening.followup.send.await_args.args[0]
    await button(view(opening), "События").callback(events)
    assert "событий пока нет" in events.followup.send.await_args.args[0]
    assert tuple(p for row in DISTRICTS.values() for p in row) == tuple(Project)
    assert overview("en", ("paid",)*9).width == 1080
    for project in Project:
        article = Article(1, USER, NOW, Draft(Section.NEWS, "News", "Report", project))
        assert Image.open(BytesIO(front_page("en", (article,)))).width == 1080


async def test_city_menu_opens_illustrated_english_archive_and_separates_reelection(bot):
    service = Mock(spec=CityService)
    add_city_commands(bot.tree, guild_scope=GUILD, service=service, treasury=Mock(), symbol="₵")
    request = interaction(bot, locale=discord.Locale.american_english)
    menu = MainMenu(request, bot.tree, GUILD, bot.guide_staff, AsyncMock())
    menu._populate(request, Agenda(registered=True))
    menu.section = "city"
    menu.render()
    assert menu.to_components()
    duration = timedelta(days=28)
    previous = Presidency(4, request.user.id, NOW-duration, NOW, False)
    current = Presidency(9, request.user.id, NOW, NOW+duration, False)
    service.presidencies.return_value = ((current, previous), False)
    frame = Panorama((), DistrictView())
    service.chronicle.return_value = Chronicle(current, NOW, frame, frame, ())
    await button(menu, "City chronicle").callback(request)
    service.chronicle.assert_awaited_with(GUILD.id, request.user.id, 9)
    panel = view(request)
    picker = next(item for item in panel.children if isinstance(item, discord.ui.Select))
    assert [option.value for option in picker.options] == ["9", "4"]
    assert picker.options[0].label != picker.options[1].label
    assert button(panel, "At inauguration")
    reply = request.followup.send.await_args.kwargs
    assert reply["embed"].title == "City chronicle" and Image.open(reply["file"].fp).width == 1080


async def test_capsule_preview_edit_seal_and_read_after_inauguration(setup):
    group, service, _ = setup
    service.capsule_terms = (1, 2, 3)
    service.capsules.return_value = ((), False)
    service.can_withdraw.return_value = True
    service.seal.return_value = 19
    service.capsule.return_value = Capsule(19, USER, NOW, 2, 0, None)
    opening, choose, done = click(), click(), click()
    await group.get_command("capsules").callback(opening)
    await button(view(opening), "Написать письмо").callback(choose)
    modal = (await pick(view(choose), 2)).response.send_modal.await_args.args[0]
    preview = await submit(modal, "Секрет")
    assert not await view(preview).interaction_check(click(USER+1))
    edited = await form(view(preview), "Исправить")
    assert edited.inputs[0][1].default == "Секрет"
    final = await submit(edited, "Секрет @everyone")
    service.seal.assert_not_awaited()
    await button(view(final), "Запечатать").callback(done)
    service.seal.assert_awaited_once_with(GUILD.id, USER, 2, "Секрет @everyone", str(final.id))
    text = done.followup.send.await_args.args[0]
    assert "Секрет" not in text and "0/2" in text
    assert button(view(done), "Отозвать письмо")
    service.capsule.return_value = Capsule(19, USER, NOW, 2, 2, NOW+timedelta(days=32), "Секрет @everyone")
    refreshed = click()
    await button(view(done), "Обновить").callback(refreshed)
    text = refreshed.followup.send.await_args.args[0]
    assert "Секрет" in text and "@everyone" not in text
    assert view(refreshed)


async def test_gallery_links_to_historic_view_and_toggles_lighting(bot):
    service = Mock(spec=CityService)
    add_city_commands(bot.tree, guild_scope=GUILD, service=service, treasury=Mock(), symbol="₵")
    request = interaction(bot)
    start = request.created_at-timedelta(days=29)
    term = Presidency(24, request.user.id, start, start+timedelta(days=28), False, (Project.MARINA,))
    avatar = BytesIO()
    Image.new("RGB", (128, 128), "#90CD61").save(avatar, format="PNG")
    request.user.display_avatar.replace.return_value.read = AsyncMock(return_value=avatar.getvalue())
    service.presidencies.return_value = ((term,), False)
    command = bot.tree.get_command("city", guild=GUILD).get_command("gallery")
    await command.callback(request)
    assert request.followup.send.await_args.kwargs["embed"].title == "Галерея президентов"
    portrait_sheet = Image.open(request.followup.send.await_args.kwargs["file"].fp)
    assert portrait_sheet.getpixel((122, 198)) == (144, 205, 97)
    picker = next(item for item in view(request).children if isinstance(item, discord.ui.Select))
    assert "Алиса" in picker.options[0].label
    frame = Panorama(((Project.MARINA, ContractStatus.PAID),), DistrictView())
    service.chronicle.return_value = Chronicle(term, term.end, frame, frame, ())
    picker._values = ["24"]
    selected = interaction(bot)
    await picker.callback(selected)
    service.chronicle.assert_awaited_with(GUILD.id, request.user.id, 24)
    images = []
    for label in ("День", "Ночь", "Утро", "Вечер", "Авто"):
        changed = interaction(bot)
        await button(view(selected), label).callback(changed)
        result = changed.followup.send.await_args.kwargs
        images.append(result["file"].fp.read())
        assert view(changed)
    assert len(set(images)) == 4 and images[-1] == images[1]


async def test_gallery_empty_and_impeachment_without_embeds(setup):
    group, service, _ = setup
    service.presidencies.return_value = ((), False)
    empty = click()
    await group.get_command("gallery").callback(empty)
    assert "Первый портрет" in empty.followup.send.await_args.args[0]
    term = Presidency(8, USER, NOW-timedelta(days=5), NOW, True, (Project.PARK,))
    service.presidencies.return_value = ((term,), False)
    request = click(locale=discord.Locale.american_english)
    await group.get_command("gallery").callback(request)
    text = request.followup.send.await_args.args[0]
    assert "Impeached" in text and "City park" in text and button(view(request), "Time capsules")
