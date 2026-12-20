"""Private Discord controls for the shared waterfront and citizen press."""

from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial

import discord
from discord import app_commands

from civitas.app.city import CityError, CityService, Draft, Section
from civitas.app.districts import DistrictError
from civitas.app.treasury import TreasuryService
from civitas.domain.treasury import ContractStatus

from .history import screen
from .capsules import add_capsules
from .chronicle import add_chronicle
from .controls import Actions, Field, Form
from .districts import add_district_commands
from .festivals import add_calendar
from .lighting import lighting
from .localization import command_description, language_for_locale, message
from .press_art import front_page
from .responses import send_private_lines as reply
from .treasury import _treasury_response
from .waterfront import DISTRICTS, district_of, district_stages, waterfront
from .weather import forecast, scenery

PRIMARY = discord.ButtonStyle.primary


def _text(value):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(value))


def _copy(draft, loc):
    heading = message(loc, "paper."+draft.category.value)
    if draft.project:
        heading += "  ·  " + message(loc, "city."+draft.project.value)
    # A Discord text message has a 2,000 UTF-16 unit limit even without embeds.
    body = _text(draft.body)
    parts = []
    while len(body.encode("utf-16-le")) > 4000:
        end = body.rfind(" ", 600, 990)
        end = end if end > 0 else 990
        parts.append(body[:end])
        body = body[end:]
    return heading, f"**{_text(draft.headline)}**", *parts, body


def add_city_commands(tree, *, guild_scope, service: CityService, treasury: TreasuryService | None, symbol):
    group = app_commands.Group(name="city", description=command_description("city"))
    tree.add_command(group, guild=guild_scope)
    contracts = tree.get_command("contracts", guild=guild_scope)
    budget = tree.get_command("treasury", guild=guild_scope)

    @asynccontextmanager
    async def respond(click):
        async with _treasury_response(click):
            try:
                yield
            except CityError as error:
                await reply(click, message(click.locale, "city."+str(error)), view=links(click))
            except DistrictError as error:
                await reply(click, message(click.locale, "district."+str(error)), view=links(click))

    def links(click):
        view = Actions(click)
        view.button("ui.projects", projects.callback)
        view.button("ui.paper", paper.callback)
        return view

    def project_name(loc, key):
        return message(loc, "city."+key.value)

    @group.command(name="projects", description=command_description("city.projects"))
    async def projects(interaction: discord.Interaction):
        await board(interaction, "water")

    @screen
    async def board(interaction, district):
        async with respond(interaction):
            loc = interaction.locale
            city = await service.city(interaction.guild_id, interaction.user.id)
            state = district_stages(((s.project, s.status) for s in city.sites), district)
            title = message(loc, "city."+district)
            scene = await scenery(interaction)
            rows = [title, forecast(loc, scene)+"\n"+message(loc, "city.progress", done=str(state.count("paid")))]
            view = Actions(interaction)

            async def choose(click, index):
                await detail(click, DISTRICTS[district][index])

            options = []
            for i, key in enumerate(DISTRICTS[district]):
                label = project_name(loc, key) + " · " + message(loc, "city."+state[i])
                options.append((i, label))
                rows.append(label)
            view.select("city.select", options, choose)
            if city.senator and budget:
                async def approve(click):
                    await click.response.send_modal(Form(
                        click, message(click.locale, "city.budget"), (Field("ui.reason"),),
                        budget.get_command("approve_budget").callback,
                    ))

                view.button("city.budget", approve)
                view.button("ui.budget", budget.get_command("budget").callback)
            view.button("ui.towers", towers.callback, style=PRIMARY)
            view.button("ui.history_lane", history.callback, style=PRIMARY)
            view.button("ui.paper", paper.callback)
            if not city.senator or not budget:
                view.button("ui.refresh", partial(board, district=district))
            for other in DISTRICTS:
                if other != district:
                    view.button("city."+other, partial(board, district=other), row=3, style=PRIMARY)
            view.button("ui.chronicle", chronicle.callback, row=3)
            view.button("ui.gallery", gallery.callback, row=4)
            view.button("ui.capsules", capsules.callback, row=4)
            view.button("ui.calendar", calendar.callback, row=4)
            await reply(interaction, *rows, title=title, view=view, image_hint=rows[1],
                        draw=partial(waterfront, language_for_locale(loc), state, district, lighting(interaction),
                                     scene=scene))

    @screen
    async def detail(click, key):
        async with respond(click):
            loc = click.locale
            city = await service.city(click.guild_id, click.user.id)
            site = next((s for s in city.sites if s.project == key), None)
            status = site.status.value.lower() if site else "empty"
            rows = [f"**{project_name(loc, key)}** · {message(loc, 'city.'+status)}",
                    message(loc, "city."+key.value+".brief")]
            view = Actions(click)
            if site:
                own = site.contract_id in city.own_contracts
                rows.append(message(loc, "city.contract", id=str(site.contract_id), cost=f"{site.amount} {symbol}"))
                if site.opened:
                    rows.append(message(loc, "city.opened", date=discord.utils.format_dt(site.opened, "f")))
                if contracts and (city.president or city.senator or own):
                    view.button("city.details", partial(contracts.get_command("list").callback,
                                                        contract_id = site.contract_id), style=PRIMARY)
                    if city.senator and not own and site.status != ContractStatus.PAID:
                        view.form("city.stop", contracts.get_command("cancel").callback, site.contract_id,
                                  Field("ui.reason"), style=discord.ButtonStyle.danger)
            else:
                rows.append(message(loc, "city.plan"))
                if city.president and treasury:
                    view.button("city.propose", partial(contractor, key=key), style=PRIMARY)
            view.button("city.write", partial(compose, project=key))
            view.button("ui.projects", partial(board, district=district_of(key)))
            view.button("ui.paper", paper.callback)
            await reply(click, *rows, view=view)

    @screen
    async def contractor(click, *, key):
        async with respond(click):
            view = Actions(click)
            picker = discord.ui.UserSelect(placeholder=message(click.locale, "city.person"), row=0)

            async def choose(selection):
                await proposal_form(selection, key, picker.values[0].id)

            picker.callback = choose
            view.add_item(picker)
            view.button("city.company", partial(proposal_form, key=key, recipient=None))
            await reply(click, project_name(click.locale, key), message(click.locale, "city.choose"), view=view)

    async def proposal_form(click, key, recipient):
        loc = click.locale
        fields = () if recipient else (Field("city.company_id", 18, number=True),)
        fields += (Field("city.terms", 500, paragraph=True, default=message(loc, "city."+key.value+".brief")),
                   Field("city.cost", 9, number=True), Field("city.hours", 5, number=True), Field("ui.reason"))

        async def propose(submission, *values):
            terms, amount, hours, reason = values[-4:]
            async with respond(submission):
                draft = await treasury.propose_contract(
                    submission.guild_id, submission.user.id, project=key, recipient_user_id=recipient,
                    recipient_company_id = None if recipient else values[0], title=project_name(loc, key),
                    terms = terms, amount=amount, deadline=submission.created_at+timedelta(hours=hours),
                    reason = reason, idempotency_key=str(submission.id))
                await reply(submission, message(loc, "city.created", id=str(draft.id)), view=links(submission))

        await click.response.send_modal(Form(click, project_name(loc, key), fields, propose))

    @group.command(name="paper", description=command_description("city.paper"))
    async def paper(interaction: discord.Interaction):
        await edition(interaction)

    @screen
    async def edition(click, *, page=1):
        async with respond(click):
            loc = click.locale
            items, more = await service.page(click.guild_id, click.user.id, page)
            view = Actions(click)
            view.select("paper.pick", ((a.id, f"№ {a.id} · {a.draft.headline}") for a in items),
                        partial(read, page=page),
                        descriptions = {a.id: message(loc, "paper."+a.draft.category.value) for a in items})
            view.pages(edition, page, more)
            view.button("paper.write", compose, style=PRIMARY)
            view.button("ui.projects", projects.callback)
            view.button("ui.refresh", paper.callback)
            title = message(loc, "paper.title")
            hint = message(loc, "paper.info", page=str(page))
            if not items:
                await reply(click, message(loc, "paper.empty"), title=title, view=view)
                return
            await reply(click, hint, *(f"№ {a.id} · {_text(a.draft.headline)}" for a in items),
                        title = title, view=view, draw=partial(front_page, loc, items, page), image_hint=hint)

    @screen
    async def read(click, number, *, page=1):
        async with respond(click):
            article = await service.read(click.guild_id, click.user.id, number)
            await show_article(click, article, page)

    async def show_article(click, article, page):
        loc = click.locale
        view = Actions(click)
        view.button("ui.paper", partial(edition, page=page))
        if article.draft.project:
            view.button("paper.link", partial(detail, key=article.draft.project))
        if service.can_withdraw(click.guild_id, click.user.id, article):
            async def remove(confirm):
                async with respond(confirm):
                    await service.withdraw(confirm.guild_id, confirm.user.id, article.id)
                    await reply(confirm, message(confirm.locale, "paper.withdrawn"), view=links(confirm))

            view.confirm("paper.remove", message(loc, "paper.confirm_remove", id=str(article.id)), remove)
        byline = message(loc, "paper.author", author=f"<@{article.author}>",
                         date = discord.utils.format_dt(article.published_at, "f"))
        await reply(click, byline, *_copy(article.draft, loc), title=f"{message(loc, 'paper.title')} · № {article.id}",
                    view = view)

    @screen
    async def compose(click, *, project=None):
        async with respond(click):
            view = Actions(click)

            async def choose(selection, index):
                await editor(selection, tuple(Section)[index], project)

            view.select("paper.rubric", ((i, message(click.locale, "paper."+section.value))
                                         for i, section in enumerate(Section)), choose)
            title = project_name(click.locale, project) if project else message(click.locale, "paper.title")
            await reply(click, title, message(click.locale, "paper.rubric"), view=view)

    async def editor(click, section, project, previous=None):
        fields = (Field("paper.headline", 80, default=previous.headline if previous else None),
                  Field("paper.body", 1200, paragraph=True, default=previous.body if previous else None))

        async def preview(submission, headline, body):
            async with respond(submission):
                loc = submission.locale
                draft = Draft(section, headline, body, project)
                draft.validate()
                view = Actions(submission)

                async def publish(confirm):
                    async with respond(confirm):
                        article = await service.publish(confirm.guild_id, confirm.user.id, draft, str(submission.id))
                        view.stop()
                        await show_article(confirm, article, 1)

                async def edit(choice):
                    await editor(choice, section, project, draft)

                view.button("paper.publish", publish, style=discord.ButtonStyle.success)
                view.button("paper.edit", edit)
                await reply(submission, message(loc, "paper.preview"), *_copy(draft, loc), view=view)

        await click.response.send_modal(Form(click, message(click.locale, "paper."+section.value), fields, preview))

    towers, history = add_district_commands(group, service, respond, projects, tree.get_command("company", guild=guild_scope))
    capsules = add_capsules(group, service, respond, projects)
    calendar = add_calendar(group, service, respond, projects)
    chronicle, gallery = add_chronicle(group, service, respond, projects, capsules)
