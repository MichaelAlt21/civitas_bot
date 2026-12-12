"""An engraved, reusable background for the private in-game citizen card."""

from functools import lru_cache
from math import cos, pi, sin

from PIL import Image, ImageOps

from .illustration import SCALE, Canvas

INK = "#102940"
TEAL = "#0B5158"
FOIL = "#FFCF84"
IVORY = "#FBF3DD"
PHOTO = (192, 282)
STAMP = (298, 392)


def _rosette(p, x, y, radius, color, waves):
    # Offset loops form the woven edge of a banknote-style medallion.
    for layer in range(16):
        points = []
        for step in range(721):
            t = step*pi/360
            r = radius*(.91 + .09*cos(t*waves + layer*pi/8))
            points.append((x + r*cos(t), y + r*sin(t)))
        p.line(color, *points, width=.8)


def _engraving(p):
    # The paper remains pale behind the name and registry details.
    for j in range(47):
        p.line("#DEDDC5", *((x, 118 + j*9 + 8*sin(x/47 + j/7) + 5*cos(x/21 - j/3))
                             for x in range(348, 1075, 5)), width=.55)
    _rosette(p, 1007, 254, 153, "#D6DCC7", 19)
    _rosette(p, 1007, 254, 112, "#D6DCC7", 19)
    p.box(TEAL, 0, 100, 365, 446)
    for j in range(32):
        p.line("#247274", *((j*11 + 12*sin(y/32+j/4), y) for y in range(100, 547, 4)), width=.8)
    for x, tone in ((353, "#5A9490"), (359, FOIL), (365, "#956632"), (371, "#C5AD72")):
        p.box(tone, x, 100, 1.5, 444)
    x, y = PHOTO
    _rosette(p, x, y, 167, FOIL, 24)
    p.oval(INK, x, y, 137, 137)
    for r, tone in ((136, FOIL), (130, "#76B3AA"), (125, FOIL)):
        p.oval(tone, x, y, r, r, outline=True)
    for i in range(60):
        a = i*pi/30
        p.line(FOIL, *((x+r*cos(a), y+r*sin(a)) for r in (126, 135 if i%5 == 0 else 130)))
    for x, y, r in ((50, 145, 9), (330, 145, 9), (58, 414, 8), (44, 433, 4)):
        p.star(x, y, r, FOIL)


def _waterfront(p):
    # Far bank, then the dome and the arches along the quay.
    for j, color in enumerate(("#D8D7B9", "#B7CCB9", "#89B2A8")):
        edge = [(x, 466 + j*13 + 9*sin(x/39+j) + 3*cos(x/13)) for x in range(366, 1085, 4)]
        p.poly(color, *edge, (1080, 546), (366, 546))
    p.oval("#F6C679", 890, 482, 53, 53)
    for x in range(379, 1070, 17):
        y = 485 + 8*sin(x/5) + 7*cos(x/13)
        p.box("#548888", x, y, 15, 35)
        p.poly("#548888", (x-2, y), (x+8, y-9), (x+17, y))
        for a in (x+3, x+9):
            p.box(IVORY, a, y+3, 2, 6)
    for x in (792, 819, 962, 989):
        p.oval(TEAL, x, 481, 7, 25)
        p.box(TEAL, x-2, 483, 4, 23)
    p.line(INK, (890, 418), (890, 445), width=2)
    p.box(TEAL, 884, 432, 12, 13)
    p.oval(TEAL, 890, 470, 35, 32)
    for r in (10, 25):
        p.oval("#80AA95", 890, 470, r, 32, outline=True)
    p.box(INK, 851, 462, 78, 6)
    p.poly(INK, (831, 482), (890, 459), (949, 482))
    p.box(TEAL, 839, 482, 102, 24)
    for a in range(844, 942, 14):
        p.box(IVORY, a, 482, 5, 21)
    p.box(INK, 366, 501, 714, 5)
    for x in range(396, 1120, 60):
        p.box(TEAL, x-30, 506, 60, 22)
        p.oval("#8BB5AB", x, 528, 24, 18)
    p.box(INK, 366, 523, 714, 24)


def _border(p):
    p.box(INK, 0, 0, 1080, 109)
    for j in range(15):
        p.line("#224158", *((x, 59 + j*2 + 16*sin(x/104 + j/10))
                            for x in range(10, 1075, 5)), width=.85)
    p.box(FOIL, 0, 105, 1080, 3)
    p.box("#80542E", 0, 108, 1080, 1)
    p.d.rectangle((0, 0, p.image.width-1, p.image.height-1), outline=INK, width=15*SCALE)
    p.d.rectangle(p._xy(((14, 14), (1065, 531))), outline=FOIL, width=SCALE)
    for x in (14, 1065):
        for y in (14, 531):
            p.star(x, y, 10, FOIL)
    for x, size in ((66, 20), (45, 7), (87, 7)):
        p.star(x, 60, size, FOIL)


@lru_cache(maxsize=1)
def _template():
    ramp = Image.linear_gradient("L").rotate(90).resize((1080*SCALE, 546*SCALE))
    p = Canvas(ImageOps.colorize(ramp, "#E3E2CC", IVORY, mid="#FFFAEB", midpoint=142))
    _engraving(p)
    _waterfront(p)
    _border(p)
    return p.image.resize((1080, 546), Image.Resampling.LANCZOS)


def identity_paper() -> Image.Image:
    return _template().copy()
