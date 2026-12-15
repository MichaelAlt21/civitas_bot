"""Two waterfronts in the same reading order as the six Discord shortcuts."""

from functools import lru_cache
from io import BytesIO
from math import cos, pi, sin
from random import Random

from PIL import Image, ImageDraw

from civitas.app.seasons import Conditions

from .festival_art import air, decorate_centre, precipitation
from .graphics import WIDTH, _font
from .illustration import PAPER, SCALE
from .lighting import heavens, illuminate, lampposts, sky

HEIGHT = 546
INK = "#0A1B30"
SLATE = "#1C3D56"
TEAL = "#227879"
GOLD = "#FFCE80"
BRONZE = "#C77A48"
TERRA = "#B54F39"
CREAM = "#FFE6AE"
MINT = "#82DBC3"


def _sky(p):
    # Concentric engraved lines around the evening sun.
    for r in (91, 97, 116):
        p.oval("#FFC587", 540, 114, r, r, outline=True)
    for a in range(0, 181, 5):
        t = pi * a / 180
        p.line(GOLD, *((540 + r*cos(t), 114 - r*sin(t)) for r in (99, 114 if a % 15 == 0 else 107)))
    p.oval("#FFE0A0", 540, 114, 86, 86)
    for y in range(44, 114, 5):
        span = (86**2 - (114-y)**2)**.5
        p.line("#FFBE76", (540-span, y), (540+span, y))
    for x, y, w in ((-8, 87, 161), (231, 63, 188), (309, 81, 148), (618, 66, 160), (960, 72, 118)):
        p.poly("#FFCA9E", (x, y), (x+w*.3, y-3), (x+w*.46, y-3), (x+w*.56, y-6),
               (x+w*.7, y-6), (x+w*.81, y-2), (x+w, y), (x+w*.4, y+1))
    for x, y, r in ((52, 55, 4), (118, 35, 2), (303, 41, 5), (419, 24, 2),
                    (700, 39, 4), (799, 30, 2), (1023, 45, 5)):
        p.star(x, y, r)
    for x, y in ((351, 87), (371, 71), (399, 80), (727, 80), (745, 68)):
        p.line(SLATE, (x-8, y-3), (x-3, y-2), (x, y+1), (x+5, y-3), (x+9, y-4), width=2)
    for dy, color in ((0, "#AA6470"), (22, "#704D66"), (43, "#3B405F")):
        ridge = [(x, 104 + dy + 12*sin(x/43+dy) + 6*cos(x/15) + 3*sin(x/8)) for x in range(0, WIDTH+1, 6)]
        p.poly(color, *ridge, (WIDTH, 220), (0, 220))


def _skyline(p, base, rng, color, shade):
    x = 0
    while x < WIDTH:
        w = rng.randrange(13, 31)
        y = base - rng.randrange(29, 76)
        p.box(color, x, y, w, base-y)
        p.box(shade, x, y, w//3, base-y)
        p.poly(color, (x-2, y), (x+w*.55, y-rng.randrange(4, 23)), (x+w+2, y))
        for a in range(x+4, x+w-3, 7):
            for b in range(y+5, base, 11):
                if rng.random() < .43:
                    p.box("#E8A568", a, b, 2, 5)
        x += w+1


def _trees(p, x, y, size):
    for dx, factor in ((-16, .55), (12, .73), (0, 1)):
        h = size * factor
        p.oval(INK, x+dx, y-h/2, 12*factor, h/2)
        p.oval("#12505B", x+dx-2, y-h*.57, 9*factor, h*.42)
        p.line("#44948A", (x+dx-5, y-h*.40), (x+dx, y-h*.92))


def _river(p, phase):
    p.box("#123550", 0, 231, WIDTH, 188)
    for y, col in ((239, "#448591"), (259, "#286276"), (285, "#174760")):
        p.box(col, 0, y, WIDTH, 26)
    rng = Random(17)
    for _ in range(440):
        x, y = rng.randrange(WIDTH), rng.randrange(241, 324)
        tone = rng.choice(("#479098", "#83C3B1", "#0F304D", "#216375"))
        if abs(x-540) < rng.randrange(20, 159):
            tone = rng.choice(("#8BCBE8", MINT, PAPER) if phase in ("day", "night") else (GOLD, "#E2855B", PAPER))
        if phase == "night" and min(abs(x-u) for u in (90, 180, 270, 810, 900, 990)) < 16:
            tone = GOLD
        p.box(tone, x, y, rng.randrange(3, 39), rng.choice((.5, 1, 2)))
    # Arched stone approaches at each end leave a shipping lane in the centre.
    for x in (0, 810):
        for i in range(3):
            a = x + 45 + 90*i
            arch = [(a+42*cos(t*pi/30), 293-31*sin(t*pi/30)) for t in range(31)]
            p.poly(INK, (a-46, 251), (a+46, 251), (a+46, 300), *arch, (a-46, 300))
            p.line(BRONZE, *arch, width=2)
            p.box(INK, a-50, 293, 11, 10)
        p.box(INK, x, 247, 270, 8)
        p.box(GOLD, x, 247, 270, 2)
        for a in range(x, x+271, 45):
            p.line(INK, (a, 246), (a, 235), width=3)
            p.oval(GOLD, a, 234, 3, 4)
    for x, y, k in ((347, 307, 1), (711, 294, .75)):
        p.poly(INK, (x-33*k, y), (x+36*k, y), (x+25*k, y+7), (x-25*k, y+7))
        p.line(INK, (x, y), (x, y-53*k), width=2)
        p.poly(CREAM, (x-3, y-48*k), (x-26*k, y-6), (x-3, y-5))
        p.poly("#ED9867", (x+3, y-39*k), (x+25*k, y-8), (x+3, y-5))
        p.line(PAPER, (x-30*k, y+9), (x+37*k, y+9))


def _houses(p, x):
    for dx, y, wall, roof in ((-75, 99, "#F6B76A", TERRA), (73, 94, "#EF9866", SLATE), (0, 64, CREAM, TEAL)):
        a = x + dx
        p.box(INK, a-39, y+16, 78, 199-y)
        p.box(wall, a-34, y+20, 62, 172-y)
        p.box(BRONZE, a+23, y+20, 6, 172-y)
        p.box(INK, a+15, y-11, 10, 30)
        p.poly(roof, (a-45, y+27), (a, y-19), (a+42, y+27))
        p.line(INK, (a-45, y+27), (a, y-19), (a+42, y+27), width=6)
        p.line(GOLD, (a-45, y+24), (a, y-22), (a+42, y+24), width=2)
        p.oval(INK, a, y+8, 8, 8)
        p.oval(GOLD, a, y+8, 5, 5)
        p.box(INK, a-43, y+24, 86, 5)
        for b in range(y+36, 178, 31):
            for col in (-26, -7, 12):
                p.box(INK, a+col, b, 11, 19)
                p.box(roof, a+col+2, b+3, 7, 12)
                p.box(CREAM, a+col+1, b+2, 3, 10)
            p.box(INK, a-36, b+20, 66, 3)


def _columns(p, x, base, w, h, count):
    p.box(INK, x-w, base-h, 2*w, h)
    for i in range(count):
        a = x-w+11 + (2*w-22)*i/(count-1)
        p.box(BRONZE, a-8, base-h, 16, h)
        p.box(CREAM, a-8, base-h, 10, h)
        p.box(PAPER, a-8, base-h, 3, h)
        for b in (base-h, base-8):
            p.box(BRONZE, a-12, b, 24, 7)
            p.box(CREAM, a-12, b, 24, 3)
    for j in range(3):
        p.box(GOLD, x-w-5*j-4, base+5*j, 2*w+10*j+8, 2)


def _bank(p, x):
    _columns(p, x, 177, 100, 68, 6)
    p.poly(INK, (x-128, 100), (x, 42), (x+128, 100))
    p.line(CREAM, (x-128, 100), (x, 42), (x+128, 100), width=5)
    p.line(BRONZE, (x-101, 97), (x, 52), (x+101, 97), width=2)
    p.box(GOLD, x-119, 97, 238, 11)
    p.box(BRONZE, x-119, 101, 238, 4)
    p.oval(INK, x, 76, 24, 24)
    p.oval(GOLD, x, 76, 20, 20)
    p.oval(BRONZE, x, 76, 17, 17, outline=True)
    # The in-game currency sign on the pediment.
    p.oval(INK, x, 76, 10, 11)
    p.oval(GOLD, x, 76, 6, 7)
    p.box(GOLD, x+3, 71, 9, 10)
    p.line(INK, (x-4, 90), (x+4, 62), width=3)


def _workshop(p, x):
    for a, h in ((x+60, 113), (x+94, 92)):
        p.poly(INK, (a-13, 165), (a-8, 165-h), (a+8, 165-h), (a+13, 165))
        p.box(TERRA, a-6, 166-h, 8, h)
        p.box(GOLD, a-11, 165-h, 22, 4)
        p.box(CREAM, a-8, 177-h, 15, 7)
    for a in (x-126, x-61, x+4, x+69):
        p.poly(INK, (a, 142), (a+63, 104), (a+63, 198), (a, 198))
        p.line(GOLD, (a, 142), (a+63, 104), width=4)
        p.box(TERRA, a+2, 144, 60, 50)
        for dx in (8, 25, 42):
            p.box(INK, a+dx, 151, 13, 28)
            p.box(GOLD, a+dx+2, 154, 7, 17)
            p.box(INK, a+dx, 160, 13, 2)
    a = x-23
    p.box(INK, a-32, 78, 64, 115)
    p.box(TEAL, a-27, 83, 51, 108)
    p.poly(INK, (a-41, 79), (a-18, 58), (a, 33), (a+18, 58), (a+41, 79))
    p.box(GOLD, a-39, 77, 78, 4)
    p.star(a, 34, 7, GOLD)
    p.oval(INK, a, 110, 25, 25)
    p.oval(CREAM, a, 110, 20, 20)
    p.line(INK, (a-10, 103), (a, 110), (a+7, 97), width=3)
    for dx in range(-20, 21, 16):
        p.box(INK, a+dx, 144, 8, 40)


def _market(p, x):
    p.box(INK, x-108, 380, 216, 80)
    for a in (x-102, x-44, x+41, x+98):
        p.box(BRONZE, a, 386, 8, 67)
        p.box(GOLD, a, 386, 3, 67)
    for i in range(-5, 6):
        a = x+22*i
        color = TERRA if i % 2 else CREAM
        p.poly(color, (x+16*i-8, 333), (x+16*i+8, 333), (a+11, 383), (a-11, 383))
        p.d.pieslice(p._xy(((a-11, 369), (a+11, 397))), 0, 180,
                     fill="#9B3834" if i % 2 else "#ECB078")
    p.box(INK, x-94, 325, 188, 9)
    p.box(GOLD, x-94, 325, 188, 3)
    for a, fruit in ((x-71, "#F3794A"), (x-24, GOLD), (x+24, MINT), (x+71, "#EE674C")):
        for row in range(3):
            for i in range(4-row):
                p.oval(fruit, a+10*i-15+5*row, 438-9*row, 5, 5)
        p.box(BRONZE, a-22, 439, 44, 16)
        p.box(GOLD, a-22, 439, 44, 3)
        p.box("#914B34", a-22, 448, 44, 2)


def _capitol(p, x):
    p.box(INK, x-3, 268, 6, 55)
    p.oval(GOLD, x, 268, 5, 5)
    p.box(INK, x-13, 289, 26, 27)
    for a in (-8, 0, 8):
        p.box(GOLD, x+a-2, 293, 4, 19)
    p.oval(INK, x, 368, 72, 66)
    p.oval(TEAL, x, 368, 67, 62)
    for w in (18, 40, 57, 68):
        p.oval(GOLD, x, 368, w, 63, outline=True)
    p.box(INK, x-78, 358, 156, 15)
    p.box(CREAM, x-78, 358, 156, 4)
    _columns(p, x, 445, 112, 55, 8)
    p.poly(INK, (x-134, 389), (x, 351), (x+134, 389))
    p.line(GOLD, (x-134, 389), (x, 351), (x+134, 389), width=5)
    p.box(CREAM, x-127, 387, 254, 6)
    p.star(x, 374, 11, GOLD)


def _court(p, x):
    _columns(p, x, 445, 100, 41, 6)
    p.box(INK, x-120, 388, 240, 17)
    p.box(CREAM, x-120, 388, 240, 5)
    for a in (x-105, x+105):
        p.box(INK, a-10, 324, 20, 66)
        p.box(GOLD, a-6, 328, 9, 60)
        p.box(CREAM, a-15, 319, 30, 8)
        p.oval(GOLD, a, 311, 6, 7)
    for width, col in ((10, INK), (5, GOLD)):
        p.line(col, (x, 288), (x, 388), width=width)
        p.line(col, (x-76, 309), (x, 301), (x+76, 309), width=width)
    for a in (x-62, x+62):
        for width, col in ((6, INK), (2, GOLD)):
            p.line(col, (a-30, 355), (a, 309), (a+30, 355), width=width)
        p.d.pieslice(p._xy(((a-32, 332), (a+32, 378))), 0, 180, fill=INK)
        p.d.arc(p._xy(((a-32, 332), (a+32, 378))), 0, 180, fill=GOLD, width=2*SCALE)
        p.box(GOLD, a-32, 354, 64, 4)
    p.oval(INK, x, 301, 12, 12)
    p.star(x, 301, 10, GOLD)


_LANDMARKS = (_houses, _bank, _workshop, _market, _capitol, _court)


def _plaque(draw, x, y, number, title):
    draw.rounded_rectangle((x-158, y-32, x+158, y+32), 13, fill=INK, outline=GOLD, width=2)
    draw.ellipse((x-148, y-24, x-100, y+24), fill=GOLD)
    draw.text((x-124, y), f"{number:02}", font=_font("bold", 28), fill=INK, anchor="mm")
    size = 36
    while size > 22 and _font("bold", size).getlength(title) > 234:
        size -= 1
    draw.text((x+27, y-1), title, font=_font("bold", size), fill=PAPER, anchor="mm")


@lru_cache(maxsize=8)
def atlas(labels: tuple[tuple[int, str], ...], state=(), locale="en", districts=None, phase="evening",
          scene=Conditions()) -> bytes:
    """Cache only localized shortcuts and public construction stages."""
    p = sky(HEIGHT, 150, phase)
    if phase == "evening":
        _sky(p)
    else:
        heavens(p, phase, 361, 103 if phase == "morning" else 67, 37)
    air(p, scene, phase)
    rng = Random(74)
    _skyline(p, 199, rng, "#263958", "#192944")
    _river(p, phase)
    _skyline(p, 418, rng, "#134254", "#102D44")
    p.box(INK, 0, 418, WIDTH, 136)
    for y in (201, 451):
        for x in (32, 337, 394, 690, 740, 1048):
            _trees(p, x, y, rng.randrange(58, 99))
        p.box(INK, 0, y-10, WIDTH, 36)
        p.box(BRONZE, 0, y-10, WIDTH, 2)
    for index, _ in labels:
        _LANDMARKS[index](p, 196 + index%3*344)
    if phase in ("night", "evening"):
        for baseline in (190, 443):
            lampposts(p, (41, 345, 390, 690, 735, 1039), baseline)
        if any(i == 0 for i, _ in labels):
            for x, y in ((121, 99), (269, 94), (196, 64)):
                for b in range(y+36, 178, 31):
                    for col in (-26, -7, 12):
                        p.box(GOLD, x+col+2, b+3, 7, 12)
                        p.box(PAPER, x+col+2, b+3, 3, 12)
    decorate_centre(p, scene, phase, {i for i, _ in labels})
    image = p.image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    illuminate(image, phase, 452)
    precipitation(image, scene, phase, 452)
    draw = ImageDraw.Draw(image)
    for index, title in labels:
        _plaque(draw, 196 + index%3*344, 213 + index//3*275, index+1, title)
    if state:
        from .waterfront import overview
        strip = overview(locale, state, phase, scene)
        combined = Image.new("RGB", (WIDTH, 535 + strip.height + 12), INK)
        combined.paste(image)
        combined.paste(strip, (0, 535))
        image, draw = combined, ImageDraw.Draw(combined)
        draw.line((0, 534, WIDTH, 534), GOLD, 2)
    if districts and (districts.towers or districts.monuments):
        from .district_art import skyline
        strip = skyline(locale, districts, phase, scene)
        base = image.height-11
        combined = Image.new("RGB", (WIDTH, base+strip.height+12), INK)
        combined.paste(image)
        combined.paste(strip, (0, base))
        image, draw = combined, ImageDraw.Draw(combined)
        draw.line((0, base, WIDTH, base), GOLD, 2)
    draw.rectangle((0, 0, WIDTH-1, image.height-1), outline=INK, width=12)
    draw.rectangle((12, 12, WIDTH-13, image.height-13), outline=GOLD)
    for x in (12, WIDTH-13):
        for y in (12, image.height-13):
            draw.polygon(((x-6, y), (x, y-6), (x+6, y), (x, y+6)), fill=GOLD)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
