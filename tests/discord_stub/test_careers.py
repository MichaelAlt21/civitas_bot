from dataclasses import replace
from io import BytesIO
from unittest.mock import Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.careers import DEFAULT_ROSTER, CareerService, Catalog, Employment, Position, Terms
from civitas.app.career_library import PROFESSIONS
from civitas.app.government import Ballot, GovernmentService
from civitas.app.jobs import JobService
from civitas.bot.careers import add_careers
from civitas.bot.government import add_government_commands
from civitas.bot.job_art import vacancies
from civitas.bot.jobs import add_job_commands
from civitas.bot.localization import message
from civitas.domain.government import OfficeKind
from test_interactive_paths import USER, GUILD, button, click, form, pick, submit, view
from test_job_commands import NOW

POSITIONS = tuple(Position(i, t, 0, 0, False) for i, t in enumerate(DEFAULT_ROSTER, 1))
CATALOG = Catalog(1, POSITIONS, None, 250)


@pytest.fixture
def commands():
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    tasks = Mock(spec=JobService)
    tasks.list_tasks.return_value = ()
    service = Mock(spec=CareerService)
    service.manager.return_value = False
    service.catalog.return_value = CATALOG
    add_job_commands(tree, guild_scope=GUILD, job_service=tasks)
    jobs = tree.get_command("jobs", guild=GUILD)
    add_careers(jobs, service, "₵")
    return service, jobs


@pytest.mark.asyncio
async def test_from_empty_tasks_to_paid_hire_with_explicit_confirmation(commands):
    service, jobs = commands
    first = click()
    await jobs.get_command("list").callback(first)
    board = click()
    await button(view(first), "Вакансии").callback(board)
    assert not any(getattr(c, "label", None) == "Управление вакансиями" for c in view(board).children)
    detail = await pick(view(board), 6)
    details = detail.followup.send.await_args.args[0]
    assert "50 ₵" in details and "60 ₵" in details
    apply = click()
    await button(view(detail), "Устроиться").callback(apply)
    prompt = apply.response.send_message.await_args
    assert prompt.kwargs["ephemeral"] and "110 ₵" in prompt.args[0]
    confirmation = prompt.kwargs["view"]
    assert not await confirmation.interaction_check(click(USER+1))
    service.hire.assert_not_awaited()
    service.catalog.return_value = replace(CATALOG, current=Employment(44, 6, 9, NOW, 0))
    hired = click()
    await button(confirmation, "Подтвердить").callback(hired)
    service.hire.assert_awaited_once_with(GUILD.id, USER, POSITIONS[-1], 1, str(hired.id))
    assert button(view(hired), "Уволиться")
    assert "ИТ-специалист" in hired.followup.send.await_args.args[0]


@pytest.mark.asyncio
async def test_filters_use_personal_price_and_skip_filled_positions(commands):
    service, jobs = commands
    first, filtered = click(), click()
    service.catalog.return_value = replace(CATALOG, positions=(
        replace(POSITIONS[0], occupied=2), POSITIONS[1], replace(POSITIONS[2], qualified=True), *POSITIONS[3:],
    ))
    await jobs.get_command("careers").callback(first)
    await button(view(first), "Без вложений").callback(filtered)
    picker = next(c for c in view(filtered).children if isinstance(c, discord.ui.Select))
    assert [o.value for o in picker.options] == ["2", "3"]
    detail = await pick(view(first), 6)
    text = detail.followup.send.await_args.args[0]
    assert "окупаемости подготовки · 13" in text and PROFESSIONS[5].idea_ru in text


@pytest.mark.asyncio
async def test_template_preview_transfers_only_affordable_vacancies(commands):
    service, jobs = commands
    service.manager.return_value = True
    board, admin, library = click(), click(), click()
    await jobs.get_command("careers").callback(board)
    await button(view(board), "Управление вакансиями").callback(admin)
    await button(view(admin), "Библиотека профессий").callback(library)
    preview = await pick(view(library), len(PROFESSIONS)-1)
    options = next(c.options for c in view(preview).children if isinstance(c, discord.ui.Select))
    assert [o.value for o in options] == ["5", "6"]
    selected = await pick(view(preview), 6)
    apply = click()
    await button(view(selected), "Открыть одно место").callback(apply)
    prompt = apply.response.send_message.await_args
    assert "Астроном" in prompt.args[0] and "ИТ-специалист" in prompt.args[0]
    service.allocate.assert_not_awaited()
    await button(prompt.kwargs["view"], "Подтвердить").callback(click())
    service.allocate.assert_awaited_once_with(GUILD.id, USER, 1, PROFESSIONS[-1].terms, 6)


@pytest.mark.asyncio
async def test_current_job_shows_actual_rate_and_keeps_resignation_off_other_offers(commands):
    service, jobs = commands
    service.catalog.return_value = replace(CATALOG, current=Employment(44, 6, 8, NOW, 0))
    board = click()
    await jobs.get_command("careers").callback(board)
    other = await pick(view(board), 1)
    assert not any(getattr(c, "label", "") == "Уволиться" for c in view(other).children)
    current = click()
    await button(view(other), "Моя работа").callback(current)
    text = current.followup.send.await_args.args[0]
    assert "8 ₵" in text and "9 ₵" not in text
    assert button(view(current), "Уволиться")


@pytest.mark.asyncio
async def test_operator_modal_and_cost_validation(commands):
    service, jobs = commands
    service.manager.return_value = True
    start = click()
    await jobs.get_command("careers").callback(start)
    admin = click()
    await button(view(start), "Управление вакансиями").callback(admin)
    assert "238" in admin.followup.send.await_args.args[0]
    modal = await form(view(admin), "Добавить должность")
    await submit(modal, "Курьер", "Courier", "1", "1", "1.5 / 0")
    service.edit.assert_not_awaited()
    modal = await form(view(admin), "Добавить должность")
    await submit(modal, "Курьер", "Courier", "1", "1", "10 / 0")
    service.edit.assert_awaited_once_with(GUILD.id, USER, 1, None, Terms("Курьер", "Courier", 1, 1, 10, 0))
    detail = await pick(view(admin), 1)
    assert button(view(detail), "Закрыть набор")
    edit = await form(view(detail), "Изменить условия")
    assert edit.inputs[0][1].default == "Грузчик"


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_png_and_empty_election_navigation(locale):
    assert Image.open(BytesIO(vacancies(locale, POSITIONS, "₵"))).width == 1080
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    service = Mock(spec=GovernmentService)
    service.list_results.return_value = ()
    service.ballots.return_value = (Ballot(2, OfficeKind.PARLIAMENT, 3, 4, NOW, (21, 22, 23)),)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    start = click(locale=locale)
    await tree.get_command("election", guild=GUILD).get_command("results").callback(start)
    voter = click(locale=locale)
    await button(view(start), message(locale, "poll.ballots")).callback(voter)
    service.ballots.assert_awaited_once_with(GUILD.id, USER)
    assert "<@21>" in voter.followup.send.await_args.args[0]
    assert button(view(voter), message(locale, "menu.offices"))
