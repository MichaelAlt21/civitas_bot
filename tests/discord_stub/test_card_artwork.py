"""Offline checks of image inputs, access boundaries and delivery fallbacks."""

from dataclasses import replace
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from PIL import Image

from civitas.app.agenda import Mandate
from civitas.app.court_cases import AppealStatus, CaseKind, MeritsDecision, MeritsOutcome
from civitas.bot import graphics
from civitas.bot.court import _ruling_artwork
from civitas.bot.office_art import office_card
from civitas.bot.portraits import Portrait, passport_images, portraits
from civitas.domain.court_sanctions import CourtSentence, SanctionTerm
from civitas.domain.government import ElectionStatus
from test_court_case_commands import HEARING, STATEMENT, record, summary, verdict
from test_government_commands import CERTIFIED
from test_main_menu import interaction


def test_office_progress_and_cached_backdrop_are_independent_of_previous_holder():
    term = Mandate("senator", HEARING, HEARING + timedelta(days=28), HEARING)
    original = office_card("ru", term)
    for days, expected in ((-1, 0), (0, 0), (7, 25), (27, 96), (28, 100), (29, 100)):
        current = replace(term, as_of=HEARING + timedelta(days=days))
        assert current.elapsed_percent == expected
    assert office_card("ru", current) != original
    assert office_card("en", term) != original
    assert office_card("ru", term) == original


def image_bytes():
    data = BytesIO()
    Image.new("RGBA", (128, 128), "#2299AA").save(data, "PNG")
    return data.getvalue()


def test_passport_uses_initials_and_neutral_seal_for_unusable_images():
    args = ("ru", "passport", 21, "Алиса Ветрова", [])
    baseline = graphics.document(*args)
    transparent = BytesIO()
    Image.new("RGBA", (32, 32)).save(transparent, "PNG")
    oversized = BytesIO()
    Image.new("RGB", (513, 32)).save(oversized, "PNG")
    for invalid in (b"corrupt", transparent.getvalue(), oversized.getvalue()):
        assert graphics.document(*args, invalid, emblem=invalid) == baseline
    assert graphics.document(*args, image_bytes(), emblem=image_bytes()) != baseline
    assert graphics.document(*args) == baseline


def test_passport_long_names_stay_inside_the_name_area():
    args = ("ru", "passport", 2**63 - 1)
    fields = [("Статус", "ожидает проверки"), ("Регистрация", "15.11.2026"), ("Должность", "—")]
    short = graphics.document(*args, "Alice", fields, image_bytes())
    long = graphics.document(*args, "Ж" * 32, fields, image_bytes())
    with Image.open(BytesIO(short)) as a, Image.open(BytesIO(long)) as b:
        assert a.size == b.size == (1080, 546)
        assert a.crop((400, 130, 1030, 210)).tobytes() != b.crop((400, 130, 1030, 210)).tobytes()
        for box in ((0, 0, 1080, 110), (0, 213, 1080, 546), (1030, 110, 1080, 213)):
            assert a.crop(box).tobytes() == b.crop(box).tobytes()


def test_only_certified_elected_citizens_are_highlighted():
    rows = graphics.candidate_rows(CERTIFIED)
    assert [uid for uid, _, won in rows if won] == [CERTIFIED.protocol.tallies[0].candidate_discord_user_id]
    for election in (
        replace(CERTIFIED, certified_at=None),
        replace(CERTIFIED, status=ElectionStatus.TIED),
        replace(CERTIFIED, status=ElectionStatus.NO_QUORUM),
    ):
        assert not any(won for _, _, won in graphics.candidate_rows(election))


@pytest.mark.asyncio
async def test_profile_uses_only_the_named_static_server_emblem():
    request = interaction(None)
    request.guild = Mock(spec=discord.Guild)
    request.user.display_avatar.replace.return_value.read = AsyncMock(side_effect=TimeoutError)
    approved = Mock(spec=discord.Emoji, name="passport")
    approved.name, approved.animated, approved.available = "civitas_passport", False, True
    approved.read = AsyncMock(return_value=image_bytes())
    request.guild.fetch_emojis = AsyncMock(return_value=[
        SimpleNamespace(name="other"), SimpleNamespace(name="civitas_passport", animated=True), approved,
    ])
    avatar, emblem = await passport_images(request)
    assert avatar is None and emblem == image_bytes()
    assert graphics.document("ru", "passport", 2, "Лиса", [], emblem=emblem) != graphics.document(
        "ru", "passport", 2, "Лиса", [],
    )
    request.guild.fetch_emojis.side_effect = TimeoutError
    assert tuple(await passport_images(request)) == (None, None)


@pytest.mark.asyncio
async def test_uncached_member_lookup_keeps_name_when_picture_fails():
    request = interaction(None)
    request.guild = Mock(spec=discord.Guild)
    request.guild.get_member.return_value = None
    member = Mock(display_name="Aster")
    member.display_avatar.replace.return_value.read = AsyncMock(side_effect=OSError)
    request.guild.fetch_member = AsyncMock(return_value=member)
    assert await portraits(request, [201, 201, None]) == {201: Portrait("Aster")}
    request.guild.fetch_member.assert_awaited_once_with(201)
    request.app_permissions.attach_files = False
    assert await portraits(request, [202]) == {}
    request.guild.fetch_member.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("readable", [True, False])
async def test_verdict_resolves_only_visible_names_and_shows_the_ordered_terms(readable):
    request = interaction(None)
    case = record()
    names = {case.respondent_user_id: "Orion", 39: "Aster"}
    request.guild.get_member.side_effect = lambda uid: Mock(display_name=names[uid])
    service = SimpleNamespace(case=AsyncMock(return_value=(case if readable else summary(), readable)),
                              ruling_judge=AsyncMock(return_value=39))
    decision = MeritsDecision(
        1, case.id, CaseKind.CRIMINAL, 18, MeritsOutcome.GUILTY, "Public reason", 4, HEARING,
        CourtSentence("7", SanctionTerm(35, 20, 60), SanctionTerm(3, 1, 6)),
    )
    draw = await _ruling_artwork(request, service, decision, "CP")
    service.case.assert_awaited_once_with(request.guild_id, request.user.id, case.id)
    service.ruling_judge.assert_awaited_once_with(request.guild_id, case.id)
    fields = dict(draw.args[-1])
    assert fields["Судья"] == "Aster" and fields["Штраф"] == "35 CP" and fields["Заключение"] == "3 ч"
    assert STATEMENT not in str(draw.args)
    assert ("Orion" in fields.values()) == readable
    assert (case.respondent_user_id in [call.args[0] for call in request.guild.get_member.call_args_list]) == readable
    assert Image.open(BytesIO(draw())).width == 1080


@pytest.mark.asyncio
async def test_act_is_shown_separately_from_applicant():
    request = interaction(None, locale=discord.Locale.american_english)
    case = replace(record(), kind=CaseKind.ADMINISTRATIVE, for_state=False, respondent_user_id=None,
                   appeal_status=AppealStatus.OVERTURNED)
    service = SimpleNamespace(case=AsyncMock(return_value=(case, True)), ruling_judge=AsyncMock(return_value=39))
    request.guild.get_member.side_effect = lambda uid: Mock(display_name="Aster" if uid == 39 else "Orion")
    draw = await _ruling_artwork(request, service, verdict(), "₵")
    assert draw.args[2] == "Overturned on appeal"
    assert Image.open(BytesIO(draw())).width == 1080
    fields = dict(draw.args[-1])
    assert fields["Applicant"] == "Orion" and fields["Legal act"] == "Law revision #18"
    assert "Parties" not in fields


def test_vacancy_changes_the_correct_seat_without_moving_other_avatars():
    sample = Portrait("Очень длинное имя " * 6, image_bytes())
    chamber = [(1, sample), (2, sample), (3, sample)]
    before = Image.open(BytesIO(graphics.government("ru", [], chamber)))
    after = Image.open(BytesIO(graphics.government("ru", [], [(1, sample), (2, None), (3, sample)])))
    for x, y in [(223, 613), (857, 613)]:
        assert before.getpixel((x, y)) == after.getpixel((x, y)) == (34, 153, 170)
    assert before.getpixel((540, 469)) != after.getpixel((540, 469))
