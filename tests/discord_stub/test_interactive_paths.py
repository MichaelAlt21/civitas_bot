"""Exercise real discord.py controls and modals without connecting to Discord."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord import app_commands

from civitas.app.court import CourtService
from civitas.app.court_appeals import AppealActions, CourtAppealService
from civitas.app.court_cases import AppealStatus, CourtCaseService, MeritsOutcome
from civitas.app.government import Ballot, Campaign, CampaignBoard, GovernmentService
from civitas.app.jobs import JobService
from civitas.app.law import LawService
from civitas.app.market import MarketService
from civitas.app.private_jobs import PrivateJobService
from civitas.bot.appeals import add_appeal_commands
from civitas.bot.court import add_court_commands
from civitas.bot.government import add_government_commands
from civitas.bot.guide import CommandGuide
from civitas.bot.jobs import add_job_commands
from civitas.bot.law import add_law_commands
from civitas.bot.market import add_market_commands
from civitas.bot.private_jobs import add_private_job_commands
from civitas.domain.government import ElectionStatus
from civitas.domain.jobs import JobClaimStatus, JobDetail

import test_court_appeal_commands as appeals
import test_court_case_commands as court
import test_government_commands as elections
import test_job_commands as jobs
import test_market_commands as market
import test_private_job_commands as work


pytestmark = pytest.mark.asyncio
GUILD = discord.Object(id=101)
USER = jobs.WORKER_ID


def click(user=USER, locale=discord.Locale.russian):
    return SimpleNamespace(
        id=12345, guild_id=GUILD.id, user=SimpleNamespace(id=user), locale=locale, created_at=jobs.NOW,
        type=discord.InteractionType.component,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock(),
    )


def view(request):
    reply = request.followup.send.await_args
    assert reply.kwargs["ephemeral"] and reply.kwargs["allowed_mentions"].to_dict() == {"parse": []}
    result = reply.kwargs["view"]
    assert result.to_components()
    return result


def button(panel, label):
    return next(item for item in panel.children if isinstance(item, discord.ui.Button) and item.label == label)


async def pick(panel, identifier, user=USER):
    item = next(child for child in panel.children if isinstance(child, discord.ui.Select))
    item._values = [str(identifier)]
    request = click(user)
    assert await panel.interaction_check(request)
    await item.callback(request)
    return request


async def form(panel, label, user=USER):
    request = click(user)
    assert await panel.interaction_check(request)
    await button(panel, label).callback(request)
    modal = request.response.send_modal.await_args.args[0]
    assert len(modal.title) <= 45 and modal.to_components()
    assert all(len(child.text) <= 45 for child in modal.children)
    assert not await modal.interaction_check(click(user + 1))
    return modal


async def submit(modal, *values, user=USER):
    request = click(user)
    assert await modal.interaction_check(request)
    for child, value in zip(modal.children, values, strict=True):
        child.component._value = value
    await modal.on_submit(request)
    return request


@pytest.fixture
def tree():
    return app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))


async def test_guide_to_npc_claim_submission_and_private_history(tree):
    service = Mock(spec=JobService)
    add_job_commands(tree, guild_scope=GUILD, job_service=service)
    commands = [c for c in tree.walk_commands(guild=GUILD) if isinstance(c, app_commands.Command)]
    guide = CommandGuide(commands, {}, discord.Locale.russian, set())
    guide.section = "jobs"
    guide.render()
    service.list_tasks.return_value = (jobs.TASK,)
    service.get_task_details.return_value = JobDetail(jobs.TASK, None, available=True)
    service.claim.return_value = jobs.CLAIM
    service.submit.return_value = replace(jobs.CLAIM, status=JobClaimStatus.SUBMITTED)
    service.list_my_tasks.return_value = ((jobs.TASK, JobClaimStatus.SUBMITTED),)
    listing = click()
    await button(guide, "Задания NPC").callback(listing)
    panel = view(listing)
    assert not await panel.interaction_check(click(USER + 1))
    forged = await pick(panel, 999)
    assert forged.response.send_message.await_args.kwargs["ephemeral"]
    service.get_task_details.assert_not_awaited()
    detail = await pick(panel, jobs.TASK_ID)
    claimed = click()
    await button(view(detail), "Взять задание").callback(claimed)
    service.claim.assert_awaited_once_with(GUILD.id, USER, jobs.TASK_ID)
    sent = await submit(await form(view(claimed), "Сдать работу"), "Private result")
    service.submit.assert_awaited_once_with(GUILD.id, USER, jobs.TASK_ID, "Private result")
    history = click()
    await button(view(sent), "Мои задания NPC").callback(history)
    assert "ожидает проверки" in history.followup.send.await_args.args[0]
    assert "Private result" not in history.followup.send.await_args.args[0]
    service.list_my_tasks.assert_awaited_once_with(GUILD.id, USER, page=1)


async def test_staff_reason_form_and_page_navigation(tree):
    service = Mock(spec=JobService)
    add_job_commands(tree, guild_scope=GUILD, job_service=service)
    staff = tree.get_command("jobs", guild=GUILD).get_command("staff")
    service.list_submitted_task_ids.side_effect = [tuple(range(1, 11)), (42,)]
    service.get_review.return_value = JobDetail(jobs.TASK, replace(jobs.CLAIM, status=JobClaimStatus.SUBMITTED))
    service.review.return_value = replace(jobs.CLAIM, status=JobClaimStatus.PAID)
    first, second = click(999), click(999)
    await staff.get_command("review").callback(first)
    await button(view(first), "Далее").callback(second)
    service.list_submitted_task_ids.assert_awaited_with(GUILD.id, 999, page=2)
    detail = await pick(view(second), 42, 999)
    modal = await form(view(detail), "Принять и оплатить", 999)
    service.review.assert_not_awaited()
    await submit(modal, "checked", user=999)
    service.review.assert_awaited_once_with(GUILD.id, 999, 42, approve=True, reason="checked")


async def test_company_job_actions_distinguish_owner_and_worker(tree):
    service = Mock(spec=PrivateJobService)
    service.available_actions = PrivateJobService(
        Mock(), guild_id=GUILD.id, authorize=Mock(), arbiter_user_ids=[work.ARBITER], clock=lambda: work.NOW,
    ).available_actions
    add_private_job_commands(tree, guild_scope=GUILD, private_jobs_service=service)
    group = tree.get_command("work", guild=GUILD)
    service.list_my_jobs.return_value = (work.SUBMITTED_JOB,)
    service.job_access.side_effect = [(work.SUBMITTED_JOB, 2), (work.SUBMITTED_JOB, 1)]
    for user in (work.WORKER, work.OWNER):
        listing = click(user)
        await group.get_command("mine").callback(listing)
        detail = await pick(view(listing), work.SUBMITTED_JOB.id, user)
        labels = [item.label for item in view(detail).children]
        assert ("Принять и оплатить" in labels) == (user == work.OWNER)
        assert "Открыть спор" in labels


@pytest.mark.parametrize("job,label,method,status", [
    (work.OPEN_JOB, "Отменить задание", "cancel_job", work.PrivateJobStatus.CANCELLED),
    (work.CLAIMED_JOB, "Отменить задание", "cancel_job", work.PrivateJobStatus.CANCELLED),
    (work.SUBMITTED_JOB, "Открыть спор", "dispute_job", work.PrivateJobStatus.DISPUTED),
])
async def test_arbiter_overdue_card_at_deadline(tree, job, label, method, status):
    service = Mock(spec=PrivateJobService)
    service.available_actions = PrivateJobService(
        Mock(), guild_id=GUILD.id, authorize=Mock(), arbiter_user_ids=[work.ARBITER], clock=lambda: job.deadline,
    ).available_actions
    add_private_job_commands(tree, guild_scope=GUILD, private_jobs_service=service)
    service.job_access.return_value = (job, 3)
    operation = getattr(service, method)
    operation.return_value = replace(job, status=status)
    request = click(work.ARBITER)
    await tree.get_command("work", guild=GUILD).get_command("list").callback(request, job.id)
    panel = view(request)
    assert [item.label for item in panel.children] == [
        label, "Карточка задания", "Мои задания компаний", "Задания компаний",
    ]
    modal = await form(panel, label, work.ARBITER)
    operation.assert_not_awaited()
    view(await submit(modal, "Deadline", user=work.ARBITER))
    operation.assert_awaited_once_with(GUILD.id, work.ARBITER, job.id, reason="Deadline")
    assert not service.available_actions(work.OPEN_JOB, work.OUTSIDER, 4)
    assert service.available_actions(work.CLAIMED_JOB, work.WORKER, 2) == {"cancel"}


@pytest.mark.parametrize("label,settle", [
    ("Открыть спор", None), ("Разрешить спор расчётом", True), ("Разрешить спор возвратом", False),
])
async def test_market_dispute_card_submits_reason(tree, label, settle):
    service = Mock(spec=MarketService)
    service.is_arbiter.side_effect = lambda uid: uid == market.ARBITER_ID
    add_market_commands(tree, guild_scope=GUILD, market_service=service, currency_symbol="CP")
    disputed = replace(market.ORDER, status=market.OrderStatus.DISPUTED)
    if settle is None:
        actor = market.BUYER_ID
        service.order_access.return_value = (market.ORDER, market.ORDER.buyer_citizen_id)
        service.dispute_order.return_value = disputed
    else:
        actor = market.ARBITER_ID
        service.order_access.return_value = (disputed, 4)
        service.resolve_order.return_value = replace(
            disputed, status=market.OrderStatus.COMPLETED if settle else market.OrderStatus.REFUNDED,
        )
    service.list_orders.return_value = (service.order_access.return_value[0],)
    listing = click(actor)
    await tree.get_command("market", guild=GUILD).get_command("order").callback(listing)
    if settle is None:
        assert "Очередь споров" not in {getattr(item, "label", "") for item in view(listing).children}
    else:
        queue = click(actor)
        await button(view(listing), "Очередь споров").callback(queue)
        service.list_orders.assert_awaited_with(GUILD.id, actor, page=1, disputes_only=True)
        listing = queue
    request = await pick(view(listing), market.ORDER.id, actor)
    modal = await form(view(request), label, actor)
    service.dispute_order.assert_not_awaited()
    service.resolve_order.assert_not_awaited()
    view(await submit(modal, "Reason", user=actor))
    if settle is None:
        service.dispute_order.assert_awaited_once_with(GUILD.id, actor, market.ORDER.id, reason="Reason")
        service.resolve_order.assert_not_awaited()
    else:
        service.resolve_order.assert_awaited_once_with(GUILD.id, actor, market.ORDER.id, settle=settle, reason="Reason")
        service.dispute_order.assert_not_awaited()


async def test_public_election_dropdown_reloads_result_privately_for_reader(tree):
    service = Mock(spec=GovernmentService)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    service.list_results.return_value = (elections.CERTIFIED,)
    service.get_public_result.return_value = elections.CERTIFIED
    service.is_commissioner.return_value = False
    public = click()
    public.type = discord.InteractionType.application_command
    await tree.get_command("election", guild=GUILD).get_command("results").callback(public)
    reply = public.followup.send.await_args
    assert not reply.kwargs["ephemeral"]
    detail = await pick(reply.kwargs["view"], elections.OPEN.id, 111)
    assert detail.followup.send.await_args.kwargs["ephemeral"]
    assert {item.label for item in view(detail).children} == {"Состав власти", "Итоги выборов", "Выдвижение"}
    assert not await view(detail).interaction_check(click(112))
    service.get_public_result.assert_awaited_once_with(GUILD.id, 111, elections.OPEN.id)
    service.get_election.assert_not_awaited()


async def test_nomination_and_ballot_from_results(tree):
    service = Mock(spec=GovernmentService)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    service.list_results.return_value = ()
    office = elections.OPEN.office
    board = CampaignBoard(office, 0, 1, (), False)
    service.campaigns.return_value = board
    listing = click()
    await tree.get_command("election", guild=GUILD).get_command("results").callback(listing)
    selection = click()
    await button(view(listing), "Выдвижение").callback(selection)
    page = click()
    await button(selection.response.send_message.await_args.kwargs["view"], "Президент").callback(page)
    service.campaigns.assert_awaited_once_with(GUILD.id, USER, office)
    preview = await submit(await form(view(page), "Выдвинуться"), "New park")
    service.change_campaign.assert_not_awaited()
    await button(preview.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(click())
    service.change_campaign.assert_awaited_once_with(GUILD.id, USER, board, "New park")
    service.ballots.return_value = (Ballot(1, office, 1, 4, elections.OPEN.closes_at, (USER,),
                                           elections.SOURCE, (Campaign(1, USER, "New park"),)),)
    vote = click()
    await button(view(listing), "Текущие выборы").callback(vote)
    assert button(view(vote), "Голосовать").url == elections.SOURCE
    assert "New park" in vote.followup.send.await_args.args[0]


async def test_guided_tally_and_link_require_confirmation(tree):
    service = Mock(spec=GovernmentService)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    group = tree.get_command("election", guild=GUILD).get_command("commission")
    now = datetime.now(UTC)
    record = replace(elections.OPEN, opens_at=now - timedelta(hours=1), closes_at=now + timedelta(hours=1))
    service.get_election.return_value = record
    service.publish_ballot.return_value = replace(record, ballot_url=elections.SOURCE)
    detail = click()
    await group.get_command("inspect").callback(detail, record.id)
    setup = click()
    await button(view(detail), "Подготовить EasyPoll").callback(setup)
    assert "Воздерживаюсь" in setup.followup.send.await_args.args[0]
    assert "Внести протокол" not in {c.label for c in view(detail).children}
    link = await submit(await form(view(detail), "Прикрепить опрос"), elections.SOURCE)
    service.publish_ballot.assert_not_awaited()
    attached = click()
    await button(link.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(attached)
    service.publish_ballot.assert_awaited_once_with(GUILD.id, USER, record.id, elections.SOURCE)
    assert "По кандидатам" not in {c.label for c in view(attached).children}
    service.get_election.return_value = replace(record, closes_at=now - timedelta(minutes=1),
                                                ballot_url=elections.SOURCE)
    closed = click()
    await group.get_command("inspect").callback(closed, record.id)
    form_start = await form(view(closed), "По кандидатам")
    assert form_start.children[0].component.default == elections.SOURCE
    step = await submit(form_start, elections.SOURCE, "2", "audit")
    panel = step.response.send_message.await_args.kwargs["view"]
    invalid = await submit(await form(panel, "Ввести голоса"), "2", "1")
    assert "Число голосов" in invalid.response.send_message.await_args.args[0]
    preview = await submit(await form(panel, "Ввести голоса"), "1", "0")
    assert "Воздержались 1" in preview.response.send_message.await_args.args[0]
    service.record_protocol.assert_not_awaited()
    service.record_protocol.return_value = replace(record, protocol=elections.PROTOCOL,
                                                    status=ElectionStatus.PENDING_CERTIFICATION)
    await button(preview.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(click())
    service.record_protocol.assert_awaited_once_with(
        GUILD.id, USER, record.id, source_url=elections.SOURCE, participants=2,
        tallies={1202: 1, 1203: 0}, reason="audit",
    )


async def test_commission_protocol_prefill_and_validation(tree):
    service = Mock(spec=GovernmentService)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    group = tree.get_command("election", guild=GUILD).get_command("commission")
    service.list_unfinished_elections.return_value = (elections.OPEN,)
    service.get_election.return_value = elections.OPEN
    service.record_protocol.return_value = replace(
        elections.OPEN, protocol=elections.PROTOCOL, status=ElectionStatus.PENDING_CERTIFICATION,
    )
    listing = click()
    await group.get_command("active").callback(listing)
    detail = await pick(view(listing), elections.OPEN.id)
    modal = await form(view(detail), "Внести протокол")
    assert modal.children[2].component.default == "1202=, 1203="
    invalid = await submit(modal, elections.SOURCE, "-1", "1202=2, 1203=0", "audit")
    assert invalid.response.send_message.await_args.kwargs["ephemeral"]
    service.record_protocol.assert_not_awaited()
    result = await submit(await form(view(detail), "Внести протокол"), elections.SOURCE, "2", "1202=2, 1203=0", "audit")
    service.record_protocol.assert_awaited_once_with(
        GUILD.id, USER, elections.OPEN.id, source_url=elections.SOURCE, participants=2,
        tallies={1202: 2, 1203: 0}, reason="audit",
    )
    assert "Заверить итог" not in {c.label for c in view(result).children}
    service.get_election.return_value = service.record_protocol.return_value
    service.independent_review.return_value = frozenset({"certify"})
    independent = click(USER + 100)
    await group.get_command("inspect").callback(independent, elections.OPEN.id)
    assert button(view(independent), "Заверить итог")
    service.certify_election.assert_not_awaited()


async def test_court_role_visibility_and_sanction_form(tree):
    service = Mock(spec=CourtCaseService)
    add_court_commands(tree, guild_scope=GUILD, service=Mock(spec=CourtService), case_service=service)
    cases = tree.get_command("court", guild=GUILD).get_command("case")
    service.list_cases.return_value = (court.summary(),)
    service.case_access.side_effect = [(court.summary(), False, False), (court.record(), True, True),
                                       (court.record(), True, True)]
    request = click()
    await cases.get_command("list").callback(request)
    ordinary = await pick(view(request), court.CASE_ID)
    assert "Private facts" not in ordinary.followup.send.await_args.args[0]
    assert all(item.label != "Назначить заседание" for item in view(ordinary).children)
    judge = await pick(view(request), court.CASE_ID)
    draft = await submit(await form(view(judge), "Признать виновным"), "grounds", "Art. 1")
    panel = draft.response.send_message.await_args.kwargs["view"]
    invalid = await submit(await form(panel, "Штраф · 10–100"), "9", "10", "50")
    assert invalid.response.send_message.await_args.kwargs["ephemeral"]
    service.decide_merits.assert_not_awaited()
    service.decide_merits.return_value = court.MeritsDecision(
        1, court.CASE_ID, court.CaseKind.CRIMINAL, 18, MeritsOutcome.GUILTY, "grounds", 4, court.HEARING,
    )
    fine = await submit(await form(panel, "Штраф · 10–100"), "20", "10", "50")
    both = await submit(await form(fine.response.send_message.await_args.kwargs["view"], "Заключение · 1–24 ч"), "3", "1", "4")
    prompt = click()
    await button(both.response.send_message.await_args.kwargs["view"], "Проверить приговор").callback(prompt)
    service.decide_merits.assert_not_awaited()
    await button(prompt.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(click())
    payload = service.decide_merits.await_args.kwargs
    assert payload["outcome"] == MeritsOutcome.GUILTY
    assert payload["sentence"].fine.value == 20 and payload["sentence"].custody.value == 3


async def test_hearing_slots_are_future_and_confirmed():
    from civitas.bot.hearing import hearing_picker

    request = click()
    request.created_at = datetime(2026, 12, 16, 16, 30, tzinfo=UTC)
    schedule = AsyncMock()
    await hearing_picker(request, case_id=41, schedule=schedule)
    panel = request.response.send_message.await_args.kwargs["view"]
    options = panel.children[0].options
    assert options[0].label == "16.12 · 20:00"
    assert all(int(item.value) > request.created_at.timestamp() for item in options)
    review = await pick(panel, options[0].value)
    schedule.assert_not_awaited()
    confirm = click()
    await button(review.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(confirm)
    schedule.assert_awaited_once_with(confirm, case_id=41, hearing_at="2026-12-16T20:00:00+03:00")


async def test_challenge_and_appeal_require_explicit_action(tree):
    laws = Mock(spec=LawService)
    service = Mock(spec=CourtCaseService)
    appeal = Mock(spec=CourtAppealService)
    add_law_commands(tree, guild_scope=GUILD, service=laws)
    add_court_commands(tree, guild_scope=GUILD, service=Mock(spec=CourtService), case_service=service)
    add_appeal_commands(tree, guild_scope=GUILD, service=appeal)
    law = SimpleNamespace(id=18, code="L", title="Law", confirmed_at=court.NOW, effective_at=court.NOW,
                          source_url=elections.SOURCE, correction_case_id=None, text="Long law " * 500)
    laws.list_effective.return_value = (law,)
    laws.revision.return_value = law
    service.file_challenge.return_value = court.record()
    listing = click()
    await tree.get_command("law", guild=GUILD).get_command("list").callback(listing)
    revision = await pick(view(listing), 18)
    revision.followup.send.assert_awaited_once()
    panel = view(revision)
    assert button(panel, "1 / 3").disabled
    next_page = click()
    next_page.message = SimpleNamespace(flags=discord.MessageFlags(ephemeral=True))
    await next(item for item in panel.children if str(getattr(item, "emoji", "")) == "▶️").callback(next_page)
    next_page.followup.send.assert_not_awaited()
    assert button(panel, "2 / 3").disabled
    assert "Long law" in next_page.edit_original_response.await_args.kwargs["content"]
    await submit(await form(view(revision), "Оспорить закон"), "My rights")
    service.file_challenge.assert_awaited_once_with(
        GUILD.id, USER, law_revision_id=18, statement="My rights", idempotency_key="12345",
    )
    service.decision.return_value = replace(court.verdict(), decided_at=datetime.now(UTC))
    service.case_access.return_value = (court.record(), True, False)
    decision = click()
    service.correction_code.return_value = "CIV-01"
    await tree.get_command("court", guild=GUILD).get_command("case").get_command("decision").callback(decision, 41)
    correction = await form(view(decision), "Зарегистрировать исправление")
    assert correction.bound == {"code": "CIV-01", "correction_case_id": 41}
    assert [param.name for param, _ in correction.fields] == ["title", "text", "source_url", "effective_at"]
    laws.register.assert_not_awaited()
    prompt = click()
    await button(view(decision), "Подать апелляцию").callback(prompt)
    appeal.file.assert_not_awaited()
    appeal.is_commissioner.return_value = False
    appeal.actions.return_value = AppealActions()
    appeal.file.return_value = appeals.appeal_record()
    confirmation = prompt.response.send_message.await_args.kwargs["view"]
    sent = click()
    await button(confirmation, "Подтвердить").callback(sent)
    await button(confirmation, "Подтвердить").callback(click())
    appeal.file.assert_awaited_once_with(GUILD.id, USER, 41)
    assert [item.label for item in view(sent).children] == ["Обновить", "Решение"]

    service.case_access.return_value = (replace(court.summary(), appeal_status=AppealStatus.OVERTURNED), False, False)
    service.correction_code.return_value = None
    cancelled = click()
    await tree.get_command("court", guild=GUILD).get_command("case").get_command("decision").callback(cancelled, 41)
    assert "Отменено по апелляции" in cancelled.followup.send.await_args.args[0]
    assert "Статус апелляции" in {item.label for item in view(cancelled).children}
    assert "Подать апелляцию" not in {item.label for item in view(cancelled).children}

    service.case_access.return_value = (court.record(), True, False)
    service.decision.return_value = replace(court.verdict(), decided_at=datetime.now(UTC) - timedelta(days=2))
    expired = click()
    await tree.get_command("court", guild=GUILD).get_command("case").get_command("decision").callback(expired, 41)
    assert "Срок подачи апелляции истёк" in expired.followup.send.await_args.args[0]
    assert "Подать апелляцию" not in {item.label for item in view(expired).children}


async def test_english_staff_picker_opens_publication_form_even_with_empty_queue(tree):
    service = Mock(spec=JobService)
    add_job_commands(tree, guild_scope=GUILD, job_service=service)
    service.list_submitted_task_ids.return_value = ()
    service.publish.return_value = jobs.TASK
    staff = tree.get_command("jobs", guild=GUILD).get_command("staff")
    listing = click(locale=discord.Locale.american_english)
    await staff.get_command("review").callback(listing)
    category = click(locale=discord.Locale.american_english)
    await button(view(listing), "Publish NPC job").callback(category)
    picker = category.response.send_message.await_args.kwargs["view"].children[0]
    picker._values = [next(option.value for option in picker.options if option.label == "Logistics")]
    selected = click(locale=discord.Locale.american_english)
    await picker.callback(selected)
    modal = selected.response.send_modal.await_args.args[0]
    assert modal.title == "Logistics"
    await submit(modal, "Move supplies", "Send a receipt", "30", "24")
    assert service.publish.await_args.kwargs["category"] == jobs.JobCategory.LOGISTICS
    assert service.publish.await_args.kwargs["reward"] == 30


async def test_candidate_picker_previews_without_opening_or_pinging(tree):
    service = Mock(spec=GovernmentService)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    service.list_unfinished_elections.return_value = ()
    service.open_election.return_value = elections.OPEN
    listing = click()
    staff = tree.get_command("election", guild=GUILD).get_command("commission")
    await staff.get_command("active").callback(listing)
    choice = click()
    await button(view(listing), "Выборы президента").callback(choice)
    members = choice.response.send_message.await_args.kwargs["view"].children[0]
    members._values = [SimpleNamespace(id=i) for i in (1202, 1203)]
    preview = click()
    await members.callback(preview)
    service.open_election.assert_not_awaited()
    payload = preview.response.send_message.await_args
    assert "<@1202>" in payload.args[0] and payload.kwargs["allowed_mentions"].to_dict() == {"parse": []}
    await submit(await form(payload.kwargs["view"], "Открыть выборы"), "Season 1")
    kwargs = service.open_election.await_args.kwargs
    assert kwargs["candidate_user_ids"] == (1202, 1203)
    assert kwargs["office"] == elections.OfficeKind.PRESIDENT


async def test_recusal_and_independent_signature_require_confirmation(tree):
    service = Mock(spec=CourtCaseService)
    add_court_commands(tree, guild_scope=GUILD, service=Mock(spec=CourtService), case_service=service)
    cases = tree.get_command("court", guild=GUILD).get_command("case")
    service.case_access.return_value = (court.record(), True, True)
    service.recusal_options.return_value = ("JUDGE",)
    detail = click()
    await cases.get_command("show").callback(detail, court.CASE_ID)
    prompt = click()
    await button(view(detail), "Самоотвод судьи").callback(prompt)
    service.recuse.assert_not_awaited()
    await button(prompt.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(click())
    service.recuse.assert_awaited_once_with(GUILD.id, USER, court.CASE_ID, role="JUDGE")

    service.substitute_details.return_value = (court.CASE_ID, 555, 1)
    service.can_sign_substitute.return_value = True
    service.approve_case_substitute.return_value = True
    proposal = click()
    role = app_commands.Choice(name="State", value="PROSECUTOR")
    await cases.get_command("substitute").callback(proposal, 77, role)
    preview = click()
    await button(view(proposal), "Подписать предложение").callback(preview)
    service.approve_case_substitute.assert_not_awaited()
    await button(preview.response.send_message.await_args.kwargs["view"], "Подтвердить").callback(click())
    service.approve_case_substitute.assert_awaited_once_with(GUILD.id, USER, 77, role="PROSECUTOR")
    service.can_sign_substitute.return_value = False
    await cases.get_command("substitute").callback(proposal, 77, role)
    assert "Подписать предложение" not in {i.label for i in view(proposal).children}


async def test_appeal_review_checks_second_commissioner_and_binds_round(tree):
    service = Mock(spec=CourtAppealService)
    add_court_commands(tree, guild_scope=GUILD, service=Mock(spec=CourtService))
    add_appeal_commands(tree, guild_scope=GUILD, service=service)
    group = tree.get_command("court", guild=GUILD).get_command("appeal")
    service.is_commissioner.return_value = True
    service.show.return_value = replace(appeals.appeal_record(), round_number=2)
    service.actions.side_effect = [AppealActions(manage=True, record=True), AppealActions(manage=True, review=True),
                                   AppealActions()]
    service.review_tally.return_value = appeals.AppealTally(1, 41, 2, 12, 7, 5, appeals.CLOSES)
    service.confirm.return_value = replace(service.show.return_value, resolved_at=appeals.CLOSES)
    card, review = click(), click()
    await group.get_command("show").callback(card, 41)
    preview = await submit(await form(view(card), "Внести протокол"), "7", "5")
    assert "Раунд 2" in preview.response.send_message.await_args.args[0]
    service.record.assert_not_awaited()
    assert "Сверить протокол" not in {i.label for i in view(card).children}
    await group.get_command("show").callback(card, 41)
    assert "Внести протокол" not in {i.label for i in view(card).children}
    await button(view(card), "Сверить протокол").callback(review)
    service.review_tally.assert_awaited_once_with(GUILD.id, USER, 41)
    assert "Раунд 2" in review.followup.send.await_args.args[0]
    service.confirm.assert_not_awaited()
    await button(view(review), "Заверить итог").callback(click())
    service.confirm.assert_awaited_once_with(GUILD.id, USER, 41, round_number=2)


@pytest.mark.parametrize("cancelled", [False, True])
async def test_commission_reopens_the_correct_election_attempt(tree, cancelled):
    service = Mock(spec=GovernmentService)
    add_government_commands(tree, guild_scope=GUILD, government_service=service)
    if cancelled:
        cancellation = elections.ElectionCancellation(3, 1, elections.START, "lost", 2, elections.END, "checked")
        source = replace(elections.OPEN, cancellation=cancellation)
    else:
        source = replace(elections.CERTIFIED, status=ElectionStatus.NO_QUORUM)
    service.list_results.return_value = (source,)
    service.get_public_result.return_value = source
    service.is_commissioner.return_value = True
    service.get_election.return_value = source
    service.open_election.return_value = replace(elections.OPEN, id=4)
    listing = click()
    await tree.get_command("election", guild=GUILD).get_command("results").callback(listing)
    info = await pick(view(listing), source.id)
    protocol = click()
    await button(view(info), "Протокол комиссии").callback(protocol)
    select = click()
    await button(view(protocol), "Заменить голосование" if cancelled else "Повторные выборы").callback(select)
    members = select.response.send_message.await_args.kwargs["view"].children[0]
    members._values = [SimpleNamespace(id=1202)]
    preview = click()
    await members.callback(preview)
    modal = await form(preview.response.send_message.await_args.kwargs["view"], "Открыть выборы")
    assert "#3" in modal.title
    await submit(modal, "Follow-up")
    kwargs = service.open_election.await_args.kwargs
    assert kwargs["retry_of_id"] == (None if cancelled else 3)
    assert kwargs["replacement_of_id"] == (3 if cancelled else None)
