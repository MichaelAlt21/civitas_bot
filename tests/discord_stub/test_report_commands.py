from datetime import UTC, date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.bot.finance_art import treasury
from civitas.bot.reports import _send_report, add_report_commands

GUILD_ID = 101
CHANNEL_ID = 500


def _sample_report():
    starts_at = datetime(2026, 11, 9, tzinfo=UTC)
    return SimpleNamespace(
        window=SimpleNamespace(week_start=date(2026, 11, 9), starts_at=starts_at),
        as_of=datetime(2026, 11, 16, tzinfo=UTC),
        daily_balances=(8150, 8120, 8190, 8194, 8214, 8184, 8219),
        opening_balance=8000, closing_balance=8219, available_cash=8189, cash_reserved=30,
        open_escrow=10, total_income=279, company_fees=150, sales_tax=20, asset_sales=70, asset_resale_tax=4, court_fines=35,
        treasury_issuance=0, other_income=0, total_expenses=60, npc_payouts=30, contract_payouts=30,
        other_expenses=0, exchange_issued=50, exchange_removed=10, total_issued=290, starter_grants=250, transaction_count=8,
        settled_orders=1, asset_purchases=1, budget_limit=800,
        budget_articles=(SimpleNamespace(code="state_contracts", cap=250, spent=30, reserved=30),),
        private_evidence="SECRET: private proof, citizen and account IDs",
    )


@pytest.mark.parametrize("locale", ["ru", "en", None])
def test_treasury_graph_uses_only_aggregates_and_separates_reserved_budget(locale):
    report = _sample_report()
    original = treasury(locale, report, "₵")
    report.private_evidence = "Unrelated private content"
    assert original == treasury(locale, report, "₵")
    report.budget_articles[0].reserved = 0
    with Image.open(BytesIO(original)) as full, Image.open(BytesIO(treasury(locale, report, "₵"))) as reduced:
        assert full.crop((0, 0, 1080, 600)).tobytes() == reduced.crop((0, 0, 1080, 600)).tobytes()
        assert full.crop((62, 702, 1018, 713)).tobytes() != reduced.crop((62, 702, 1018, 713)).tobytes()


@pytest.mark.parametrize("limit", [None, 0, 800])
def test_treasury_graph_handles_historical_snapshot_without_daily_series(limit):
    report = _sample_report()
    report.budget_limit = limit
    report.budget_articles = ()
    report.daily_balances = ()
    report.opening_balance = 2**63 - 1
    report.closing_balance = 0
    with Image.open(BytesIO(treasury(None, report, "CP"))) as chart:
        assert chart.size == (1080, 619 if limit is None else 766)


def _report_command(service, *, has_existing_treasury):
    client = discord.Client(intents=discord.Intents.none())
    tree = app_commands.CommandTree(client)
    guild_scope = discord.Object(id=GUILD_ID)
    if has_existing_treasury:
        group = app_commands.Group(name="treasury", description="State treasury")
        tree.add_command(group, guild=guild_scope)
    add_report_commands(tree, guild_scope=guild_scope, service=service, currency_symbol="₵")
    group = tree.get_command("treasury", guild=guild_scope)
    assert group is not None
    assert tree.get_command("treasury") is None
    return group.get_command("report")


@pytest.mark.asyncio
@pytest.mark.parametrize(("locale", "title", "label", "resale_label", "fine_label", "has_existing_treasury"), [
    (discord.Locale.russian, "Отчёт казны", "Налог с продаж", "Налог на перепродажу имущества",
     "Поступившие судебные штрафы", True),
    (discord.Locale.american_english, "Treasury report", "Sales tax", "Property resale tax", "Court fines received", False),
])
async def test_treasury_report_is_public_and_aggregated(locale, title, label, resale_label, fine_label, has_existing_treasury):
    service = SimpleNamespace(get_report=AsyncMock(return_value=_sample_report()))
    command = _report_command(service, has_existing_treasury=has_existing_treasury)
    interaction = SimpleNamespace(
        guild_id=GUILD_ID, locale=locale,
        response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()),
    )

    await command.callback(interaction, previous=True)

    service.get_report.assert_awaited_once_with(GUILD_ID, previous=True)
    interaction.response.defer.assert_awaited_once_with(thinking=True)
    sent = interaction.followup.send.await_args.kwargs
    assert not sent.get("ephemeral", False)
    assert sent["embed"].title == title
    body = "\n".join(field.value for field in sent["embed"].fields)
    assert "7%" in body
    assert f"{label} · 20 ₵" in body
    assert f"{resale_label} · 4 ₵" in body
    assert f"{fine_label} · 35 ₵" in body
    assert "SECRET" not in body
    assert sent["allowed_mentions"].to_dict() == {"parse": []}


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [None, 0])
async def test_report_without_positive_budget_has_no_percentage(limit):
    report = _sample_report()
    report.budget_limit = limit
    report.budget_articles = ()
    command = _report_command(SimpleNamespace(get_report=AsyncMock(return_value=report)), has_existing_treasury=False)
    interaction = SimpleNamespace(
        guild_id=GUILD_ID, locale=discord.Locale.american_english,
        response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()),
    )
    await command.callback(interaction)
    fields = interaction.followup.send.await_args.kwargs["embed"].fields
    assert not any("%" in field.value for field in fields)
    assert any("Weekly budget cap" in field.name for field in fields) == (limit == 0)


@pytest.mark.asyncio
async def test_report_in_wrong_guild_returns_private_denial_without_reading_data():
    service = SimpleNamespace(get_report=AsyncMock())
    command = _report_command(service, has_existing_treasury=False)
    interaction = SimpleNamespace(
        guild_id=GUILD_ID + 1, locale=discord.Locale.american_english,
        response=SimpleNamespace(send_message=AsyncMock()),
    )

    await command.callback(interaction)

    assert interaction.response.send_message.await_args.kwargs["ephemeral"]
    service.get_report.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("attach", [True, False])
async def test_weekly_delivery_uses_bilingual_aggregates_and_reuses_nonce_after_error(attach):
    channel = Mock(spec=discord.TextChannel)
    channel.guild = SimpleNamespace(id=GUILD_ID, me=Mock())
    channel.permissions_for.return_value = discord.Permissions(attach_files=attach)
    channel.id = CHANNEL_ID
    channel.send = AsyncMock(side_effect=[RuntimeError("temporary"), SimpleNamespace(id=900)])
    client = SimpleNamespace(get_channel=Mock(return_value=None), fetch_channel=AsyncMock(return_value=channel))
    delivery = SimpleNamespace(channel_id=CHANNEL_ID, report=_sample_report())

    with pytest.raises(RuntimeError, match="temporary"):
        await _send_report(client, delivery, guild_id=GUILD_ID, currency_symbol="₵")
    assert await _send_report(client, delivery, guild_id=GUILD_ID, currency_symbol="₵") == 900

    first, second = [call.kwargs for call in channel.send.await_args_list]
    assert ("file" in second) == attach
    if attach:
        assert second["embed"].image.url == "attachment://civitas.png"
        assert second["file"] is not first["file"]
    assert first["nonce"] == second["nonce"] and len(first["nonce"]) <= 25
    assert second["embed"].title == "Отчёт казны / Treasury report"
    body = "\n".join(field.value for field in second["embed"].fields)
    assert "Налог с продаж / Sales tax · 20 ₵" in body
    assert "SECRET" not in body


@pytest.mark.asyncio
async def test_weekly_delivery_refuses_a_channel_from_another_guild():
    channel = Mock(spec=discord.TextChannel)
    channel.guild = SimpleNamespace(id=GUILD_ID + 1)
    channel.send = AsyncMock()
    client = SimpleNamespace(get_channel=Mock(return_value=channel))

    with pytest.raises(ValueError, match="configured guild"):
        await _send_report(client, SimpleNamespace(channel_id=CHANNEL_ID), guild_id=GUILD_ID, currency_symbol="₵")

    channel.send.assert_not_awaited()
