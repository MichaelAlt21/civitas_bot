"""Discord commands for state assets and directed personal asset resales."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

import discord
from discord import app_commands

from civitas.app.assets import ASSET_PAGE_SIZE, AssetError, AssetService
from civitas.app.citizens import CitizenshipAccessError
from civitas.domain.assets import Asset, AssetKind, AssetResale, AssetResaleStatus
from civitas.domain.ledger import LedgerError
from civitas.domain.market import Company

from .history import screen
from .confirmation import OperationConfirmation, OperationResult
from .controls import Actions, Field, Form
from .panel import defer_reply, via_menu
from .graphics import document
from .menu_forms import form_button
from .localization import command_description, message
from .property_library import PROPERTIES, listing_name, localized, piece_art
from .property_art import property_card
from .residences import add_residences
from .responses import send_private_lines

_ASSET_ERRORS = (CitizenshipAccessError, AssetError, LedgerError)


def _error_reply(locale: discord.Locale, error: CitizenshipAccessError | AssetError | LedgerError) -> str:
    if isinstance(error, CitizenshipAccessError):
        return message(locale, f"access.{error.reason.value}")
    if isinstance(error, AssetError):
        return message(locale, f"assets.error.{error.reason.value}")
    return message(locale, f"wallet.error.{error.reason.value}")


@asynccontextmanager
async def _asset_response(interaction: discord.Interaction) -> AsyncIterator[None]:
    await defer_reply(interaction)
    try:
        yield
    except _ASSET_ERRORS as error:
        await send_private_lines(interaction, _error_reply(interaction.locale, error))


def _label(value: str) -> str:
    return discord.utils.escape_markdown(" ".join(value.split()))


def _catalog_row(locale: discord.Locale, asset: Asset, currency_symbol: str) -> str:
    return message(
        locale,
        "assets.catalog.row",
        id=str(asset.id),
        name=_label(asset.name),
        kind=message(locale, f"assets.kind.{asset.kind.value}"),
        price=f"{asset.price} {currency_symbol}",
    )


def _owned_row(locale: discord.Locale, asset: Asset) -> str:
    if asset.owner_company_id is None:
        owner = message(locale, "assets.owner.personal")
    else:
        owner = message(locale, "assets.owner.company", id=str(asset.owner_company_id))
    return message(
        locale,
        "assets.mine.row",
        id=str(asset.id),
        name=_label(asset.name),
        kind=message(locale, f"assets.kind.{asset.kind.value}"),
        owner=owner,
    )


def _owner_label(locale: discord.Locale, company: Company | None) -> str:
    if company is None:
        return message(locale, "assets.buy.personal")
    return message(locale, "assets.buy.company", id=str(company.id), name=_label(company.name))


def _kind_choices() -> list[app_commands.Choice[str]]:
    choices = []
    for kind in AssetKind:
        key = f"assets.kind.{kind.value}"
        name = app_commands.locale_str(message(None, key), key=key)
        choices.append(app_commands.Choice(name=name, value=kind.value))
    return choices


async def _show_page(
    interaction: discord.Interaction,
    *,
    section: str,
    page: int,
    command: str,
    rows: list[str],
    view: Actions,
    hint: str | None = None,
    empty_page_key: str = "assets.page.empty",
) -> None:
    locale = interaction.locale
    if not rows:
        if page == 1:
            reply = message(locale, f"assets.{section}.empty")
        else:
            reply = message(locale, empty_page_key, page=str(page))
        await send_private_lines(interaction, reply, view=view)
        return

    title = message(locale, f"assets.{section}.title")
    lines = [message(locale, "assets.page.title", title=title, page=str(page)), *rows]
    if hint:
        lines.append(hint)
    if len(rows) == ASSET_PAGE_SIZE and not via_menu(interaction):
        lines.append(message(locale, "assets.page.next", command=command, page=str(page + 1)))
    await send_private_lines(interaction, *lines, view=view)


def add_asset_commands(
    tree: app_commands.CommandTree,
    *,
    guild_scope: discord.Object,
    asset_service: AssetService,
    currency_symbol: str = "₵",
) -> None:
    assets = app_commands.Group(name="assets", description=command_description("assets"))
    staff = app_commands.Group(name="staff", description=command_description("assets.staff"))
    assets.add_command(staff)
    tree.add_command(assets, guild=guild_scope)
    homes = add_residences(assets, asset_service)

    @screen
    async def templates(click):
        await defer_reply(click)
        if not asset_service.can_issue(click.guild_id, click.user.id):
            await send_private_lines(click, message(click.locale, "assets.error.staff_required"))
            return

        async def choose(selection, index):
            item = PROPERTIES[index]

            async def preview(submission, price, reason):
                async with _asset_response(submission):
                    loc = submission.locale
                    if price < 1:
                        await send_private_lines(submission, message(loc, "ui.invalid", field=message(loc, "assets.ask_price")))
                        return
                    name, story = item.copy(loc)

                    async def publish(confirm, key):
                        try:
                            asset = await asset_service.issue_asset(
                                confirm.guild_id, confirm.user.id, kind=item.kind, name=item.name,
                                purpose=item.purpose, price=price, reason=reason, idempotency_key=key,
                            )
                        except _ASSET_ERRORS as error:
                            return _error_reply(confirm.locale, error)
                        panel = Actions(confirm)
                        panel.button("assets.templates", templates)
                        panel.button("ui.catalog", catalog.callback)
                        return OperationResult(message(confirm.locale, "assets.issue.done", id=str(asset.id)), panel)

                    confirmation = OperationConfirmation(
                        guild_id=guild_scope.id, actor_id=submission.user.id, locale=loc, commit=publish,
                    )
                    await confirmation.show(submission, message(
                        loc, "assets.publish_preview", name=name, kind=message(loc, f"assets.kind.{item.kind.value}"),
                        story=story, price=f"{price} {currency_symbol}", reason=_label(reason),
                    ))

            await selection.response.send_modal(Form(
                selection, item.copy(selection.locale)[0],
                (Field("assets.ask_price", 18, number=True), Field("ui.reason", 200)), preview,
            ))

        view = Actions(click)
        view.select("assets.pick_template", (
            (i, message(click.locale, "home.collection" if item.art else f"assets.kind.{item.kind.value}")
             + " · " + item.copy(click.locale)[0])
            for i, item in enumerate(PROPERTIES)
        ), choose, descriptions={i: item.copy(click.locale)[1] for i, item in enumerate(PROPERTIES)})
        view.button("ui.catalog", catalog.callback)
        await send_private_lines(click, message(click.locale, "assets.template_help"), view=view)

    @assets.command(name="catalog", description=command_description("assets.catalog"))
    @app_commands.describe(
        asset_id=command_description("assets.asset_id"), page=command_description("assets.page")
    )
    @screen
    async def catalog(
        interaction: discord.Interaction,
        asset_id: app_commands.Range[int, 1] | None = None,
        page: app_commands.Range[int, 1] = 1,
    ) -> None:
        locale = interaction.locale
        async with _asset_response(interaction):
            if asset_id is not None:
                original = await asset_service.asset_info(interaction.guild_id, interaction.user.id, asset_id)
                asset = localized(original, locale)
                companies = await asset_service.buyer_companies(interaction.guild_id, interaction.user.id)
                view = Actions(interaction)
                view.button("ui.buy", partial(buy.callback, asset_id=asset.id), style=discord.ButtonStyle.primary)
                if len(companies) == 1:
                    view.button("ui.buy_company", partial(buy.callback, asset_id=asset.id, buyer_company_id=companies[0].id))
                elif len(companies) > 1:
                    async def company_page(click, *, page=1):
                        await defer_reply(click)

                        async def choose_company(selection, company_id):
                            await buy.callback(selection, asset.id, company_id)

                        panel = Actions(click)
                        panel.select("ui.buy_company", ((c.id, c.name) for c in companies[(page-1)*25:page*25]),
                                     choose_company)
                        panel.pages(company_page, page, len(companies) > page * 25)
                        await send_private_lines(click, _catalog_row(click.locale, asset, currency_symbol), view=panel)

                    view.button("ui.buy_company", company_page)
                view.button("ui.catalog", partial(catalog.callback, page=page))
                await send_private_lines(
                    interaction,
                    _catalog_row(locale, asset, currency_symbol),
                    discord.utils.escape_markdown(asset.purpose), view=view,
                    draw=partial(property_card, locale, asset.kind, asset.id, asset.name,
                                 f"{asset.price} {currency_symbol}", piece_art(original, fallback=None)),
                )
                return

            listings = await asset_service.catalog(interaction.guild_id, interaction.user.id, page=page)
            listings = tuple(localized(asset, locale) for asset in listings)
            view = Actions(interaction)
            view.select("ui.asset", ((a.id, f"#{a.id} · {a.price} {currency_symbol} · {a.name}") for a in listings),
                        partial(catalog.callback, page=page), descriptions={a.id: " ".join(a.purpose.split()) for a in listings})
            view.pages(catalog.callback, page, len(listings) == ASSET_PAGE_SIZE)
            view.button("ui.owned", mine.callback)
            if resale_command := assets.get_command("resale"):
                view.button("ui.resale", resale_command.callback)
            if asset_service.can_issue(interaction.guild_id, interaction.user.id) is True:
                view.button("assets.templates", templates)
            await _show_page(
                interaction, view=view,
                section="catalog",
                page=page,
                command="/assets catalog",
                rows=[_catalog_row(locale, asset, currency_symbol) for asset in listings],
                hint=message(locale, "assets.catalog.details"),
            )

    @assets.command(name="mine", description=command_description("assets.mine"))
    @app_commands.describe(
        company_id=command_description("assets.company_id"), page=command_description("assets.page")
    )
    @screen
    async def mine(
        interaction: discord.Interaction,
        company_id: app_commands.Range[int, 1] | None = None,
        page: app_commands.Range[int, 1] = 1,
    ) -> None:
        locale = interaction.locale
        async with _asset_response(interaction):
            owned = await asset_service.list_owned_assets(
                interaction.guild_id, interaction.user.id, company_id=company_id, page=page
            )
            command = "/assets mine" if company_id is None else f"/assets mine company_id:{company_id}"
            view = Actions(interaction)

            @screen
            async def certificate(click, asset_id):
                async with _asset_response(click):
                    current = await asset_service.list_owned_assets(
                        click.guild_id, click.user.id, company_id=company_id, page=page,
                    )
                    asset = next((a for a in current if a.id == asset_id), None)
                    if not asset:
                        await send_private_lines(click, message(click.locale, "menu.expired"))
                        return
                    asset = localized(asset, click.locale)
                    owner = click.user.display_name if asset.owner_company_id is None else message(
                        click.locale, "art.company_owner", id=str(asset.owner_company_id),
                    )
                    fields = (
                        (message(click.locale, "art.owner"), owner),
                        (message(click.locale, "art.purpose"), asset.purpose),
                        ("UTC", click.created_at.strftime("%d.%m.%Y %H:%M")),
                    )
                    panel = Actions(click)
                    if asset.owner_company_id is None and asset.kind == AssetKind.HOUSING:
                        panel.button("home.enter", partial(homes.callback, home_id=asset.id),
                                     style=discord.ButtonStyle.primary)
                    sell_command = assets.get_command("sell")
                    if sell_command and asset.owner_company_id is None:
                        form_button(panel, "menu.resell", sell_command, asset_id=asset_id)
                    panel.button("ui.owned", partial(mine.callback, company_id=company_id, page=page))
                    await send_private_lines(
                        click, _owned_row(click.locale, asset), discord.utils.escape_markdown(asset.purpose),
                        title=message(click.locale, "art.asset"), view=panel,
                        draw=partial(document, click.locale, "asset", asset.id, asset.name, fields),
                    )

            owned = tuple(localized(asset, locale) for asset in owned)
            view.select("art.doc", ((a.id, f"#{a.id} · {a.name}") for a in owned), certificate,
                        descriptions={a.id: message(locale, "assets.owner.personal") if a.owner_company_id is None
                                      else message(locale, "assets.owner.company", id=str(a.owner_company_id)) for a in owned})
            view.pages(partial(mine.callback, company_id=company_id), page, len(owned) == ASSET_PAGE_SIZE)
            if company_id is None:
                view.button("home.title", homes.callback)
            view.button("ui.catalog", catalog.callback)
            if resale_command := assets.get_command("resale"):
                view.button("ui.resale", resale_command.callback)
            await _show_page(
                interaction, view=view,
                section="mine",
                page=page,
                command=command,
                rows=[_owned_row(locale, asset) for asset in owned],
            )

    @assets.command(name="buy", description=command_description("assets.buy"))
    @app_commands.describe(
        asset_id=command_description("assets.asset_id"),
        buyer_company_id=command_description("assets.buyer_company_id"),
    )
    async def buy(
        interaction: discord.Interaction,
        asset_id: app_commands.Range[int, 1],
        buyer_company_id: app_commands.Range[int, 1] | None = None,
    ) -> None:
        locale = interaction.locale
        async with _asset_response(interaction):
            quote = await asset_service.quote_asset(
                interaction.guild_id, interaction.user.id, asset_id, buyer_company_id=buyer_company_id
            )
            asset = localized(quote.asset, locale)
            prompt = message(
                locale,
                "assets.buy.preview",
                id=str(asset.id),
                name=_label(asset.name),
                price=f"{asset.price} {currency_symbol}",
                owner=_owner_label(locale, quote.buyer_company),
            )

            async def commit(click: discord.Interaction, key: str) -> str | OperationResult:
                try:
                    receipt = await asset_service.buy_asset(
                        click.guild_id, click.user.id, quote, idempotency_key=key
                    )
                except _ASSET_ERRORS as error:
                    return _error_reply(click.locale, error)
                result = message(
                    click.locale,
                    "assets.buy.done",
                    id=str(receipt.asset_id),
                    price=f"{receipt.price} {currency_symbol}",
                    owner=_owner_label(click.locale, quote.buyer_company),
                )
                panel = Actions(click)
                panel.button("ui.owned", mine.callback)
                panel.button("ui.catalog", catalog.callback)
                return OperationResult(result, panel)

            confirmation = OperationConfirmation(
                guild_id=guild_scope.id, actor_id=interaction.user.id, locale=locale, commit=commit
            )
            await confirmation.show(interaction, f"{prompt}\n\n{discord.utils.escape_markdown(asset.purpose)}")

    @staff.command(name="issue", description=command_description("assets.staff.issue"))
    @app_commands.choices(kind=_kind_choices())
    @app_commands.describe(
        kind=command_description("assets.kind"),
        name=command_description("assets.name"),
        purpose=command_description("assets.purpose"),
        price=command_description("assets.price"),
        reason=command_description("assets.reason"),
    )
    async def issue(
        interaction: discord.Interaction,
        kind: str,
        name: app_commands.Range[str, 1, 80],
        purpose: app_commands.Range[str, 1, 300],
        price: app_commands.Range[int, 1],
        reason: app_commands.Range[str, 1, 200],
    ) -> None:
        async with _asset_response(interaction):
            asset = await asset_service.issue_asset(
                interaction.guild_id,
                interaction.user.id,
                kind=AssetKind(kind),
                name=name,
                purpose=purpose,
                price=price,
                reason=reason,
                idempotency_key=str(interaction.id),
            )
            await send_private_lines(
                interaction, message(interaction.locale, "assets.issue.done", id=str(asset.id))
            )

    if asset_service.resale_enabled:
        _add_resale_commands(assets, guild_scope, asset_service, currency_symbol)


def _resale_row(locale: discord.Locale, offer: AssetResale, currency_symbol: str) -> str:
    row = message(
        locale,
        "assets.resale.row",
        id=str(offer.id),
        asset_id=str(offer.asset_id),
        price=f"{offer.price} {currency_symbol}",
        status=message(locale, f"assets.resale.status.{offer.status.value.lower()}"),
    )
    return f"{_label(listing_name(offer.asset_name, locale))} · {row}" if offer.asset_name else row


def _resale_terms(locale: discord.Locale, offer: AssetResale, currency_symbol: str) -> str:
    return message(
        locale,
        "assets.resale.terms",
        price=f"{offer.price} {currency_symbol}",
        net=f"{offer.price - offer.tax} {currency_symbol}",
        tax=f"{offer.tax} {currency_symbol}",
    )


def _resale_receipt(locale: discord.Locale, offer: AssetResale, currency_symbol: str) -> str:
    return message(
        locale,
        "assets.resale.purchased",
        asset_id=str(offer.asset_id),
        price=f"{offer.price} {currency_symbol}",
        transaction_id=str(offer.transaction_id),
    )


def _add_resale_commands(
    assets: app_commands.Group,
    guild_scope: discord.Object,
    service: AssetService,
    currency_symbol: str,
) -> None:
    @assets.command(name="sell", description=command_description("assets.sell"))
    @app_commands.describe(
        asset_id=command_description("assets.resale_asset_id"),
        buyer=command_description("assets.resale_buyer"),
        price=command_description("assets.price"),
    )
    async def sell(
        interaction: discord.Interaction,
        asset_id: app_commands.Range[int, 1],
        buyer: discord.Member,
        price: app_commands.Range[int, 1],
    ) -> None:
        locale = interaction.locale
        async with _asset_response(interaction):
            offer = await service.create_resale_offer(
                interaction.guild_id,
                interaction.user.id,
                asset_id=asset_id,
                buyer_user_id=buyer.id,
                price=price,
                idempotency_key=str(interaction.id),
            )
            view = Actions(interaction)
            view.button("ui.resale", resale.callback)
            await send_private_lines(
                interaction,
                message(locale, "assets.resale.created", id=str(offer.id), buyer=f"<@{buyer.id}>"),
                _resale_row(locale, offer, currency_symbol),
                _resale_terms(locale, offer, currency_symbol), view=view,
            )

    @assets.command(name="resale", description=command_description("assets.resale"))
    @app_commands.describe(
        offer_id=command_description("assets.resale_offer_id"), page=command_description("assets.page")
    )
    @screen
    async def resale(
        interaction: discord.Interaction,
        offer_id: app_commands.Range[int, 1] | None = None,
        page: app_commands.Range[int, 1] | None = None,
    ) -> None:
        locale = interaction.locale
        async with _asset_response(interaction):
            if offer_id is not None:
                if page is not None:
                    await send_private_lines(interaction, message(locale, "assets.resale.list_options_only"))
                    return
                offer, viewer = await service.resale_access(interaction.guild_id, interaction.user.id, offer_id)
                panel = Actions(interaction)
                if offer.status == AssetResaleStatus.OPEN and viewer == offer.buyer_citizen_id:
                    panel.button("menu.resale_buy", partial(resale_buy.callback, offer_id=offer.id))
                if offer.status == AssetResaleStatus.OPEN and viewer == offer.seller_citizen_id:
                    panel.confirm("menu.resale_cancel", message(locale, "menu.withdraw_confirm", id=str(offer.id)),
                                  partial(resale_cancel.callback, offer_id=offer.id))
                panel.button("ui.resale", resale.callback)
                await send_private_lines(
                    interaction, _resale_row(locale, offer, currency_symbol),
                    _resale_terms(locale, offer, currency_symbol), view=panel,
                )
                return

            page_number = 1 if page is None else page
            offers = await service.list_resale_offers(interaction.guild_id, interaction.user.id, page=page_number)
            view = Actions(interaction)
            view.select("ui.asset", (
                (o.id, f"#{o.id} · {o.price} {currency_symbol} · {listing_name(o.asset_name, locale) or '#'+str(o.asset_id)}")
                for o in offers
            ), resale.callback, descriptions={
                o.id: message(locale, f"assets.resale.status.{o.status.value.lower()}") for o in offers
            })
            view.pages(resale.callback, page_number, len(offers) == ASSET_PAGE_SIZE)
            view.button("ui.owned", assets.get_command("mine").callback)
            view.button("ui.catalog", assets.get_command("catalog").callback)
            await _show_page(
                interaction, view=view,
                section="resale",
                page=page_number,
                command="/assets resale",
                rows=[_resale_row(locale, offer, currency_symbol) for offer in offers],
                hint=message(locale, "assets.resale.details_hint"),
                empty_page_key="assets.resale.empty_page",
            )

    @assets.command(name="resale_buy", description=command_description("assets.resale_buy"))
    @app_commands.describe(offer_id=command_description("assets.resale_offer_id"))
    async def resale_buy(interaction: discord.Interaction, offer_id: app_commands.Range[int, 1]) -> None:
        locale = interaction.locale
        async with _asset_response(interaction):
            quote = await service.quote_resale(interaction.guild_id, interaction.user.id, offer_id)
            offer, asset = quote.offer, localized(quote.asset, locale)
            if offer.status == AssetResaleStatus.COMPLETED:
                await send_private_lines(interaction, _resale_receipt(locale, offer, currency_symbol))
                return

            async def commit(click: discord.Interaction, _key: str) -> str:
                try:
                    receipt = await service.buy_resale(click.guild_id, click.user.id, offer.id)
                except _ASSET_ERRORS as error:
                    return _error_reply(click.locale, error)
                return _resale_receipt(click.locale, receipt, currency_symbol)

            confirmation = OperationConfirmation(
                guild_id=guild_scope.id, actor_id=interaction.user.id, locale=locale, commit=commit,
            )
            await confirmation.show(
                interaction,
                "\n".join((
                    message(locale, "assets.resale.preview", asset_id=str(offer.asset_id), name=_label(asset.name)),
                    message(locale, "assets.resale.purpose", purpose=discord.utils.escape_markdown(asset.purpose)),
                    _resale_row(locale, offer, currency_symbol),
                    _resale_terms(locale, offer, currency_symbol),
                )),
            )

    @assets.command(name="resale_cancel", description=command_description("assets.resale_cancel"))
    @app_commands.describe(offer_id=command_description("assets.resale_offer_id"))
    async def resale_cancel(interaction: discord.Interaction, offer_id: app_commands.Range[int, 1]) -> None:
        async with _asset_response(interaction):
            offer = await service.cancel_resale_offer(interaction.guild_id, interaction.user.id, offer_id)
            await send_private_lines(interaction, message(interaction.locale, "assets.resale.cancelled", id=str(offer.id)))
