"""Localized Discord bank artwork. Only the unprinted stationery is cached."""

from datetime import UTC, timedelta
from functools import lru_cache
from math import cos, pi, sin

from PIL import Image, ImageDraw, ImageOps

from .graphics import WIDTH, _Print
from .illustration import PAPER, SCALE, Canvas
from .localization import message, transaction_label

INK = "#0C2037"
GOLD = "#FFCF84"
COPPER = "#B8794C"
AQUA = "#77E4CB"
SALMON = "#FFA08C"
MIST = "#BCD2DE"
TEAL = "#105960"


def _money(value, symbol, *, signed=False):
    number = f"{value:+,d}" if signed and value else f"{value:,d}"
    return number.replace(",", " ") + " " + symbol


def _halo(p, x, y, r, color):
    for radius in (r, r+7, r+27, r+31):
        p.oval(color, x, y, radius, radius, outline=True)
    for i in range(96):
        a = i*pi/48
        p.line(color, *((x+d*cos(a), y+d*sin(a)) for d in (r+8, r+25 if i%4 == 0 else r+16)), width=1.5)


def _bank(p, x):
    _halo(p, x, 213, 152, "#BBA474")
    p.oval(GOLD, x, 213, 145, 145)
    for dy in range(-129, 0, 6):
        w = (145**2 - dy**2)**.5
        p.line("#ED9F5E", (x-w, 213+dy), (x+w, 213+dy), width=2)
    for j, color in enumerate(("#126266", "#104252", INK)):
        edge = [(a, 212+43*j+18*sin(a/42+j)+6*cos(a/12)) for a in range(450, 1086, 5)]
        p.poly(color, *edge, (1080, 470), (450, 470))
    for a in (x-206, x-182, x+182, x+206):
        h = 66 if abs(a-x) > 200 else 94
        p.oval(INK, a, 308, 15, h)
        p.oval("#175D64", a-3, 309, 10, h-8)
        p.line("#4EA497", (a, 326), (a-3, 329-h))
    p.box(INK, x-153, 202, 306, 145)
    for dx in (-135, -92, -49, 49, 92, 135):
        a = x+dx
        p.box(COPPER, a-10, 207, 20, 124)
        p.box(GOLD, a-10, 207, 12, 124)
        p.box(PAPER, a-10, 207, 5, 124)
        for y in (207, 320):
            p.box(COPPER, a-16, y, 32, 11)
            p.box(PAPER, a-16, y, 32, 4)
    for w, col in ((31, GOLD), (27, TEAL), (20, INK)):
        p.oval(col, x, 278, w, w)
        p.box(col, x-w, 278, 2*w, 54)
    p.box(GOLD, x-1, 267, 2, 62)
    for i in range(6):
        w = 153+i*10
        p.box(INK, x-w, 331+i*7, w*2, 7)
        p.box(GOLD, x-w, 331+i*7, w*2, 3)
    p.poly(INK, (x-180, 189), (x, 102), (x+180, 189))
    for w, y, color, weight in ((180, 102, PAPER, 6), (154, 114, GOLD, 2)):
        p.line(color, (x-w, 189), (x, y), (x+w, 189), width=weight)
    p.box(GOLD, x-172, 188, 344, 19)
    p.box(COPPER, x-172, 195, 344, 5)
    p.oval(INK, x, 153, 32, 32)
    p.oval(GOLD, x, 153, 27, 27, outline=True)
    p.star(x, 153, 21, GOLD)
    for i in range(15):
        span = 132 + 49*sin(i*43)
        p.line(("#215664", "#217074", "#B88A5C")[i%3],
               (x-span+i*2, 379+i*5), (x+span-i*2, 379+i*5), width=1.6)


@lru_cache(maxsize=1)
def _wallet_paper():
    height = 468
    size = (WIDTH*SCALE, height*SCALE)
    ramp = Image.linear_gradient("L").resize(size)
    p = Canvas(ImageOps.colorize(ramp, "#0C4150", "#0D263D", mid="#2F8B84", midpoint=87))
    _bank(p, 829)
    fade = Image.linear_gradient("L").rotate(90).point(lambda i: max(0, min(255, (i-108)*6))).resize(size)
    image = Image.composite(p.image, Image.new("RGB", size, "#0A2635"), fade)
    p = Canvas(image)
    for i in range(22):
        p.line("#165060", *((a, 402+i*4+17*cos(a/70+i/8)+max(0, a-534)**2/300)
                             for a in range(0, 698, 4)), width=.9)
    for x, y, r in ((620, 84, 6), (676, 51, 3), (971, 63, 4), (1031, 141, 7), (549, 150, 3)):
        p.star(x, y, r)
    p.d.rectangle((0, 0, image.width-1, image.height-1), outline=INK, width=SCALE*16)
    p.d.rounded_rectangle(p._xy(((15, 15), (1065, 453))), radius=12*SCALE, outline=GOLD, width=SCALE)
    for x in (20, 1060):
        for y in (20, 448):
            p.star(x, y, 9, GOLD)
    # Decorative chip, without any encoded account or payment identifiers.
    p.d.rounded_rectangle(p._xy(((60, 317), (145, 380))), radius=SCALE*11, fill=GOLD, outline=PAPER, width=2*SCALE)
    for a in (84, 121):
        p.line(COPPER, (a, 317), (a, 380), width=2)
    for b in (338, 359):
        for a in (60, 121):
            p.line(COPPER, (a, b), (a+24, b), width=2)
    p.d.rounded_rectangle(p._xy(((84, 331), (121, 366))), radius=7*SCALE, outline=COPPER, width=2*SCALE)
    return image.resize((WIDTH, height), Image.Resampling.LANCZOS)


def wallet_card(locale, holder, amount, symbol):
    sheet = _Print(_wallet_paper().copy())
    sheet.text(58, 70, "C I V I T A S", 29, GOLD, style="bold")
    sheet.pen.line((269, 57, 269, 83), GOLD, width=2)
    sheet.text(294, 70, message(locale, "bank.account").upper(), 23, MIST, style="bold", width=280)
    sheet.text(58, 158, message(locale, "wallet.balance.title"), 37, AQUA, style="serif")
    sheet.text(54, 231, _money(amount, symbol), 87, PAPER, style="bold", width=542, minimum=17)
    sheet.text(172, 346, holder, 37, PAPER, style="bold", width=392, minimum=26)
    return sheet.png()


@lru_cache(maxsize=1)
def _ticket():
    height = 444
    size = (WIDTH*SCALE, height*SCALE)
    p = Canvas(Image.new("RGB", size, "#FAF3E0"))
    for i in range(18):
        p.line("#E6D8B8", *((x, 345+i*6+14*sin(x/42+i/4)) for x in range(0, 795, 4)))
    p.box(TEAL, 779, 0, 301, height)
    for i in range(1, 23):
        p.line("#1B676B", *((780+i*14+7*sin(y/25+i/3), y) for y in range(0, 450, 4)))
    _halo(p, 921, 200, 74, GOLD)
    p.oval(INK, 921, 200, 69, 69)
    p.line(GOLD, (882, 201), (910, 229), (964, 173), width=11)
    for x in (889, 921, 953):
        p.star(x, 373, 8 if x == 921 else 4, GOLD)
    for y in range(45, 408, 16):
        p.box(INK, 775, y, 7, 8)
    p.d.rectangle((0, 0, size[0]-1, size[1]-1), outline=INK, width=SCALE*17)
    for y in (16, height-16):
        p.oval(INK, 779, y, 22, 22)
    for x in range(21, 1065, 21):
        p.oval(INK, x, height-17, 6, 6)
    return p.image.resize((WIDTH, height), Image.Resampling.LANCZOS)


def receipt_card(locale, receipt, symbol):
    sheet = _Print(_ticket().copy())
    sheet.text(60, 77, message(locale, "bank.receipt"), 43, INK, style="serif", width=274)
    sheet.text(728, 77, f"№ {receipt.transaction_id:06d}", 33, TEAL, style="mono",
               anchor="rm", width=377, minimum=23)
    for x in range(62, 725, 18):
        sheet.pen.line((x, 124, x+10, 124), "#AD9064", width=2)
    amount = _money(receipt.delta, symbol, signed=True)
    sheet.text(58, 194, amount, 77, TEAL if receipt.delta >= 0 else "#963C2B",
               style="bold", width=663, minimum=19)
    sheet.text(60, 274, transaction_label(locale, receipt.kind, receipt.delta), 36, INK,
               style="bold", width=670, minimum=22)
    when = receipt.created_at.astimezone(UTC)
    sheet.text(60, 360, f"{when:%d.%m.%Y}   ·   {when:%H:%M} UTC", 30, INK, style="mono")
    sheet.text(921, 65, "C I V I T A S", 24, GOLD, style="bold", anchor="mm")
    sheet.text(921, 333, message(locale, "bank.posted"), 32, PAPER, style="bold", anchor="mm", width=246)
    return sheet.png()


def _plot(sheet, report):
    start, end = report.window.starts_at, report.as_of
    # Old snapshots only have the opening and closing figures.
    values = (report.opening_balance, *(report.daily_balances or (report.closing_balance,)))
    dates = [start] + [start + timedelta(days=i) for i in range(1, len(values)-1)] + [end]
    low, high = min(values), max(values)
    points = [(87 + i*906//(len(values)-1), 284 if low == high else 348 - (amount-low)*128//(high-low))
              for i, amount in enumerate(values)]
    d = sheet.pen
    line = AQUA if values[-1] >= values[0] else SALMON
    tint = "#15505A" if values[-1] >= values[0] else "#603D44"
    area = Image.new("L", sheet.image.size)
    ImageDraw.Draw(area).polygon([*points, (993, 370), (87, 370)], fill=255)
    ramp = Image.linear_gradient("L").resize(sheet.image.size)
    sheet.image.paste(ImageOps.colorize(ramp, tint, INK, blackpoint=72, whitepoint=141), mask=area)
    for y in (218, 268, 318, 368):
        d.line((87, y, 993, y), "#305066")
    for x, _ in points:
        d.line((x, 218, x, 369), "#305066")
    d.line(points, line, width=5, joint="curve")
    show_all = all(len(str(value)) <= 10 for value in values)
    for (x, y), value, date in zip(points, values, dates, strict=True):
        d.ellipse((x-9, y-9, x+9, y+9), fill=INK, outline=line, width=4)
        if show_all:
            sheet.text(x, 396, value, 28, PAPER, style="mono", anchor="mm", width=120, minimum=17)
        sheet.text(x, 436, date.strftime("%d.%m"), 24, MIST, style="mono", anchor="mm")
    if not show_all:
        for x, anchor, value in ((52, "lm", values[0]), (1028, "rm", values[-1])):
            sheet.text(x, 396, value, 26, PAPER, style="mono", anchor=anchor, width=469)
    if end.hour or end.minute or dates[-2].date() == end.date():
        sheet.text(993, 462, f"{end:%H:%M} UTC", 18, MIST, style="mono", anchor="mm")


def treasury(locale, report, symbol):
    """Draw only the public aggregates from a single weekly snapshot."""
    def label(key):
        if locale is not None:
            return message(locale, key)
        return f"{message('ru', key)} / {message('en', key)}"

    limit = report.budget_limit
    height = 766 if limit is not None else 619
    sheet = _Print(Image.new("RGB", (WIDTH, height), INK))
    d = sheet.pen
    for i in range(17):
        d.line([(x, 90+i*5+int(20*sin(x/62+i/7))) for x in range(20, 1061, 4)], "#19384C")
    d.rectangle((14, 14, 1065, height-15), outline="#957F59", width=2)
    for x in (14, 1065):
        for y in (14, height-15):
            d.polygon(((x-7,y),(x,y-7),(x+7,y),(x,y+7)), fill=GOLD)
    sheet.text(51, 58, label("art.report"), 38, GOLD, style="serif", width=617, minimum=24)
    dates = f"{report.window.starts_at:%d.%m.%y} – {report.as_of:%d.%m.%y} UTC"
    sheet.text(1028, 58, dates, 23, MIST, style="mono", anchor="rm", width=342)
    sheet.text(48, 139, _money(report.closing_balance, symbol), 64, PAPER, style="bold", width=563, minimum=17)
    delta = report.closing_balance - report.opening_balance
    sheet.text(1028, 112, label("bank.change"), 23, MIST, anchor="rm", width=396)
    sheet.text(1028, 158, _money(delta, symbol, signed=True), 41, AQUA if delta >= 0 else SALMON,
               style="bold", anchor="rm", width=396, minimum=14)
    _plot(sheet, report)
    d.line((50, 483, 1030, 483), "#34566A", width=2)
    d.line((540, 499, 540, 574), "#34566A", width=2)
    for x, key, amount, color in ((53, "income", report.total_income, AQUA),
                                  (580, "expenses", report.total_expenses, SALMON)):
        sheet.text(x, 518, label("card." + key), 25, color, style="bold", width=450)
        sheet.text(x, 561, _money(amount, symbol), 38, PAPER, style="bold", width=450, minimum=15)
    if limit is not None:
        spent = sum(a.spent for a in report.budget_articles)
        reserved = sum(a.reserved for a in report.budget_articles)
        d.rounded_rectangle((40, 610, 1040, 731), 15, fill="#142F44")
        for x, width, key, value, color in (
            (62, 322, "limit", limit, PAPER), (400, 290, "spent", spent, AQUA),
            (709, 310, "reserved", reserved, GOLD),
        ):
            sheet.text(x, 637, label("bank." + key), 23, color, style="bold", width=width, minimum=17)
            sheet.text(x, 674, _money(value, symbol), 28, PAPER, style="bold", width=width, minimum=10)
        d.rectangle((62, 702, 1018, 713), fill="#426075")
        if limit > 0:
            for amount, color in ((spent + reserved, GOLD), (spent, AQUA)):
                width = min(amount, limit)*957//limit
                if width:
                    d.rectangle((62, 702, 61+width, 713), fill=color)
    return sheet.png()
