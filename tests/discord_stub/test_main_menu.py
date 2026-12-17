"""Offline interaction paths through the entire installed guild menu."""

import asyncio
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.agenda import Agenda, Diagnostics, Mandate, Notice
from civitas.app.law import ActKind
from civitas.app.profile import ProfileDetails
from civitas.bot.agenda import PANELS, ROUTES
from civitas.bot.localization import message
from civitas.bot import admin, appeals, assets, court, government, jobs, law, market, private_jobs
from civitas.bot import graphics, prosecutor, receipts, reports, treasury
from civitas.bot.city_art import atlas
from civitas.bot.city import add_city_commands
from civitas.bot.finance_art import treasury as treasury_chart
from civitas.bot.client import create_bot
from civitas.bot.menu import MainMenu
from civitas.bot.menu_forms import CommandForm
from civitas.domain.citizens import Citizen, CitizenStatus
from civitas.domain.government import OfficeKind
from test_government_commands import CERTIFIED, START
from test_report_commands import _sample_report
from test_market_commands import ORDER

pytestmark = pytest.mark.asyncio


def interaction(bot, *, uid=100, locale=discord.Locale.russian, administrator=True):
    return SimpleNamespace(
        id=111, guild_id=101, locale=locale, client=bot, guild=Mock(get_member=Mock(return_value=None)), extras={},
        type=discord.InteractionType.component, created_at=START,
        user=SimpleNamespace(id=uid, display_name="Алиса", display_avatar=Mock(url="https://example.org/a.png")),
        permissions=discord.Permissions(administrator=administrator),
        app_permissions=discord.Permissions(embed_links=True, attach_files=True),
        response=SimpleNamespace(defer=AsyncMock(), send_modal=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
        edit_original_response=AsyncMock(), followup=SimpleNamespace(send=AsyncMock()),
    )


@pytest.fixture
def bot():
    client = create_bot(citizens_service=AsyncMock(), guild_id=101, wallet_service=AsyncMock())
    tree = client.tree
    scope = {"guild_scope": client.guild_scope}
    admin.add_admin_commands(tree, **scope, audit_service=Mock(), admission_service=Mock(),
                             maintenance_service=Mock(), presentation_service=Mock())
    jobs.add_job_commands(tree, **scope, job_service=Mock())
    market.add_market_commands(tree, **scope, market_service=Mock(
        order_access=AsyncMock(return_value=(ORDER, ORDER.seller_citizen_id)), is_arbiter=Mock(return_value=False),
        list_orders=AsyncMock(return_value=()),
    ))
    assets.add_asset_commands(tree, **scope, asset_service=Mock(
        resale_enabled=True, catalog=AsyncMock(return_value=()), can_issue=Mock(return_value=False),
    ))
    private_jobs.add_private_job_commands(tree, **scope, private_jobs_service=Mock())
    treasury.add_treasury_commands(tree, **scope, treasury_service=AsyncMock())
    receipts.add_receipt_commands(tree, **scope, service=Mock(), currency_symbol="₵")
    reports.add_report_commands(tree, **scope, service=Mock(get_report=AsyncMock(return_value=_sample_report())),
                                currency_symbol="₵")
    government.add_government_commands(tree, **scope, government_service=Mock(
        get_public_result=AsyncMock(return_value=CERTIFIED), list_offices=AsyncMock(return_value=()),
    ))
    court.add_court_commands(tree, **scope, service=Mock(), case_service=Mock())
    appeals.add_appeal_commands(tree, **scope, service=Mock())
    prosecutor.add_prosecutor_commands(tree, **scope, service=Mock())
    for kind in ActKind:
        law.add_law_commands(tree, **scope, service=Mock(), act_kind=kind)
    client.guide_staff = {prefix: {100} for prefix in (
        "admin audit", "admin maintenance", "jobs staff", "assets staff", "election commission",
    )}
    return client


async def menu(bot, **kwargs):
    request = interaction(bot, **kwargs)
    await bot.tree.get_command("menu", guild=bot.guild_scope).callback(request)
    payload = request.response.send_message.await_args.kwargs
    assert payload["ephemeral"]
    assert Image.open(payload["file"].fp).size == (1080, 546)
    return payload["view"]


async def test_catalog_opens_directly_from_picker_and_empty_view_offers_next_steps(bot):
    panel = await menu(bot)
    request = interaction(bot)
    await panel._launch(request, name="assets catalog")
    request.response.send_modal.assert_not_awaited()
    payload = request.followup.send.await_args.kwargs
    labels = {getattr(c, "label", None) for c in payload["view"].children}
    assert {"Моё имущество", "Перепродажа"} <= labels and "Шаблоны имущества" not in labels


@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_all_installed_commands_have_a_localized_route_and_serializable_form(bot, locale):
    panel = await menu(bot, locale=locale)
    expected = {cmd.qualified_name for cmd in bot.tree.walk_commands(guild=bot.guild_scope)
                if isinstance(cmd, app_commands.Command)} - {"menu"}
    assert set(panel.commands) == expected
    assert len(expected) > 90
    for section in panel.groups:
        panel.section = section
        panel.render()
        assert len(panel.to_components()) <= 5
        picker = next(item for item in panel.children if item.row == 2)
        assert 1 <= len(picker.options) <= 25
        assert {opt.value for opt in picker.options} == set(panel.groups[section])
        for name, command in panel.groups[section].items():
            assert not command.checks, name
            for offset in range(0, len(command.parameters), 5):
                form = CommandForm(interaction(bot, locale=locale), command, AsyncMock(), offset=offset)
                assert 0 < len(form.title) <= 45
                assert 1 <= len(form.to_components()) <= 5
                for label in form.children:
                    assert 0 < len(label.text) <= 45
                    assert len(label.description or "") <= 100
                    if isinstance(label.component, discord.ui.Select):
                        assert 1 <= len(label.component.options) <= 25


async def test_staff_visibility_and_permission_loss(bot):
    citizen = await menu(bot, uid=200, administrator=False)
    assert "staff" not in citizen.groups and "commission" not in citizen.groups
    assert {name for name in citizen.commands if name.startswith("court appeal ")} == {
        "court appeal file", "court appeal show",
    }
    assert not await citizen.interaction_check(interaction(bot))
    staff = await menu(bot)
    assert {name for name in staff.groups["commission"] if name.startswith("court appeal ")} == {
        "court appeal open", "court appeal record", "court appeal voters", "court appeal confirm",
    }
    opening = interaction(bot)
    await staff._launch(opening, name="admin admission add")
    form = opening.response.send_modal.await_args.args[0]
    assert not await form.interaction_check(interaction(bot, uid=200))
    form.fields[0][1]._values = [Mock(spec=discord.Member, guild=bot.guild_scope)]
    revoked = interaction(bot, administrator=False)
    await form.on_submit(revoked)
    assert revoked.response.send_message.await_args.kwargs["ephemeral"]
    revoked.response.defer.assert_not_awaited()


async def test_wallet_transfer_from_menu_validates_and_previews_without_charging(bot):
    panel = await menu(bot)
    click = interaction(bot)
    switch = next(item for item in panel.children if item.row == 0)
    switch._values = ["wallet"]
    await switch.callback(click)
    assert panel.section == "wallet"
    transfer = next(item for item in panel.children if getattr(item, "label", None) == "Перевести")
    await transfer.callback(click)
    form = click.response.send_modal.await_args.args[0]
    user = Mock(spec=discord.Member, guild=bot.guild_scope, id=200)
    form.fields[0][1]._values = [user]
    form.fields[1][1]._value = "-10"
    invalid = interaction(bot)
    await form.on_submit(invalid)
    assert invalid.response.send_message.await_args.kwargs["ephemeral"]
    bot._wallet_service.prepare_transfer.assert_not_awaited()
    form.fields[1][1]._value = "50"
    valid = interaction(bot)
    await form.on_submit(valid)
    bot._wallet_service.prepare_transfer.assert_awaited_once_with(101, 100, 200, 50)
    bot._wallet_service.transfer.assert_not_awaited()
    assert "<@200>" in valid.edit_original_response.await_args.kwargs["embed"].description


async def test_long_form_preserves_prior_answers_and_converts_choices(bot):
    panel = await menu(bot)
    dispatch = AsyncMock()
    command = panel.commands["contracts create"]
    first = CommandForm(interaction(bot), command, dispatch)
    for (_, item), value in zip(first.fields, ("Title", "Terms", "70", "24", "Reason"), strict=True):
        item._value = value
    request = interaction(bot)
    await first.on_submit(request)
    dispatch.assert_not_awaited()
    resume = request.response.send_message.await_args.kwargs["view"]
    click = interaction(bot)
    await resume.children[0].callback(click)
    second = click.response.send_modal.await_args.args[0]
    second.fields[1][1]._value = "5"
    submit = interaction(bot)
    await second.on_submit(submit)
    dispatch.assert_awaited_once_with(submit, title="Title", terms="Terms", amount=70, hours=24,
                                      reason="Reason", citizen=None, company_id=5)
    choice = CommandForm(submit, panel.commands["court case returns"], dispatch)
    choice.fields[0][1]._values = [choice.fields[0][1].options[0].value]
    await choice.on_submit(submit)
    assert isinstance(dispatch.await_args.kwargs["act_kind"], app_commands.Choice)
    assert dispatch.await_args.kwargs["page"] == 1


async def test_private_profile_without_file_permissions_still_shows_text_and_navigation(bot):
    bot._citizens_service.get_profile.return_value = Citizen(5, 1, 100, CitizenStatus.VERIFIED, START, START)
    bot._wallet_service.balance.return_value = 241
    click = interaction(bot)
    click.app_permissions.attach_files = False
    await bot.tree.get_command("profile", guild=bot.guild_scope).callback(click)
    output = click.followup.send.await_args.kwargs
    assert output["ephemeral"] and "file" not in output
    assert "241" in output["embed"].description
    assert any(item.label == "Главное меню" for item in output["view"].children)


async def test_menu_results_and_reports_are_private_even_on_modal_submit(bot):
    panel = await menu(bot)
    for name, values in (("treasury report", {"previous": True}), ("election results", {"election_id": 3})):
        request = interaction(bot)
        request.type = discord.InteractionType.modal_submit
        await panel.commands[name].callback(request, **values)
        request.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
        data = request.followup.send.await_args.kwargs
        assert data["ephemeral"] and Image.open(data["file"].fp).width == 1080
        assert data["embed"].image.url == "attachment://civitas.png"


async def test_documents_and_graphs_support_long_unicode_names_and_flat_balances():
    for language in ("ru", "en"):
        report = _sample_report()
        report.opening_balance = report.closing_balance = 20
        report.daily_balances = (20,) * 7
        for data in (
            graphics.document(language, "asset", 24, "Длинное название" * 7, [("Код", "Пример")], b"bad avatar"),
            graphics.government(language, [("Судья", graphics.Portrait("Alice"))],
                                [(1, graphics.Portrait("Анна")), (2, None), (3, graphics.Portrait("Art"))]),
            treasury_chart(language, report, "₵"),
        ):
            image = Image.open(BytesIO(data))
            assert image.format == "PNG" and image.size[0] == 1080


async def test_company_card_preselects_the_company_and_validates_remaining_inputs(bot):
    panel = await menu(bot)
    run = AsyncMock()
    form = CommandForm(interaction(bot), panel.commands["market offer"], run, bound={"company_id": 23})
    assert [param.name for param, _ in form.fields] == ["title", "terms", "price", "delivery_hours"]
    for (_, field), value in zip(form.fields, ("Artwork", "One banner", "20", "24"), strict=True):
        field._value = value
    request = interaction(bot)
    await form.on_submit(request)
    run.assert_awaited_once_with(request, company_id=23, title="Artwork", terms="One banner",
                                 price=20, delivery_hours=24)


async def test_clearing_a_role_requires_an_explicit_confirmation(bot):
    panel = await menu(bot)
    run = AsyncMock()
    form = CommandForm(interaction(bot), panel.commands["admin setup role"], run)
    kind, role = [field for _, field in form.fields]
    assert isinstance(role, discord.ui.RoleSelect) and not role.required
    kind._values = [kind.options[0].value]
    request = interaction(bot)
    await form.on_submit(request)
    run.assert_not_awaited()
    check = request.response.send_message.await_args.kwargs["view"]
    click = interaction(bot)
    await check.children[0].callback(click)
    await check.children[0].callback(click)
    run.assert_awaited_once()
    assert run.await_args.kwargs["role"] is None and run.await_args.kwargs["kind"].value == kind.values[0]


async def test_profile_attaches_private_id_and_uses_the_invoking_members_avatar(bot):
    bot._citizens_service.get_profile.return_value = Citizen(5, 1, 100, CitizenStatus.VERIFIED, START, START)
    bot._wallet_service.balance.return_value = 125
    request = interaction(bot)
    avatar = BytesIO()
    Image.new("RGB", (128, 128), "gold").save(avatar, "PNG")
    read = request.user.display_avatar.replace.return_value.read = AsyncMock(return_value=avatar.getvalue())
    await bot.tree.get_command("profile", guild=bot.guild_scope).callback(request)
    read.assert_awaited_once()
    result = request.followup.send.await_args.kwargs
    assert result["ephemeral"] and "125 ₵" in result["embed"].description
    assert Image.open(result["file"].fp).size == (1080, 546)


async def test_profile_without_file_permissions_keeps_registry_details_and_actions(bot):
    bot._citizens_service.get_profile.return_value = Citizen(42, 1, 100, CitizenStatus.VERIFIED, START, START)
    bot._wallet_service.balance.return_value = 125
    click = interaction(bot)
    click.app_permissions.attach_files = False
    await bot.tree.get_command("profile", guild=bot.guild_scope).callback(click)
    click.user.display_avatar.replace.assert_not_called()
    reply = click.followup.send.await_args.kwargs
    assert reply["ephemeral"] and "file" not in reply
    assert "000042" in reply["embed"].description and START.strftime("%d.%m.%Y") in reply["embed"].description
    assert button(reply["view"], message(click.locale, "ui.history"))


@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_citizen_id_from_menu_keeps_private_finances_out_of_the_image(locale):
    profile, wallet = AsyncMock(), AsyncMock()
    client = create_bot(citizens_service=AsyncMock(), guild_id=101, profile_service=profile, wallet_service=wallet)
    panel = await menu(client, locale=locale)
    citizen = Citizen(42, 1, 100, CitizenStatus.VERIFIED, START, START)
    images = []
    for amount, company, asset in ((250, "Cafe", "Office"), (127, "Print", "Workshop")):
        profile.get_profile.return_value = ProfileDetails(citizen, (OfficeKind.PARLIAMENT,), (company,), (asset,))
        wallet.balance.return_value = amount
        click = interaction(client, locale=locale)
        click.user.display_avatar.replace.return_value.read = AsyncMock(side_effect=TimeoutError)
        await button(panel, "01  " + message(locale, "art.citizen")).callback(click)
        reply = click.followup.send.await_args.kwargs
        assert reply["ephemeral"]
        assert all(value in reply["embed"].description for value in (
            "000042", START.strftime("%d.%m.%Y"), message(locale, "profile.office.parliament"),
            str(amount), company, asset,
        ))
        images.append(reply["file"].fp.read())
    assert images[0] == images[1]


@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
@pytest.mark.parametrize("with_jobs", [True, False])
async def test_panorama_matches_button_order_and_preserves_missing_positions(bot, locale, with_jobs):
    routes = ["profile", "wallet balance", "jobs list", "market list", "election results", "court case list"]
    labels = ["citizen", "bank", "jobs", "trade", "vote", "court"]
    if not with_jobs:
        bot.tree.remove_command("jobs", guild=bot.guild_scope)
    payload = await personal_menu(bot, Agenda(True), locale)
    buttons = [item for item in payload["view"].children if item.row in (3, 4)]
    expected = [(i, message(locale, f"art.{key}")) for i, key in enumerate(labels) if with_jobs or i != 2]
    card, = payload["attachments"]
    assert message(locale, "menu.map_hint") in payload["embed"].description
    from civitas.app.seasons import city_time, conditions
    assert card.fp.read() == atlas(tuple(expected), phase="night", scene=conditions(city_time(START, 3)))
    assert card.description == " · ".join(f"{i + 1:02d} {label}" for i, label in expected)
    for item, (i, label) in zip(buttons, expected, strict=True):
        assert item.label == f"{i + 1:02d}  {label}"
        assert item.row == 3 + i // 3
        assert item.callback.keywords["name"] == routes[i]


async def test_menu_remains_navigable_without_embeds_or_attachments(bot):
    request = interaction(bot)
    request.app_permissions = discord.Permissions.none()
    await bot.tree.get_command("menu", guild=bot.guild_scope).callback(request)
    payload = request.response.send_message.await_args.kwargs
    assert "Личный кабинет" in payload["content"] and not payload["embed"] and "file" not in payload
    assert message(request.locale, "menu.map_hint") not in payload["content"]
    switch = next(item for item in payload["view"].children if item.row == 0)
    switch._values = ["jobs"]
    await switch.callback(request)
    request.response.defer.assert_awaited_once()
    update = request.edit_original_response.await_args.kwargs
    assert "Найти работу" in update["content"] and update["attachments"] == []
    assert any(getattr(item, "label", "") == "Задания NPC" for item in update["view"].children)


async def personal_menu(bot, agenda, locale=discord.Locale.russian):
    bot.agenda_service = AsyncMock()
    bot.agenda_service.load.return_value = agenda
    request = interaction(bot, locale=locale)
    await bot.tree.get_command("menu", guild=bot.guild_scope).callback(request)
    request.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    return request.edit_original_response.await_args.kwargs


def button(view, label):
    return next(item for item in view.children if getattr(item, "label", None) == label)


@pytest.mark.parametrize("office", ["president", "senator", "judge"])
@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_office_card_refresh_and_text_fallback(bot, office, locale):
    end = START + timedelta(days=28)
    term = Mandate(office, START, end, START + timedelta(days=7))
    payload = await personal_menu(bot, Agenda(True, (office,), mandates=(term,)), locale)
    panel = payload["view"]
    picker = next(item for item in panel.children if item.row == 0)
    picker._values = [office]
    click = interaction(bot, locale=locale)
    await picker.callback(click)
    data = click.edit_original_response.await_args.kwargs
    assert data["embed"].image.url == "attachment://civitas.png"
    assert discord.utils.format_dt(end, "f") in data["embed"].description
    assert discord.utils.format_dt(end, "R") in data["embed"].description
    if office in ("president", "senator"):
        assert message(locale, "desk.inbox") in data["embed"].description
        assert button(panel, message(locale, "desk.budget"))
        assert button(panel, message(locale, "ui.contracts"))
    with Image.open(data["attachments"][0].fp) as card:
        assert card.size == (1080, 410)

    click.app_permissions.attach_files = False
    await button(panel, message(locale, "ui.refresh")).callback(click)
    data = click.edit_original_response.await_args.kwargs
    assert not data["attachments"] and not data["embed"].image.url
    assert discord.utils.format_dt(end, "f") in data["embed"].description
    assert "25%" in data["embed"].description

    click.app_permissions = discord.Permissions.none()
    await button(panel, message(locale, "ui.refresh")).callback(click)
    data = click.edit_original_response.await_args.kwargs
    assert not data["attachments"] and data["embed"] is None
    assert discord.utils.format_dt(end, "f") in data["content"]
    assert discord.utils.format_dt(START, "d") in data["content"] and "25%" in data["content"]

    bot.agenda_service.load.return_value = Agenda(True)
    await button(panel, message(locale, "ui.refresh")).callback(click)
    assert panel.section == "home" and office not in panel.sections
    assert discord.utils.format_dt(end, "f") not in click.edit_original_response.await_args.kwargs["content"]


async def test_switching_away_while_office_card_loads_keeps_the_last_selection(bot):
    term = Mandate("judge", START, START + timedelta(days=28), START)
    panel = (await personal_menu(bot, Agenda(True, ("judge",), mandates=(term,))))["view"]
    first, second = interaction(bot), interaction(bot)
    sending, resume, acknowledged = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slow_edit(**kwargs):
        sending.set()
        await resume.wait()

    first.edit_original_response.side_effect = slow_edit
    second.response.defer.side_effect = acknowledged.set
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        tasks.create_task(panel._navigate(first, section="judge"))
        await sending.wait()
        tasks.create_task(panel._navigate(second, section="inbox"))
        await acknowledged.wait()
        assert panel.section == "judge"
        second.edit_original_response.assert_not_awaited()
        resume.set()
    assert panel.section == "inbox"
    assert not second.edit_original_response.await_args.kwargs["attachments"]


@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_personal_panels_and_all_notice_routes_are_serializable(bot, locale):
    add_city_commands(bot.tree, guild_scope=bot.guild_scope, service=Mock(), treasury=AsyncMock(), symbol="₵")
    data = Agenda(True, (*PANELS, "commission"), tuple(Notice(kind, i + 1, START) for i, kind in enumerate(ROUTES)),
                  Diagnostics(True, 1, 0, 0, 2, 1, 4))
    payload = await personal_menu(bot, data, locale)
    panel = payload["view"]
    assert len(panel.notices) == len(ROUTES)
    for kind, (name, key) in ROUTES.items():
        assert key in {param.name for param in panel.commands[name].parameters}
        extra = {"candidate"} if kind.startswith("replace_") else {"role"} if kind.startswith("sign_") else set()
        assert {p.name for p in panel.commands[name].parameters if p.required} <= {key} | extra
    for role, (_, names) in PANELS.items():
        assert set(panel.groups[role]) == set(names)
    for section in panel.sections:
        panel.section = section
        embed = panel.render()
        assert len(embed.description) < 1800
        assert len(panel.to_components()) <= 5
        for item in panel.children:
            if isinstance(item, discord.ui.Select):
                assert 1 <= len(item.options) <= 25
                assert all(0 < len(opt.label) <= 100 for opt in item.options)
    assert "diagnostics" in panel.sections
    bot.agenda_service.load.return_value = Agenda()
    await button(panel, "Обновить" if locale == discord.Locale.russian else "Refresh").callback(interaction(bot))
    assert panel.section == "home" and not panel.notices
    assert not set(PANELS).intersection(panel.sections)
    assert "commission" not in panel.sections and "jobs staff review" not in panel.commands
    assert "diagnostics" not in panel.sections and "inbox" not in panel.sections


async def test_court_queues_bind_case_and_role_and_expire_with_mandate(bot):
    items = (Notice("replace_judge", 41), Notice("case", 7), Notice("appeal_vote", 2))
    payload = await personal_menu(bot, Agenda(True, ("president",), items))
    panel = payload["view"]
    await button(panel, "Требует внимания").callback(interaction(bot))
    await button(panel, "Мои дела").callback(interaction(bot))
    assert [o.value for o in next(i for i in panel.children if i.row == 2).options] == ["case/7"]
    await button(panel, "Требует внимания").callback(interaction(bot))
    await button(panel, "Назначения по делам").callback(interaction(bot))
    picker = next(i for i in panel.children if i.row == 2)
    assert [o.value for o in picker.options] == ["replace_judge/41"]
    picker._values = ["replace_judge/41"]
    request = interaction(bot)
    await picker.callback(request)
    modal = request.response.send_modal.await_args.args[0]
    assert modal.bound == {"case_id": 41}
    assert isinstance(modal.fields[0][1], discord.ui.UserSelect)
    bot.agenda_service.load.return_value = Agenda(True, ("senator",), (Notice("sign_prosecutor", 73),))
    await button(panel, "Обновить").callback(interaction(bot))
    assert panel.focus is None and "president" not in panel.sections
    await button(panel, "На подпись").callback(interaction(bot))
    target = panel.commands["court case substitute"]
    target._callback = AsyncMock()
    picker = next(i for i in panel.children if i.row == 2)
    picker._values = ["sign_prosecutor/73"]
    await picker.callback(interaction(bot))
    args = target.callback.await_args.kwargs
    assert args["role"].value == "PROSECUTOR" and args["proposal_id"] == 73


async def test_inbox_pagination_card_and_return_reload_permissions(bot):
    items = tuple(Notice("deliver", i) for i in range(10, 18)) + (Notice("deliver", ORDER.id),)
    payload = await personal_menu(bot, Agenda(True, (), items))
    panel = payload["view"]
    assert "Требует внимания" in payload["embed"].description
    assert "Стать гражданином" not in [getattr(c, "label", "") for c in panel.children]
    await button(panel, "Требует внимания").callback(interaction(bot))
    assert panel.section == "inbox" and panel.page == 0
    await button(panel, message("ru", "guide.next")).callback(interaction(bot))
    picker = next(i for i in panel.children if i.row == 2)
    assert len(picker.options) == 1 and picker.options[0].value == f"deliver/{ORDER.id}"
    picker._values = [picker.options[0].value]
    outsider = interaction(bot, uid=200)
    await picker.callback(outsider)
    outsider.followup.send.assert_not_awaited()
    click = interaction(bot)
    await picker.callback(click)
    card = click.followup.send.await_args.kwargs
    assert card["ephemeral"] and click.extras["agenda_page"] == 1
    back = interaction(bot)
    bot.agenda_service.load.return_value = Agenda(True, (), items[:1])
    await button(card["view"], "К очереди").callback(back)
    updated = back.edit_original_response.await_args.kwargs["view"]
    assert updated.page == 0 and updated.section == "inbox" and updated.notices == items[:1]


async def test_agenda_failure_discards_old_data_but_keeps_ordinary_menu(bot):
    panel = (await personal_menu(bot, Agenda(True, ("judge",), (Notice("case", 1000),))))["view"]
    bot.agenda_service.load.side_effect = TimeoutError("private detail")
    request = interaction(bot)
    request.app_permissions = discord.Permissions.none()
    await button(panel, "Обновить").callback(request)
    text = request.edit_original_response.await_args.kwargs["content"]
    assert "Не удалось" in text and "private detail" not in text and "1000" not in text
    assert not panel.notices and "judge" not in panel.sections
    assert "wallet" in panel.sections


async def test_arbiter_shortcut_and_return_after_access_changes(bot):
    url = "https://poll.example.test/7"
    payload = await personal_menu(bot, Agenda(True, ("arbiter",), voting=((OfficeKind.PARLIAMENT, START),),
                                             poll_links=((OfficeKind.PARLIAMENT, url),)))
    assert button(payload["view"], "Голосовать · Сенат").url == url
    assert "Выборы Сената в EasyPoll" in payload["embed"].description
    panel = payload["view"]
    switch = next(item for item in panel.children if item.row == 0)
    switch._values = ["arbiter"]
    await switch.callback(interaction(bot))
    click = interaction(bot)
    await button(panel, "Очередь споров").callback(click)
    listing = click.followup.send.await_args.kwargs
    assert listing["ephemeral"] and click.extras["menu_section"] == "arbiter"
    button(listing["view"], "Заказы")
    bot.agenda_service.load.return_value = Agenda(True)
    back = interaction(bot)
    await button(listing["view"], "К разделу").callback(back)
    refreshed = back.edit_original_response.await_args.kwargs["view"]
    assert refreshed.section == "home" and "arbiter" not in refreshed.sections
