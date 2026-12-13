"""Private job artwork, picker routes, deadline display and text fallback."""

from dataclasses import replace
from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock

import discord
import pytest
from discord import app_commands
from PIL import Image

from civitas.app.jobs import JobService
from civitas.app.private_jobs import PrivateJobService
from civitas.bot import jobs
from civitas.bot.job_art import Listing, board, job_card, _steps
from civitas.bot.localization import message
from civitas.bot.private_jobs import add_private_job_commands
from civitas.domain.jobs import JobDetail
from test_interactive_paths import GUILD, USER, click, view, button
from test_job_commands import CLAIM, TASK
from test_private_job_commands import OPEN_JOB, SUBMITTED_JOB


def request(locale=discord.Locale.russian, *, files=True):
    invocation = click(locale=locale)
    invocation.app_permissions = discord.Permissions(embed_links=True, attach_files=files)
    return invocation


@pytest.fixture
def exchange():
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    npc = Mock(spec=JobService)
    firms = Mock(spec=PrivateJobService)
    jobs.add_job_commands(tree, guild_scope=GUILD, job_service=npc)
    add_private_job_commands(tree, guild_scope=GUILD, private_jobs_service=firms)
    return tree.get_command("jobs", guild=GUILD).get_command("list"), npc, firms


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", [discord.Locale.russian, discord.Locale.american_english])
async def test_open_board_switch_sources_and_return_from_empty_page(exchange, locale):
    command, npc, firms = exchange
    tasks = tuple(replace(TASK, id=i) for i in range(1, 11))
    npc.list_tasks.side_effect = [tasks, ()]
    firms.list_jobs.return_value = (OPEN_JOB,)
    opening = request(locale)
    await command.callback(opening, page=2)
    panel = view(opening)
    assert not await panel.interaction_check(click(USER+1))
    result = opening.followup.send.await_args.kwargs
    assert result["embed"].description == message(locale, "jobs.list.details")
    with Image.open(result["file"].fp) as im:
        assert im.size == (1080, 1306)
    selector = next(child for child in panel.children if isinstance(child, discord.ui.Select))
    assert len(selector.options) == 10
    assert selector.options[0].value == "1"
    assert "30 ₵" in selector.options[0].description and "UTC" in selector.options[0].description
    company = request(locale)
    await button(panel, message(locale, "ui.work")).callback(company)
    firms.list_jobs.assert_awaited_once_with(GUILD.id, USER, page=1)
    result = company.followup.send.await_args.kwargs
    assert result["file"].fp.read() == board(locale, (Listing.company(OPEN_JOB),), "₵", "ui.work", 1)
    back = request(locale)
    await button(view(company), message(locale, "ui.jobs")).callback(back)
    npc.list_tasks.assert_awaited_with(GUILD.id, USER, page=1)
    assert button(view(back), message(locale, "ui.work"))
    assert not any(isinstance(item, discord.ui.Select) for item in view(back).children)


@pytest.mark.asyncio
@pytest.mark.parametrize("files", [True, False])
async def test_board_fallback_keeps_text_and_picker(exchange, files, monkeypatch):
    command, npc, _ = exchange
    npc.list_tasks.return_value = (TASK,)
    draw = Mock(side_effect=OSError("missing font"))
    monkeypatch.setattr(jobs, "board", draw)
    opening = request(files=files)
    await command.callback(opening)
    result = opening.followup.send.await_args.kwargs
    assert draw.called is files
    assert "file" not in result and TASK.title in result["embed"].description
    assert "30 ₵" in result["embed"].description
    assert any(isinstance(item, discord.ui.Select) for item in view(opening).children)


@pytest.mark.asyncio
async def test_private_claim_and_deadline_are_not_shared_with_other_viewers(exchange):
    command, npc, _ = exchange
    npc.get_task_details.return_value = JobDetail(TASK, CLAIM)
    for viewer, when, state, can_submit in (
        (USER, TASK.expires_at - timedelta(seconds=1), "claimed", True),
        (USER, TASK.expires_at, "expired", False),
        (USER+1, TASK.created_at, "unavailable", False),
    ):
        invocation = request()
        invocation.created_at = when
        invocation.user.id = viewer
        await command.callback(invocation, task_id=TASK.id)
        result = invocation.followup.send.await_args.kwargs
        assert ("Сдать работу" in [b.label for b in view(invocation).children]) == can_submit
        expected = Listing.npc(TASK, CLAIM.status if viewer == USER else None, available=False).at(when)
        assert expected.state == state
        assert result["file"].fp.read() == job_card("ru", expected, "₵")
    npc.submit.assert_not_awaited()


def test_work_image_excludes_evidence_reasons_and_actor_ids():
    changed = replace(SUBMITTED_JOB, evidence="evidence", owner_citizen_id=6, worker_discord_user_id=100,
                      dispute_reason="dispute", close_reason="settlement", terms="terms", request_key="other")
    assert Listing.company(changed) == Listing.company(SUBMITTED_JOB)
    assert Listing.company(OPEN_JOB).at(OPEN_JOB.deadline).state == "expired"
    assert Listing.company(changed).at(changed.deadline).state == "submitted"


@pytest.mark.parametrize("state,claimed,submitted,expected", [
    ("cancelled", False, False, ("open", "cancelled")),
    ("cancelled", True, False, ("open", "claimed", "cancelled")),
    ("cancelled", True, True, ("open", "claimed", "submitted", "cancelled")),
    ("disputed", True, True, ("open", "claimed", "submitted", "disputed")),
    ("rejected", True, True, ("open", "claimed", "submitted", "rejected")),
    ("expired", True, False, ("open", "claimed", "expired")),
    ("paid", True, True, ("open", "claimed", "submitted", "paid")),
])
def test_steps_do_not_suggest_payment_after_dispute_or_refund(state, claimed, submitted, expected):
    assert _steps(state, claimed, submitted) == expected
