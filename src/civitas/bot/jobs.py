"""Guild-scoped Discord commands for NPC work."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import partial

import discord
from discord import app_commands

from civitas.app.citizens import CitizenshipAccessError
from civitas.app.jobs import JOBS_PAGE_SIZE, JobError, JobErrorReason, JobService
from civitas.domain.jobs import JobCategory, JobClaim, JobClaimStatus, JobTask
from civitas.domain.ledger import LedgerError, LedgerErrorReason

from .controls import Actions, Field, Form
from .graphics import cards_enabled
from .localization import command_description, message
from .responses import send_private_lines as _reply


@asynccontextmanager
async def _job_response(interaction: discord.Interaction) -> AsyncIterator[None]:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        yield
    except CitizenshipAccessError as error:
        await _reply(interaction, message(interaction.locale, f"access.{error.reason.value}"))
    except JobError as error:
        await _reply(interaction, message(interaction.locale, f"jobs.error.{error.reason.value}"))
    except LedgerError as error:
        if error.reason == LedgerErrorReason.INSUFFICIENT_FUNDS:
            key = "jobs.error.treasury_insufficient_funds"
        elif error.reason in (LedgerErrorReason.ECONOMY_READ_ONLY, LedgerErrorReason.IN_CUSTODY):
            key = f"wallet.error.{error.reason.value}"
        else:
            key = "error.temporary"
        await _reply(interaction, message(interaction.locale, key))


def _summary(locale: discord.Locale, task: JobTask, currency_symbol: str, *, card=False) -> str:
    title = discord.utils.escape_markdown(" ".join(task.title.split()))
    if card:
        icons = {"industry": "🏭", "logistics": "📦", "services": "🛠️", "events": "🎪"}
        category = message(locale, f"jobs.category.{task.category.value}")
        return (
            f"{icons[task.category.value]}  **{title}**   ·   #{task.id}\n"
            f"**{task.reward} {currency_symbol}**    ·    {category}    ·    "
            f"{message(locale, 'art.deadline')} {discord.utils.format_dt(task.expires_at, 'R')}\n"
        )
    return message(
        locale,
        "jobs.task.summary",
        id=str(task.id),
        title=title,
        category=message(locale, f"jobs.category.{task.category.value}"),
        reward=f"{task.reward} {currency_symbol}",
        deadline=discord.utils.format_dt(task.expires_at, style="f"),
    )


def _status(locale: discord.Locale, claim: JobClaim) -> str:
    return message(
        locale,
        "jobs.task.status",
        id=str(claim.task_id),
        status=message(locale, f"jobs.status.{claim.status.value.lower()}"),
    )


def _category_choices() -> list[app_commands.Choice[str]]:
    choices = []
    for category in JobCategory:
        key = f"jobs.category.{category.value}"
        name = app_commands.locale_str(message(None, key), key=key)
        choices.append(app_commands.Choice(name=name, value=category.value))
    return choices


async def _reply_page(
    interaction: discord.Interaction, *rows: str, section: str, page: int, count: int, command: str, view: Actions,
) -> None:
    locale = interaction.locale
    if not count:
        key = f"jobs.{section}.empty" if page == 1 else "jobs.page.empty"
        await _reply(interaction, message(locale, key, page=str(page)), view=view)
        return
    title = message(locale, f"jobs.{section}.title")
    lines = [message(locale, "jobs.page.title", title=title, page=str(page)), *rows]
    if count == JOBS_PAGE_SIZE and command and not cards_enabled(interaction):
        lines.append(message(locale, "jobs.page.next", command=command, page=str(page + 1)))
    await _reply(interaction, *lines, view=view, title=message(locale, "art.work_board"), color=0x53BBA2)


def add_job_commands(
    tree: app_commands.CommandTree,
    *,
    guild_scope: discord.Object,
    job_service: JobService,
    currency_symbol: str = "₵",
) -> None:
    jobs = app_commands.Group(name="jobs", description=command_description("jobs"))
    staff = app_commands.Group(name="staff", description=command_description("jobs.staff"))
    jobs.add_command(staff)
    tree.add_command(jobs, guild=guild_scope)

    def task_menu(interaction, tasks, page, *, personal=False):
        view = Actions(interaction)
        view.select("ui.job", (
            (t.id, f"#{t.id} · {t.reward} {currency_symbol} · {t.title}") for t in tasks
        ), list_jobs.callback)
        view.pages(my_tasks if personal else list_jobs.callback, page, len(tasks) == JOBS_PAGE_SIZE)
        if personal:
            view.button("ui.jobs", list_jobs.callback)
        else:
            view.button("ui.mine", my_tasks)
        return view

    async def my_tasks(interaction: discord.Interaction, page: int = 1) -> None:
        async with _job_response(interaction):
            locale = interaction.locale
            items = await job_service.list_my_tasks(interaction.guild_id, interaction.user.id, page=page)
            rows = [
                f"**#{task.id}** · {message(locale, 'jobs.status.' + status.value.lower())} · "
                + discord.utils.escape_markdown(" ".join(task.title.split()))
                for task, status in items
            ]
            await _reply_page(
                interaction, *rows, section="mine", page=page, count=len(items), command="",
                view=task_menu(interaction, [task for task, _ in items], page, personal=True),
            )

    def task_actions(interaction, task_id, record=None, *, available=False):
        view = Actions(interaction)
        if available:
            view.button("ui.claim", partial(claim.callback, task_id=task_id), style=discord.ButtonStyle.success)
        elif record and record.discord_user_id == interaction.user.id and record.status == JobClaimStatus.CLAIMED:
            view.form("ui.submit", submit.callback, task_id, Field("ui.proof", 500, paragraph=True))
        view.button("ui.refresh" if available else "ui.details", partial(list_jobs.callback, task_id=task_id))
        view.button("ui.mine", my_tasks)
        view.button("ui.jobs", list_jobs.callback)
        return view

    @jobs.command(name="list", description=command_description("jobs.list"))
    @app_commands.describe(task_id=command_description("jobs.task_id"), page=command_description("jobs.page"))
    async def list_jobs(
        interaction: discord.Interaction, task_id: app_commands.Range[int, 1] | None = None,
        page: app_commands.Range[int, 1] | None = None,
    ) -> None:
        locale = interaction.locale
        async with _job_response(interaction):
            if task_id is None:
                page_number = 1 if page is None else page
                tasks = await job_service.list_tasks(interaction.guild_id, interaction.user.id, page=page_number)
                await _reply_page(
                    interaction, *(_summary(locale, task, currency_symbol, card=cards_enabled(interaction)) for task in tasks),
                    message(locale, "jobs.list.details"),
                    section="list", page=page_number, count=len(tasks), command="/jobs list",
                    view=task_menu(interaction, tasks, page_number),
                )
                return
            if page is not None:
                await _reply(interaction, message(locale, "jobs.page.list_only"))
                return

            detail = await job_service.get_task_details(
                interaction.guild_id, interaction.user.id, task_id
            )
            parts = [
                _summary(locale, detail.task, currency_symbol, card=cards_enabled(interaction)),
                discord.utils.escape_markdown(detail.task.requirements),
            ]
            if detail.claim is not None and detail.claim.discord_user_id == interaction.user.id:
                parts.append(_status(locale, detail.claim))
                if detail.claim.review_reason:
                    parts.append(message(
                        locale,
                        "jobs.task.reason",
                        reason=discord.utils.escape_markdown(detail.claim.review_reason),
                    ))
            elif not detail.available:
                parts.append(message(locale, "ui.unavailable"))
            if detail.claim and detail.claim.discord_user_id == interaction.user.id and cards_enabled(interaction):
                complete = detail.claim.status in (JobClaimStatus.PAID, JobClaimStatus.REJECTED)
                stages = ("claimed", "submitted", "rejected" if detail.claim.status == JobClaimStatus.REJECTED else "paid")
                progress = 3 if complete else 2 if detail.claim.status == JobClaimStatus.SUBMITTED else 1
                parts.append("  →  ".join(
                    ("🔴 " if stage == "rejected" else "🟢 " if i < progress else "⚪ ")
                    + message(locale, f"art.{stage}") for i, stage in enumerate(stages)
                ))
            await _reply(interaction, *parts, title=message(locale, "ui.jobs"), color=0x53BBA2,
                         view=task_actions(interaction, task_id, detail.claim, available=detail.available))

    @jobs.command(name="claim", description=command_description("jobs.claim"))
    @app_commands.describe(task_id=command_description("jobs.task_id"))
    async def claim(interaction: discord.Interaction, task_id: app_commands.Range[int, 1]) -> None:
        async with _job_response(interaction):
            record = await job_service.claim(interaction.guild_id, interaction.user.id, task_id)
            locale = interaction.locale
            parts = [_status(locale, record)]
            if record.status == JobClaimStatus.CLAIMED:
                parts.append(message(locale, "jobs.claim.instructions", id=str(record.task_id)))
            await _reply(interaction, *parts, view=task_actions(interaction, task_id, record))

    @jobs.command(name="submit", description=command_description("jobs.submit"))
    @app_commands.describe(
        task_id=command_description("jobs.task_id"),
        proof=command_description("jobs.proof"),
    )
    async def submit(
        interaction: discord.Interaction,
        task_id: app_commands.Range[int, 1],
        proof: app_commands.Range[str, 1, 500],
    ) -> None:
        async with _job_response(interaction):
            record = await job_service.submit(interaction.guild_id, interaction.user.id, task_id, proof)
            await _reply(interaction, _status(interaction.locale, record), view=task_actions(interaction, task_id, record))

    async def choose_category(click):
        view = Actions(click)
        categories = tuple(JobCategory)

        async def selected(pick, number):
            category = categories[number]
            title = message(pick.locale, f"jobs.category.{category.value}")

            async def create(submission, name, requirements, reward, hours):
                await publish.callback(submission, category.value, name, requirements, reward, hours)

            await pick.response.send_modal(Form(pick, title, (
                Field("ui.title", 80), Field("ui.terms", 500, paragraph=True),
                Field("ui.reward", 10, number=True), Field("ui.hours", 8, number=True),
            ), create))

        view.select("ui.category", (
            (i, message(click.locale, f"jobs.category.{category.value}")) for i, category in enumerate(categories)
        ), selected)
        await click.response.send_message(message(click.locale, "ui.category"), view=view, ephemeral=True)

    @staff.command(name="publish", description=command_description("jobs.staff.publish"))
    @app_commands.choices(category=_category_choices())
    @app_commands.describe(
        category=command_description("jobs.category"),
        title=command_description("jobs.title"),
        requirements=command_description("jobs.instructions"),
        reward=command_description("jobs.reward"),
        hours=command_description("jobs.hours"),
    )
    async def publish(
        interaction: discord.Interaction,
        category: str,
        title: app_commands.Range[str, 1, 80],
        requirements: app_commands.Range[str, 1, 500],
        reward: app_commands.Range[int, 1],
        hours: app_commands.Range[int, 1],
    ) -> None:
        async with _job_response(interaction):
            try:
                expires_at = datetime.now(UTC) + timedelta(hours=hours)
            except OverflowError:
                raise JobError(JobErrorReason.INVALID_DEADLINE) from None
            task = await job_service.publish(
                interaction.guild_id,
                interaction.user.id,
                category=JobCategory(category),
                title=title,
                requirements=requirements,
                reward=reward,
                expires_at=expires_at,
            )
            view = Actions(interaction)
            view.button("ui.details", partial(list_jobs.callback, task_id=task.id))
            view.button("ui.publish", choose_category)
            await _reply(interaction, message(interaction.locale, "jobs.task.published", id=str(task.id)), view=view)

    @staff.command(name="review", description=command_description("jobs.staff.review"))
    @app_commands.describe(task_id=command_description("jobs.review_task_id"), page=command_description("jobs.page"))
    async def review(
        interaction: discord.Interaction, task_id: app_commands.Range[int, 1] | None = None,
        page: app_commands.Range[int, 1] | None = None,
    ) -> None:
        locale = interaction.locale
        async with _job_response(interaction):
            if task_id is None:
                page_number = 1 if page is None else page
                task_ids = await job_service.list_submitted_task_ids(
                    interaction.guild_id, interaction.user.id, page=page_number,
                )
                view = Actions(interaction)
                view.button("ui.publish", choose_category, style=discord.ButtonStyle.primary)
                view.select("ui.review", ((i, f"#{i}") for i in task_ids), review.callback)
                view.pages(review.callback, page_number, len(task_ids) == JOBS_PAGE_SIZE)
                await _reply_page(
                    interaction, message(locale, "jobs.queue.tasks", ids=", ".join(map(str, task_ids))),
                    section="queue", page=page_number, count=len(task_ids), command="/jobs staff review", view=view,
                )
                return
            if page is not None:
                await _reply(interaction, message(locale, "jobs.page.list_only"))
                return

            detail = await job_service.get_review(interaction.guild_id, interaction.user.id, task_id)
            claim = detail.claim
            if claim is None:
                raise JobError(JobErrorReason.CLAIM_NOT_FOUND)
            view = Actions(interaction)
            if claim.status == JobClaimStatus.SUBMITTED and claim.discord_user_id != interaction.user.id:
                view.form("ui.pay", approve.callback, task_id, Field("ui.reason"), style=discord.ButtonStyle.success)
                view.form("ui.reject", reject.callback, task_id, Field("ui.reason"), style=discord.ButtonStyle.danger)
            view.button("ui.queue", review.callback)
            proof = message(locale, "jobs.review.no_proof")
            if claim.evidence:
                proof = message(locale, "jobs.review.proof", proof=discord.utils.escape_markdown(claim.evidence))
            await _reply(
                interaction,
                _summary(locale, detail.task, currency_symbol, card=cards_enabled(interaction)),
                discord.utils.escape_markdown(detail.task.requirements),
                _status(locale, claim),
                message(locale, "jobs.review.claimant", claimant=f"<@{claim.discord_user_id}>"),
                proof, view=view,
            )

    @staff.command(name="approve", description=command_description("jobs.staff.approve"))
    @app_commands.describe(
        task_id=command_description("jobs.review_task_id"),
        reason=command_description("jobs.reason"),
    )
    async def approve(
        interaction: discord.Interaction,
        task_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _job_response(interaction):
            record = await job_service.review(
                interaction.guild_id, interaction.user.id, task_id, approve=True, reason=reason
            )
            view = Actions(interaction)
            view.button("ui.queue", review.callback)
            await _reply(interaction, _status(interaction.locale, record), view=view)

    @staff.command(name="reject", description=command_description("jobs.staff.reject"))
    @app_commands.describe(
        task_id=command_description("jobs.review_task_id"),
        reason=command_description("jobs.reason"),
    )
    async def reject(
        interaction: discord.Interaction,
        task_id: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _job_response(interaction):
            record = await job_service.review(
                interaction.guild_id, interaction.user.id, task_id, approve=False, reason=reason
            )
            view = Actions(interaction)
            view.button("ui.queue", review.callback)
            await _reply(interaction, _status(interaction.locale, record), view=view)
