"""Illustrated mandate cards. Only the empty, language-independent scenery is cached."""

from datetime import UTC
from functools import lru_cache
from io import BytesIO
from math import cos, pi, sin

from PIL import Image, ImageDraw, ImageOps

from civitas.app.agenda import Mandate

from .graphics import WIDTH, _font
from .illustration import PAPER, SCALE, Canvas
from .localization import message

HEIGHT = 410
_X = 816
GOLD = "#F4C078"
# Ink, midtone, sky, horizon, highlight. The accent is shared with the Discord embed.
PALETTE = {
    "president": ("#0D1F39", "#26496A", "#355884", "#F09261", "#FFD086"),
    "senator": ("#082A31", "#14615F", "#23827A", "#E4CD83", "#92E9CA"),
    "judge": ("#2B162B", "#71374C", "#874158", "#EA865A", "#FFB497"),
}


class _Plate(Canvas):
    def __init__(self, office):
        self.ink, self.mid, sky, horizon, self.accent = PALETTE[office]
        self.size = (WIDTH * SCALE, HEIGHT * SCALE)
        ramp = Image.linear_gradient("L").resize(self.size)
        super().__init__(ImageOps.colorize(ramp, sky, horizon, whitepoint=190))

    def sky(self):
        for r in (148, 158, 181, 185):
            self.oval(GOLD, _X, 206, r, r, outline=True)
        for angle in range(0, 360, 6):
            t = angle*pi/180
            self.line(GOLD, *[(_X+r*cos(t), 206+r*sin(t)) for r in (159, 177 if angle % 30 == 0 else 168)])
        self.oval("#FFDB91", _X, 206, 139, 139)
        for y in range(113, 280, 7):
            half = (139**2 - (y-206)**2)**.5
            self.line("#F5AC65", (_X-half, y), (_X+half, y), width=1.5)
        for x, y, r in ((578, 121, 4), (624, 61, 7), (684, 38, 3), (1007, 85, 6), (967, 49, 3), (1039, 144, 3)):
            self.star(x, y, r)
        for x, y, length in ((555, 166, 169), (614, 149, 81), (915, 126, 159), (982, 113, 60)):
            self.poly(PAPER, (x, y), (x+length*.52, y-4), (x+length*.62, y-4),
                      (x+length*.74, y-1), (x+length, y+1), (x+length*.32, y+2))
        for h, color in ((0, self.mid), (64, self.ink)):
            edge = [(x, 222+h+16*sin(x/55)+10*cos(x/13)) for x in range(420, WIDTH+20, 13)]
            self.poly(color, *edge, (WIDTH, HEIGHT), (420, HEIGHT))

    def column(self, x, y, width, height):
        w = width
        self.box("#AC724E", x-w/2, y, w, height)
        self.box(GOLD, x-w/2, y, w*.68, height)
        self.box(PAPER, x-w/2, y, w*.25, height)
        for dx in (0, .25):
            self.line("#B17A55", (x+w*dx, y+6), (x+w*dx, y+height-6))
        for dy in (0, height-5):
            self.box(GOLD, x-w*.72, y+dy, w*1.44, 5)
            self.box(PAPER, x-w*.8, y+dy, w*1.6, 2)

    def steps(self, y, half_width, count):
        for i in range(count):
            w = half_width + 9*i
            self.box(self.mid, _X-w, y+8*i, 2*w, 8)
            self.box(GOLD, _X-w, y+8*i, 2*w, 2)

    def cypress(self, x, y, height):
        w = height*.115
        self.poly(self.ink, (x, y-height), (x+w, y-height*.3), (x+w*.7, y),
                  (x-w*.7, y), (x-w, y-height*.3))
        self.line(self.mid, (x-1, y-height*.83), (x-w*.8, y-height*.3), (x-w*.4, y-4), width=2)


def _presidency(p):
    x = _X
    # The lantern and ribbed dome rise behind the central portico.
    p.line(PAPER, (x, 37), (x, 96), width=2)
    p.oval(GOLD, x, 37, 3, 3)
    p.box(p.ink, x-9, 65, 18, 27)
    p.box(GOLD, x-6, 68, 4, 20)
    p.box(GOLD, x+2, 68, 4, 20)
    p.poly(p.ink, (x-14, 66), (x, 50), (x+14, 66))
    p.box(PAPER, x-13, 64, 26, 2)
    p.oval(p.mid, x, 156, 78, 75)
    for k in range(-3, 4):
        p.line(GOLD, *((x+25*k*sin(t*pi/80), 156-75*cos(t*pi/80)) for t in range(41)), width=2)
    p.box(p.ink, x-79, 153, 158, 78)
    for i in range(-4, 5):
        p.column(x+17*i, 159, 7, 45)
    p.box(GOLD, x-85, 152, 170, 6)
    p.box(PAPER, x-87, 151, 174, 2)
    # The two wings share the same colonnade and illuminated windows.
    for side in (-1, 1):
        cx = x+side*158
        p.box(p.mid, cx-68, 222, 136, 95)
        p.box(p.ink, cx-72, 209, 144, 20)
        for i in range(-3, 4):
            p.column(cx+i*20, 228, 7, 80)
            p.box(GOLD, cx+i*20+8, 259, 5, 20)
        for y in (211, 220, 225, 301, 307):
            p.box(GOLD, cx-72, y, 144, 2)
        for i, h in enumerate((76, 111, 60)):
            p.cypress(x+side*(188+i*24), 319, h)
    p.box(p.ink, x-109, 219, 218, 85)
    for i in (-3, -2, -1, 1, 2, 3):
        p.column(x+31*i, 222, 15, 81)
    p.oval(p.mid, x, 266, 17, 18)
    p.box(p.mid, x-17, 266, 34, 37)
    p.line(GOLD, (x, 257), (x, 303))
    p.box(GOLD, x-117, 213, 234, 10)
    p.poly(p.ink, (x-123, 214), (x, 168), (x+123, 214))
    p.line(PAPER, (x-123, 214), (x, 168), (x+123, 214), width=5)
    p.line(GOLD, (x-87, 207), (x, 176), (x+87, 207), (x-87, 207), width=2)
    p.star(x, 195, 10, GOLD)
    p.steps(303, 116, 5)
    p.box(p.ink, 450, 343, 630, 67)
    for i in range(8):
        y = 349 + 6*i
        w = 95-i*8
        for dx in (-174, 0, 164):
            length = w if not dx else w*.75
            left = x + dx + sin(i*3+dx)*22
            p.line(p.mid if dx or i%3 else GOLD, (left-length, y), (left+length, y), width=2)


def _senate(p):
    # Sweeping galleries behind the three chairs of the chamber.
    for x in (638, 994):
        p.cypress(x, 264, 116)
    for i in range(-7, 8):
        offset = 33*i
        height = 133 + i*i*1.35
        p.column(_X+offset, 269-height, 16, height)
    for dy, color, width in ((-17, p.ink, 35), (-33, PAPER, 4), (-26, GOLD, 2),
                                           (-9, GOLD, 5), (-3, p.ink, 4)):
        p.line(color, *((_X+t, 136+dy-1.35*(t/33)**2) for t in range(-255, 256)), width=width)
    for x in range(-238, 246, 11):
        p.box(GOLD, _X+x, 115-1.35*(x/33)**2, 4, 8)
    for h, color in ((240, p.mid), (264, p.ink), (289, p.mid), (316, p.ink)):
        edge = [(_X+t, h-48*(t/260)**2) for t in range(-270, 271, 2)]
        p.poly(color, *edge, (1086, HEIGHT), (546, HEIGHT))
        p.line(GOLD, *edge, width=3)
        p.line(GOLD, *((x, y+6) for x, y in edge))
    for i in (-1, 1, 0):
        x, y = _X+i*119, 205+abs(i)*36
        p.poly(p.ink, (x-43, y+84), (x-46, y+6), (x, y-8), (x+46, y+6), (x+43, y+84))
        p.line(GOLD, (x-43, y+84), (x-46, y+6), (x, y-8), (x+46, y+6), (x+43, y+84), width=4)
        p.box(p.mid, x-36, y+14, 72, 66)
        p.star(x, y+43, 16)
        p.box(p.ink, x-58, y+73, 116, 48)
        p.box(GOLD, x-60, y+72, 120, 8)
        p.box(PAPER, x-60, y+72, 120, 3)
        p.line(GOLD, (x-47, y+91), (x+47, y+91))
        for dx in (-52, 52):
            p.line(GOLD, (x+dx, y+88), (x+dx, y+114), width=2)
    for dy in (0, 8, 16):
        p.line(GOLD, *((_X+t, 366+dy-42*(t/260)**2) for t in range(-270, 271, 2)), width=2)


def _court(p):
    x = _X
    for side in (-1, 1):
        for i, h in enumerate((206, 250, 292)):
            p.column(x+side*(181+36*i), 328-h, 24, h)
        p.line(GOLD, (x+side*157, 121), (x+side*265, 0), width=10)
    p.steps(310, 109, 10)
    p.box(p.mid, x-78, 285, 156, 25)
    p.box(p.ink, x-69, 294, 138, 12)
    p.box(GOLD, x-84, 285, 168, 5)
    # Balanced beam, centre spindle and two suspended pans in silhouette.
    p.poly(p.ink, (x, 64), (x+11, 98), (x+7, 240), (x+28, 277),
           (x+52, 285), (x-52, 285), (x-28, 277), (x-7, 240), (x-11, 98))
    p.line(GOLD, (x-3, 132), (x-3, 241), (x-20, 275), width=3)
    p.line(p.ink, (x-120, 118), (x-94, 124), (x, 107), (x+94, 124), (x+120, 118), width=12)
    for side in (-1, 1):
        cx = x+side*105
        p.oval(p.ink, cx, 124, 8, 8)
        for dx in (-48, 0, 48):
            p.line(p.ink, (cx, 123), (cx+dx, 216), width=3)
        p.d.pieslice(p._xy(((cx-51, 181), (cx+51, 252))), 0, 180, fill=p.ink)
        p.box(GOLD, cx-54, 213, 108, 4)
        p.line(p.ink, (cx-55, 213), (cx+55, 213), width=3)
    p.oval(p.ink, x, 109, 21, 21)
    p.oval(GOLD, x, 109, 15, 15, outline=True)
    p.star(x, 109, 11)
    p.star(x, 52, 12)


@lru_cache(maxsize=3)
def _backdrop(office):
    p = _Plate(office)
    p.sky()
    {"president": _presidency, "senator": _senate, "judge": _court}[office](p)
    # Fade the scene into a quiet field behind the text.
    fade = Image.linear_gradient("L").rotate(90).point(
        lambda i: max(0, min(255, (i-130)*4.7))
    ).resize(p.size)
    image = Image.composite(p.image, Image.new("RGB", p.size, p.ink), fade)
    p.d = ImageDraw.Draw(image)
    p.d.rectangle((0, 0, image.width-1, image.height-1), outline=p.ink, width=19*SCALE)
    p.line(p.accent, (19, 19), (WIDTH-19, 19), (WIDTH-19, HEIGHT-19), (19, HEIGHT-19), (19, 19))
    for x in (19, WIDTH-19):
        for y in (19, HEIGHT-19):
            p.star(x, y, 8, p.accent)
    return image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)


def office_card(locale: str, term: Mandate) -> bytes:
    image = _backdrop(term.office).copy()
    d = ImageDraw.Draw(image)
    ink, mid, _, _, accent = PALETTE[term.office]

    def text(x, y, value, style, size, color, anchor="lm"):
        d.text((x, y), value, font=_font(style, size), fill=color, anchor=anchor)

    text(59, 73, "C I V I T A S", "bold", 24, accent)
    d.line((241, 62, 241, 85), accent, width=2)
    text(263, 73, message(locale, "office.desk"), "bold", 23, PAPER)
    title = message(locale, "office." + term.office)
    size = 67
    while size > 40 and _font("serif", size).getlength(title) > 520:
        size -= 1
    text(56, 153, title, "serif", size, PAPER)
    text(59, 240, message(locale, "office.elapsed"), "bold", 28, PAPER)
    text(535, 240, f"{term.elapsed_percent}%", "bold", 32, accent, "rm")
    d.rounded_rectangle((60, 274, 535, 287), 6, fill=mid)
    end = 60 + 475 * term.elapsed_percent // 100
    if end > 60:
        d.rounded_rectangle((60, 274, end, 287), min(6, (end-60)//2), fill=accent)
    for x, value, anchor in ((60, term.starts_at, "lm"), (535, term.ends_at, "rm")):
        text(x, 327, value.astimezone(UTC).strftime("%d.%m.%Y"), "mono", 27, PAPER, anchor)
    text(298, 327, "UTC", "mono", 20, accent, "mm")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
