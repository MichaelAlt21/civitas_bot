"""In-memory Discord artwork. Render on worker threads, never persist player data."""

import asyncio
import logging
import math
import os
from datetime import timedelta
from io import BytesIO

import discord
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from civitas.domain.government import ElectionStatus

from . import identity_art as identity
from .localization import message
from .portraits import Portrait

NAVY = "#0D1D31"
PANEL = "#142C43"
RULE = "#345068"
GOLD = "#EDC47E"
MINT = "#67DBBF"
CORAL = "#FF9583"
WHITE = "#F2F4F3"
ICE = "#A4BED1"
WIDTH = 1080
logger = logging.getLogger(__name__)


def cards_enabled(interaction):
    return bool(getattr(getattr(interaction, "app_permissions", None), "embed_links", False))


async def artwork(interaction, embed, draw):
    """A chart is supplementary. Missing permissions, fonts or files never block an action."""
    if not draw or not getattr(getattr(interaction, "app_permissions", None), "attach_files", False):
        return {}
    return await attach_image(embed, draw)


async def attach_image(embed, draw):
    try:
        data = await asyncio.to_thread(draw)
    except (ValueError, OSError, UnicodeError) as exc:
        logger.warning("Card unavailable (%s)", type(exc).__name__)
        return {}
    embed.set_image(url="attachment://civitas.png")
    return {"file": discord.File(BytesIO(data), filename="civitas.png", description=embed.title or "Civitas")}


def _font(style, size):
    names = {
        "body": ("segoeui.ttf", "DejaVuSans.ttf"),
        "bold": ("segoeuib.ttf", "DejaVuSans-Bold.ttf"),
        "serif": ("georgia.ttf", "DejaVuSerif.ttf"),
        "mono": ("consola.ttf", "DejaVuSansMono.ttf"),
    }
    return ImageFont.truetype(names[style][0 if os.name == 'nt' else 1], size)


class _Print:
    def __init__(self, image):
        self.image = image
        self.pen = ImageDraw.Draw(self.image)
        self.fonts = {}

    def text(self, x, y, value, size, color=WHITE, *, style="body", anchor="lm", width=960, minimum=None):
        value = " ".join(str(value).split())
        while True:
            if (style, size) not in self.fonts:
                self.fonts[style, size] = _font(style, size)
            font = self.fonts[style, size]
            length = font.getlength(value)
            if not minimum or size <= minimum or length <= width:
                break
            size = max(minimum, int(size * width / length))
        if length > width:
            left, right = 0, len(value)
            while left < right:
                mid = (left + right + 1) // 2
                if font.getlength(value[:mid] + "…") <= width:
                    left = mid
                else:
                    right = mid - 1
            value = value[:left] + "…"
        self.pen.text((x, y), value, color, font=font, anchor=anchor)

    def bar(self, x, y, width, amount, total, colour):
        self.pen.rounded_rectangle((x, y, x + width, y + 16), 8, fill=RULE)
        used = min(width, max(0, amount * width // total)) if total else 0
        if used:
            self.pen.rounded_rectangle((x, y, x + used, y + 16), min(8, used // 2), fill=colour)

    def png(self):
        stream = BytesIO()
        self.image.save(stream, format="PNG")
        return stream.getvalue()


class Sheet(_Print):
    def __init__(self, height, title, serial):
        super().__init__(Image.new("RGB", (WIDTH, height), NAVY))
        self.pen.rectangle((16, 16, WIDTH - 17, height - 17), outline=RULE, width=2)
        for x, y in ((16, 16), (1063, 16), (16, height - 17), (1063, height - 17)):
            self.pen.rectangle((x - 3, y - 3, x + 3, y + 3), fill=GOLD)
        self.text(50, 52, "C I V I T A S", 22, GOLD, style="bold")
        self.text(1030, 52, serial, 24, ICE, anchor="rm", style="mono", width=760)
        self.pen.line((50, 81, 1030, 81), RULE, width=2)
        self.text(50, 130, title, 46, WHITE, style="serif", width=975)


def _paste_portrait(sheet, x, y, radius, data, *, background=None):
    try:
        with Image.open(BytesIO(data)) as source:
            if max(source.size) > 512:
                raise ValueError
            size = 2 * radius
            photo = ImageOps.fit(source.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS)
        if not photo.getchannel("A").getbbox():
            return False
        if background:
            photo = Image.alpha_composite(Image.new("RGBA", photo.size, background), photo)
        mask = Image.new("L", (size * 3, size * 3))
        ImageDraw.Draw(mask).ellipse((0, 0, size * 3 - 1, size * 3 - 1), fill=255)
        photo.putalpha(ImageChops.multiply(photo.getchannel("A"), mask.resize(photo.size, Image.Resampling.LANCZOS)))
        sheet.image.paste(photo, (x-radius, y-radius), photo)
        return True
    except (ValueError, OSError, Image.DecompressionBombError):
        return False


def _photo(sheet, x, y, radius, portrait, accent, *, vacancy=False):
    """Circular mat, with initials if Discord did not return a usable picture."""
    d = sheet.pen
    for r, color in ((radius + 5, accent), (radius + 3, NAVY), (radius, "#274361")):
        d.ellipse((x-r, y-r, x+r, y+r), fill=color)
    if portrait.image and _paste_portrait(sheet, x, y, radius, portrait.image):
        return
    initials = "".join(s[0] for s in portrait.name.split()[:2]).upper()
    sheet.text(x, y, "–" if vacancy else initials or "?", max(16, radius * 4 // 5),
               accent, anchor="mm", style="bold", width=radius * 2 - 4)


def _seal(sheet, x, y, radius, kind, accent, background):
    """Engraved edge and distinct registry marks, drawn at twice the final size."""
    scale = radius * 2
    canvas = Image.new("RGBA", (scale * 2 + 2, scale * 2 + 2))
    d = ImageDraw.Draw(canvas)
    def point(a, b):
        return round(scale * (1 + a / 100)), round(scale * (1 + b / 100))

    def line(*coords, weight=3):
        d.line([point(*p) for p in coords], fill=accent, width=max(1, scale * weight // 100), joint="curve")

    def box(x1, y1, x2, y2):
        return (*point(x1, y1), *point(x2, y2))

    for phase in range(9):
        points = []
        for step in range(721):
            t = step * math.pi / 360
            r = 87 + 10 * math.cos(20*t + phase / 3) - phase
            points.append(point(r * math.cos(t), r * math.sin(t)))
        d.line(points, fill=accent, width=1)
    for r in (68, 64):
        d.ellipse(box(-r, -r, r, r), fill=background, outline=accent, width=3)
    if kind == "verdict":
        line((0, -39), (0, 35), weight=5)
        line((-24, 36), (24, 36), weight=5)
        line((-39, -21), (0, -28), (39, -21))
        for a in (-30, 30):
            line((a-15, 10), (a, -22), (a+15, 10), (a-15, 10), weight=2)
            d.pieslice(box(a-16, -4, a+16, 23), 0, 180, fill=accent)
    elif kind == "asset":
        line((-46, -1), (0, -37), (46, -1), weight=6)
        line((-34, -9), (-34, 34), (34, 34), (34, -9), weight=5)
        line((-9, 33), (-9, 4), (9, 4), (9, 33), weight=4)
    elif kind == "company":
        for a, h in ((-36, -7), (-10, -36), (16, -22)):
            d.rectangle(box(a, h, a+19, 30), fill=accent)
        line((-43, 37), (43, 37), weight=4)
    else:
        line((-46, -19), (0, -40), (46, -19), (-46, -19), weight=4)
        for a in range(-30, 31, 20):
            line((a, -12), (a, 25), weight=8)
        line((-42, 30), (42, 30), weight=5)
        line((-47, 39), (47, 39), weight=4)
    icon = canvas.resize((radius * 2, radius * 2), Image.Resampling.LANCZOS)
    sheet.image.paste(icon, (x-radius, y-radius), icon)


def _passport(locale, number, name, fields, avatar, emblem):
    sheet = _Print(identity.identity_paper())
    d = sheet.pen
    # Reserve room for the complete registry number, even for a 64-bit identifier.
    serial = f"№ {number:06d}"
    serial_size = 39 if len(serial) <= 12 else 30
    serial_width = _font("mono", serial_size).getlength(serial)
    sheet.text(112, 60, message(locale, "art.passport"), 47, identity.IVORY, style="serif",
               width=888 - serial_width, minimum=28)
    sheet.text(1030, 60, serial, serial_size, identity.FOIL, anchor="rm", style="mono")

    _photo(sheet, *identity.PHOTO, 117, Portrait(name, avatar), identity.FOIL)
    x, y = identity.STAMP
    d.ellipse((x-61, y-61, x+61, y+61), fill=identity.INK, outline=identity.FOIL, width=2)
    _seal(sheet, x, y, 60, "passport", identity.FOIL, identity.INK)
    if emblem:
        # Keep the neutral stamp if the guild's image cannot be decoded.
        _paste_portrait(sheet, x, y, 36, emblem, background=identity.INK)
    sheet.text(185, 481, "C I V I T A S", 26, identity.FOIL, anchor="mm", style="bold")

    sheet.text(403, 169, name, 49, identity.INK, style="bold", width=625, minimum=33)
    d.line((404, 213, 1029, 213), "#B38A50", width=2)
    for x in (404, 1029):
        d.polygon([(x-5, 213), (x, 208), (x+5, 213), (x, 218)], fill="#B38A50")
    for i, (label, value) in enumerate(fields[:3]):
        y = 256 + i*67
        sheet.text(403, y, label, 27, identity.TEAL, style="bold", width=189, minimum=22)
        sheet.text(608, y, value, 35, identity.INK, style="bold", width=417, minimum=23)
        if i < 2:
            d.line((404, y+34, 1029, y+34), "#B4BDAE")
    sheet.text(404, 440, message(locale, "art.record").upper(), 18, identity.TEAL, style="bold", width=420)
    return sheet.png()


def document(locale, kind, number, name, fields, avatar=None, *, emblem=None):
    if kind == "passport":
        return _passport(locale, number, name, fields, avatar, emblem)
    accent, base, etching = {
        "asset": ("#8FE2C0", "#0D3035", "#195155"),
        "company": ("#A9C7FF", "#192943", "#304872"),
    }[kind]
    sheet = Sheet(546, message(locale, f"art.{kind}"), f"№ {number:06d}")
    d = sheet.pen
    d.rounded_rectangle((42, 173, 1038, 451), 16, fill=base, outline=etching, width=2)
    for j in range(20):
        d.line([(x, 473 + j * 2 + int(13 * math.sin(x / 74 + j / 11))) for x in range(475, 1058, 3)],
               fill=etching)
    for j in range(28):
        d.ellipse((685+j*3, 186+j, 1022-j*3, 438-j), outline=etching)
    _seal(sheet, 853, 312, 131, kind, accent, base)
    sheet.text(68, 218, name, 39, accent, style="bold", width=603)
    d.line((68, 255, 656, 255), etching, width=2)
    for i, (label, value) in enumerate(fields[:3]):
        y = 294 + i * 56
        sheet.text(68, y, label.upper(), 18, ICE, style="bold", width=179)
        sheet.text(258, y, value, 26, width=410)
    sheet.text(52, 491, message(locale, "art.record").upper(), 20, accent, style="bold", width=454)
    return sheet.png()


def ruling(locale, number, title, kind, when, rows):
    paper, ink, red, line = "#F5F0E4", "#282D40", "#863640", "#CEB98C"
    height = 317 + len(rows) * 61
    sheet = Sheet(height, "", "")
    d = sheet.pen
    d.rectangle((0, 0, WIDTH-1, height-1), fill=paper)
    d.rectangle((14, 14, WIDTH-15, height-15), outline=red, width=3)
    d.rectangle((22, 22, WIDTH-23, height-23), outline=line, width=1)
    sheet.text(54, 65, message(locale, "art.verdict"), 42, red, style="serif", width=714)
    sheet.text(1022, 65, f"{message(locale, 'card.case')}  № {number}", 26, red, style="mono", anchor="rm", width=240)
    d.line((54, 107, 1024, 107), line, width=2)
    sheet.text(55, 147, kind.upper(), 21, red, style="bold", width=678)
    sheet.text(55, 206, title, 35, ink, style="bold", width=730)
    _seal(sheet, 910, 223, 109, "verdict", red, paper)
    for i, (label, value) in enumerate(rows):
        y = 274 + i * 61
        end = 779 if i < 2 else 1022
        d.line((55, y-30, end, y-30), line)
        sheet.text(55, y, label.upper(), 19, red, style="bold", width=192)
        sheet.text(264, y, value, 26, ink, width=end - 266)
    d.rectangle((25, height-78, 1054, height-25), fill=red)
    sheet.text(52, height-53, "C I V I T A S", 19, paper, style="bold")
    sheet.text(1023, height-53, when, 21, paper, style="mono", anchor="rm")
    return sheet.png()


def treasury(locale, report, symbol):
    start, end = report.window.starts_at, report.as_of
    def label(key):
        if locale is not None:
            return message(locale, key)
        return f"{message('ru', key)} / {message('en', key)}"

    sheet = Sheet(658, label("art.report"), f"{start:%d.%m.%Y}  —  {end:%d.%m.%Y}")
    d = sheet.pen
    delta = report.total_income - report.total_expenses
    sheet.text(50, 211, f"{report.closing_balance:,} {symbol}".replace(",", " "), 50, WHITE, style="bold", width=655)
    sheet.text(1030, 208, f"{delta:+d} {symbol}", 38, MINT if delta >= 0 else CORAL, anchor="rm", width=305)
    values = (report.opening_balance, *report.daily_balances) if report.daily_balances else (
        report.opening_balance, report.closing_balance,
    )
    times = [start] + [start + timedelta(days=i) for i in range(1, len(values)-1)] + [end]
    low, high = min(values), max(values)
    for y in range(307, 483, 43):
        d.line((84, y, 994, y), RULE)
    points = [(84 + i * 910 // (len(values)-1), 391 if low == high else 465 - (v-low) * 159 // (high-low))
              for i, v in enumerate(values)]
    d.polygon([*points, (994, 481), (84, 481)], fill="#15454D")
    d.line(points, MINT, width=5, joint="curve")
    for i, (x, y) in enumerate(points):
        d.ellipse((x-8, y-8, x+8, y+8), fill=NAVY, outline=MINT, width=4)
        label_width = min(61, 9 + len(str(values[i])) * 7)
        d.rounded_rectangle((x-label_width, y-44, x+label_width, y-14), 6, fill=NAVY)
        sheet.text(x, y-29, values[i], 23, WHITE, anchor="mm", style="mono", width=119)
        date = times[i].strftime("%d.%m")
        sheet.text(x, 511, date, 21, ICE, anchor="mm", style="mono")
        if i == len(points)-1 and (end.hour or end.minute or times[i].date() == times[i-1].date()):
            sheet.text(x, 540, f"{end:%H:%M} UTC", 16, ICE, style="mono", anchor="mm")
    d.line((50, 564, 1030, 564), RULE)
    for x, kind, value, colour in ((50, "income", report.total_income, MINT), (550, "expenses", report.total_expenses, CORAL)):
        sheet.text(x, 602, f"{label('card.' + kind)}   {value} {symbol}", 26, colour, style="bold", width=475)
    return sheet.png()


def candidate_rows(record):
    protocol = record.protocol
    winners = set(protocol.winners) if record.certified_at and record.status == ElectionStatus.APPLIED else set()
    ranked = sorted(protocol.tallies, key=lambda t: -t.votes)
    # Keep all elected members visible, even with a non-standard seat count.
    count = max(8, len(winners))
    rows = [(t.candidate_discord_user_id, t.votes, t.candidate_citizen_id in winners) for t in ranked[:count]]
    if len(ranked) > count:
        rows.append((None, sum(t.votes for t in ranked[count:]), False))
    return rows


def election(locale, record, people):
    protocol = record.protocol
    rows = candidate_rows(record)
    count = protocol.participants
    abstentions = count - sum(votes for _, votes, _ in rows)
    rows.append((None, abstentions, False))
    office = message(locale, f"government.office.{record.office.value.lower()}")
    sheet = Sheet(268 + len(rows) * 80, office, f"{message(locale, 'art.votes')}   /   № {record.id}")
    eligible = len(record.eligible_citizen_ids)
    sheet.text(50, 194, f"{message(locale, 'art.turnout')}   {count} / {eligible}", 27, MINT, style="bold")
    sheet.text(1030, 194, f"{message(locale, 'art.min_votes')}   {record.quorum}", 26, ICE, anchor="rm")
    for i, (uid, votes, elected) in enumerate(rows):
        y = 264 + i * 80
        accent = GOLD if elected else ICE
        if elected:
            sheet.pen.rounded_rectangle((40, y-36, 1040, y+36), 13, fill="#303441", outline="#897248", width=2)
        if uid is not None:
            person = people.get(uid, Portrait(message(locale, "card.unknown")))
            _photo(sheet, 83, y, 23, person, accent)
            label = person.name
        else:
            label = message(locale, "art.abstain" if i == len(rows)-1 else "art.vote_other")
            sheet.pen.line((69, y, 97, y), RULE, width=4)
        sheet.text(128, y-9 if elected else y, label, 26, accent if elected else WHITE, width=283, style="bold")
        if elected:
            sheet.text(128, y+19, message(locale, "card.winner").upper(), 16, GOLD, style="bold", width=280)
        sheet.bar(427, y-7, 391, votes, count, GOLD if elected else "#7896AE")
        percent = f"{votes * 100 // count}%" if count else "—"
        sheet.text(1017, y, f"{votes} · {percent}", 25, accent, anchor="rm", style="mono", width=186)
    return sheet.png()


def government(locale, officials, senators):
    """Three seats in the first season. Extra seats get their own curved benches."""
    banks = max(1, (len(senators)+2)//3)
    sheet = Sheet(809 + (banks-1)*390, message(locale, "menu.offices"), "CIVITAS   /   GOV")
    d = sheet.pen
    vacant = message(locale, "art.vacant")
    for i, (label, person) in enumerate(officials):
        x = 48 + 335 * i
        d.rounded_rectangle((x, 177, x+313, 271), 13, fill=PANEL, outline=RULE, width=2)
        _photo(sheet, x+48, 224, 29, person or Portrait(vacant), GOLD if person else RULE, vacancy=not person)
        sheet.text(x+94, 203, label, 21, GOLD, width=210)
        sheet.text(x+94, 239, person.name if person else vacant, 23, style="bold", width=210)
    sheet.text(50, 321, message(locale, "art.seats"), 33, MINT, style="serif")
    occupied = sum(person is not None for _, person in senators)
    sheet.text(1028, 321, f"{message(locale, 'card.seats')}   {occupied} / {len(senators)}",
               22, ICE, anchor="rm", width=414)
    d.line((50, 357, 1030, 357), RULE)
    for bank in range(banks):
        seats = senators[bank*3:bank*3+3]
        center = 741 + 390 * bank
        # Concentric rows and radial aisles in an overhead projection.
        for rx, ry, width, color in ((480, 347, 3, RULE), (455, 328, 80, "#18374C"),
                                      (437, 313, 3, "#AF9365"), (397, 285, 46, "#23475B"),
                                      (352, 251, 3, RULE), (268, 185, 2, RULE), (225, 151, 2, RULE)):
            d.arc((540-rx, center-ry, 540+rx, center+ry), 182, 358, fill=color, width=width)
        for deg in (-32, 32):
            t = math.radians(deg)
            d.line([(540 + int(a*math.sin(t)), center - int(b*math.cos(t)))
                    for a, b in [(208, 140), (482, 352)]], NAVY, width=12)
        for i, (number, person) in enumerate(seats):
            angle = (i - (len(seats)-1)/2) * (62 if len(seats)==3 else 78)
            x = 540 + round(359 * math.sin(math.radians(angle)))
            y = center - round(272 * math.cos(math.radians(angle)))
            color = GOLD if person else RULE
            _photo(sheet, x, y, 58, person or Portrait(vacant), color, vacancy=not person)
            d.ellipse((x+34, y-64, x+77, y-21), fill=color, outline=NAVY, width=2)
            sheet.text(x+56, y-43, number, 22, NAVY if person else ICE, anchor="mm", style="bold")
            d.rounded_rectangle((x-136, y+72, x+136, y+123), 11, fill=NAVY, outline=color, width=2)
            sheet.text(x, y+96, person.name if person else vacant, 25, WHITE if person else ICE,
                       anchor="mm", style="bold", width=249)
        _seal(sheet, 540, center-47, 77, "senate", GOLD, NAVY)
    return sheet.png()
