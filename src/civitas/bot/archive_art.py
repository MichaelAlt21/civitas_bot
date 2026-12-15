"""Uncached presidential portraits and a seal showing public progress only."""

from datetime import UTC
from math import cos, pi, sin

from PIL import Image

from .city_art import GOLD, INK, MINT
from .graphics import WIDTH, _Print, _photo
from .illustration import PAPER
from .localization import message
from .portraits import Portrait

PANEL = "#132D45"
RULE = "#996D42"


def _frame(height, title, mark):
    sheet = _Print(Image.new("RGB", (WIDTH, height), INK))
    pen = sheet.pen
    pen.rectangle((12, 12, 1067, height-13), outline=GOLD, width=2)
    pen.rectangle((18, 18, 1061, height-19), outline=RULE)
    for x in (15, 1064):
        for y in (15, height-16):
            pen.polygon(((x, y-8), (x+8, y), (x, y+8), (x-8, y)), GOLD)
    sheet.text(44, 60, "C I V I T A S", 20, GOLD, style="bold")
    sheet.text(540, 60, title, 43, PAPER, style="serif", anchor="mm", width=630, minimum=30)
    sheet.text(1036, 60, mark, 23, GOLD, style="mono", anchor="rm", width=165)
    pen.line((37, 100, 1043, 100), RULE, 2)
    return sheet


def term_status(term, now):
    if term.impeached:
        return "gallery.early"
    return "gallery.active" if now < term.end else "gallery.ended"


def gallery_card(loc, terms, people, page, now):
    sheet = _frame(134+178*len(terms), message(loc, "ui.gallery"), f"—  {page:02}  —")
    pen = sheet.pen
    for index, term in enumerate(terms):
        y = 198+178*index
        person = people.get(term.president)
        title = person.name if person else message(loc, "chronicle.term", id=str(term.id))
        pen.rounded_rectangle((36, y-83, 1044, y+83), 12, fill=PANEL)
        for i in range(32):
            a = i*pi/16
            pen.line([(122+r*cos(a), y+r*sin(a)) for r in (68, 74 if i%4 else 79)], GOLD, 2)
        _photo(sheet, 122, y, 59, person or Portrait(str(term.id)), GOLD)
        status = term_status(term, now)
        color = {"gallery.early": "#FFA787", "gallery.active": MINT, "gallery.ended": GOLD}[status]
        sheet.text(221, y-45, title, 36, PAPER, style="serif", width=537, minimum=26)
        sheet.text(1015, y-45, message(loc, status).upper(), 20, color, style="bold", anchor="rm", width=243)
        dates = "  —  ".join(at.astimezone(UTC).strftime("%d.%m.%Y") for at in (term.start, term.end))
        sheet.text(221, y+2, dates, 23, GOLD, style="mono")
        sheet.text(1015, y+2, f"{message(loc, 'gallery.openings')}  ·  {len(term.openings)}",
                   21, PAPER, style="bold", anchor="rm", width=354)
        names = "  ·  ".join(message(loc, "city."+key.value) for key in term.openings)
        sheet.text(221, y+46, names or message(loc, "gallery.none"), 22, MINT, width=795, minimum=19)
    return sheet.png()


def capsule_card(loc, number, elapsed, total, status):
    sheet = _frame(336, message(loc, "ui.capsules"), f"№ {number}")
    d = sheet.pen
    opened = elapsed == total
    d.rounded_rectangle((67, 157, 287, 276), 8, fill="#E3AF6D", outline=GOLD, width=3)
    d.polygon(((69, 274), (177, 191), (285, 274)), PAPER)
    d.polygon(((68, 158), (177, 116 if opened else 235), (286, 158)), "#FFDC95")
    d.line(((69, 158), (177, 235), (285, 158)), RULE, 3)
    if opened:
        d.rectangle((93, 144, 261, 202), fill=PAPER, outline=GOLD, width=3)
        for y in (160, 174, 188):
            d.line((110, y, 242, y), RULE, 2)
    else:
        for radius, col in ((29, "#8A2C3E"), (25, "#EB7455"), (22, "#AA3144")):
            d.ellipse((177-radius, 222-radius, 177+radius, 222+radius), fill=col)
        d.polygon([(177+r*cos(i*pi/5-pi/2), 222+r*sin(i*pi/5-pi/2))
                   for i, r in enumerate((17, 8)*5)], fill=GOLD)
    sheet.text(350, 165, status, 37, MINT if opened else GOLD, style="bold", width=652)
    d.line((374, 245, 993, 245), RULE, 3)
    for i in range(total+1):
        x = 374+619*i//total
        col = MINT if i <= elapsed else GOLD
        d.ellipse((x-19, 226, x+19, 264), fill=col if i <= elapsed else PANEL, outline=col, width=2)
        sheet.text(x, 245, str(i), 21, INK if i <= elapsed else GOLD, style="bold", anchor="mm")
    return sheet.png()
