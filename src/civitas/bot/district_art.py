"""The skyline uses public silhouettes. Portraits only live in the requested gallery."""

from math import cos, pi, sin
from random import Random

from PIL import Image

from civitas.app.districts import Facade
from civitas.app.seasons import Conditions
from .festival_art import air, garland, precipitation

from .city_art import BRONZE, CREAM, GOLD, INK, MINT, _trees
from .graphics import WIDTH, _Print, _photo
from .illustration import PAPER, SCALE
from .lighting import heavens, illuminate, sky
from .localization import message

COLOURS = {
    Facade.JADE: ("#163F4D", "#257C80", "#82EDDC"),
    Facade.AMBER: ("#60323B", "#B2563C", "#FFD181"),
    Facade.SAPPHIRE: ("#202F57", "#415D9C", "#A7D8FF"),
}


def _sky(height, base, phase, scene):
    p = sky(height, base, phase, sunset=("#121F3B", "#935C7B", "#FFB976"))
    rng = Random(349)
    heavens(p, phase, 715, base*(.64 if phase == "morning" else .4), 37, celestial=height > 235)
    air(p, scene, phase, fireworks=False)
    for x in range(0, WIDTH, 23):
        h = rng.randint(23, base//2)
        p.box("#39334F", x, base-h, 23, h)
        p.box("#23314D", x, base-h, 6, h)
        for y in range(base-h+7, base, 11):
            p.box(GOLD if phase == "night" and (x+y)%3 else BRONZE, x+9, y, 4, 5)
    p.box(INK, 0, base, WIDTH, height-base)
    return p


def _tower(p, x, base, facade, level, k=1, decor=()):
    shadow, glass, neon = COLOURS[facade]
    top = base - (96 + 40*level)*k

    def block(mid, y, half, height):
        p.box(INK, mid-half-3*k, y-3*k, 2*half+6*k, height+3*k)
        p.box(glass, mid-half, y, 2*half, height)
        p.box(shadow, mid+half*.24, y, half*.76, height)
        for i in range(1, int(height/(13*k))):
            v = y+i*13*k
            p.box(INK, mid-half, v, 2*half, 8*k)
            for j in range(7):
                col = neon if (j+i*3) % 7 < 3 else glass
                if (j*17+i*9) % 13 == 0:
                    col = CREAM
                p.box(col, mid-half+(j+.17)*half/3.5, v+k, half*.19, k*4)
        for a in (-1, .24, 1):
            p.box(neon, mid+a*half-k, y, 2*k, height)
        p.box(neon, mid-half, y, half*2, 3*k)

    if facade == Facade.AMBER:
        for w, offset in ((32, 0), (51, 22), (72, 48)):
            block(x, top+offset*k, w*k, base-top-offset*k)
        p.line(GOLD, (x, top), (x, top-40*k), width=3*k)
        for dx in (-16, 16):
            p.line(GOLD, (x+dx*k, top), (x+dx*k, top-14*k), width=3*k)
        p.star(x, top-40*k, 8*k, PAPER)
    elif facade == Facade.SAPPHIRE:
        for dx, offset in ((-39, 37), (39, 0)):
            y = top+offset*k
            m = x+dx*k
            block(m, y, 33*k, base-y)
            p.poly(shadow, (m-33*k, y), (m+33*k, y-25*k), (m+33*k, y))
            p.line(neon, (m-34*k, y), (m+33*k, y-25*k), (m+33*k, y), width=3*k)
        p.box(INK, x-23*k, top+65*k, 46*k, 21*k)
        p.box(neon, x-23*k, top+69*k, 46*k, 6*k)
    else:
        block(x, top, 59*k, base-top)
        for i in range(2):
            u = x+(-70 if i == 0 else 53)*k
            block(u, top+(49+33*i)*k, 23*k, base-top-(49+33*i)*k)
        for y in range(0, int((base-top)/k)-47, 47):
            p.line(neon, (x-40*k, top+y*k), (x, top+(y+47)*k), (x+40*k, top+y*k), width=2*k)
        p.oval(INK, x, top-7*k, 19*k, 19*k)
        p.oval(neon, x, top-7*k, 16*k, 16*k, outline=True)
        p.star(x, top-7*k, 10*k, neon)
    if "crown" in decor:
        p.poly(GOLD, (x-17*k, top+2*k), (x, top-44*k), (x+17*k, top+2*k))
        p.poly(PAPER, (x-17*k, top+2*k), (x, top-44*k), (x, top+2*k))
    if "neon" in decor:
        for i in range(9):
            y = base - (32+9*i)*k
            for side in (-1,1):
                p.oval(("#FF77B8", "#7CFFDC", GOLD)[i%3], x+side*63*k, y, 4*k, 4*k)
    if "badge" in decor:
        p.oval(INK, x, base-62*k, 23*k, 23*k)
        p.star(x, base-62*k, 20*k, GOLD)
    if "ad" in decor:
        p.box(GOLD, x-47*k, base-116*k, 94*k, 21*k)
        p.box(INK, x-45*k, base-114*k, 90*k, 17*k)
        for offset in (-25, 0, 25):
            p.star(x+offset*k, base-106*k, 7*k, GOLD)
    p.box(INK, x-88*k, base-27*k, 176*k, 27*k)
    p.box(neon, x-86*k, base-26*k, 172*k, 3*k)
    for j in range(-5, 6):
        p.box(CREAM if abs(j) < 2 else glass, x+(j*14-5)*k, base-20*k, 10*k, 19*k)


def _plinth(p, x, base, k=1):
    y = base-157*k
    p.box("#182C45", x-94*k, y+7*k, 188*k, 132*k)
    for i in range(-5, 6):
        p.box("#213A50", x+(i*16-5)*k, y+10*k, 11*k, 121*k)
    for dx in (-1, 1):
        a = x + dx*93*k
        p.box(INK, a-9*k, y, 18*k, 149*k)
        p.box(BRONZE, a-6*k, y, 12*k, 142*k)
        p.box(CREAM, a-5*k, y, 4*k, 142*k)
        for offset in (17, 112):
            p.box(GOLD, a-9*k, y+offset*k, 18*k, 3*k)
        for offset in (0, 119):
            p.box(INK, a-15*k, y+offset*k, 30*k, 12*k)
            p.box(GOLD, a-14*k, y+offset*k, 28*k, 4*k)
    p.poly(INK, (x-117*k, y+5*k), (x, y-54*k), (x+117*k, y+5*k))
    p.line(GOLD, (x-117*k, y+5*k), (x, y-54*k), (x+117*k, y+5*k), width=4*k)
    p.line(BRONZE, (x-84*k, y+2*k), (x, y-40*k), (x+84*k, y+2*k), width=2*k)
    for dx in range(-100, 101, 10):
        p.box(BRONZE, x+dx*k, y+8*k, 4*k, 5*k)
    p.box(CREAM, x-112*k, y+4*k, 224*k, 6*k)
    p.star(x, y-21*k, 12*k, GOLD)
    for j in range(3):
        w = (108+11*j)*k
        p.box(INK, x-w, base-(29-j*10)*k, w*2, 12*k)
        p.box(GOLD, x-w, base-(29-j*10)*k, w*2, 3*k)
    cy = y+68*k
    for r, c in ((59, INK), (55, GOLD), (52, BRONZE), (48, INK)):
        p.oval(c, x, cy, r*k, r*k)
    for j in range(26):
        a = j*pi/13
        p.oval(CREAM, x+52*k*cos(a), cy+52*k*sin(a), 1.8*k, 1.8*k)
    p.star(x, cy, 24*k, GOLD)
    # Paired laurel branches framing the medallion.
    for side in (-1, 1):
        branch = [(x+side*(22+48*sin(i*pi/22))*k, cy+(64-i*7)*k) for i in range(13)]
        p.line(GOLD, *branch, width=1.6*k)
        for u, v in branch[1::2]:
            p.poly(CREAM, (u, v), (u+side*7*k, v-2*k), (u+side*11*k, v-11*k),
                   (u+side*3*k, v-7*k))


def _finish(p):
    sheet = _Print(p.image.resize((WIDTH, p.image.height//SCALE), Image.Resampling.LANCZOS))
    sheet.pen.rectangle((12, 12, WIDTH-13, sheet.image.height-13), outline=GOLD, width=2)
    return sheet


def skyline(locale, overview, phase="evening", scene=Conditions()):
    p = _sky(235, 166, phase, scene)
    towers = overview.towers
    # Fit all typical server sizes. Use the tallest silhouettes for larger cities.
    decorated = [(f, level, overview.decor[i] if overview.decor else ()) for i,(f,level) in enumerate(towers)]
    visible = sorted(decorated, key=lambda row: ("ad" in row[2], row[1]), reverse=True)[:18]
    visible = visible[::2][::-1] + visible[1::2]
    for x in (45, 617, 665, 1030):
        _trees(p, x, 167, 73)
    for i, (facade, level, decor) in enumerate(visible):
        x = 330 + (i-(len(visible)-1)/2)*min(108, 538/max(1, len(visible)-1))
        _tower(p, x, 166, facade, level, min(.48, 5.2/len(visible)), decor)
    count = min(3, overview.monuments)
    for i in range(count):
        _plinth(p, 848+(i-(count-1)/2)*117, 166, .63 if count == 1 else .48)
    if scene.holidays:
        for x in range(0, WIDTH, 216):
            garland(p, x, x+216, 132, 19, lit=phase in ("evening", "night"))
    p.line(GOLD, (0, 167), (WIDTH, 167), width=2)
    p.line(GOLD, (640, 167), (640, 231), width=1)
    sheet = _Print(p.image.resize((WIDTH, 235), Image.Resampling.LANCZOS))
    illuminate(sheet.image, phase, 166)
    precipitation(sheet.image, scene, phase, 166)
    for x, label, n in ((322, "ui.towers", len(towers)), (854, "ui.history_lane", overview.monuments)):
        sheet.text(x, 200, f"{message(locale, label)}  ·  {n}", 31, PAPER, anchor="mm",
                   style="serif", width=389, minimum=23)
    return sheet.image


def gallery(locale, rows, page, people=None, *, phase="evening", scene=Conditions()):
    historic = people is not None
    p = _sky(518, 388, phase, scene)
    if historic:
        for x in range(17, 1060, 54):
            _trees(p, x, 388, 182+(x%5)*17)
        for x in (24, 367, 713, 1056):
            p.box(INK, x-3, 300, 6, 90)
            p.oval(INK, x, 298, 12, 17)
            p.oval(GOLD, x, 298, 9, 14)
            p.oval(PAPER, x, 298, 5, 11)
    centers = [540 + int((i-(len(rows)-1)/2)*344) for i in range(len(rows))]
    for x in (43, 351, 730, 1037):
        _trees(p, x, 390, 95)
    for x, row in zip(centers, rows):
        if historic:
            _plinth(p, x, 388, 1.24)
        else:
            _tower(p, x, 388, row.facade, row.level, decor=row.decor)
    if scene.holidays:
        for x in range(0, WIDTH, 270):
            garland(p, x, x+270, 348, 22, lit=phase in ("evening", "night"))
    p.line(GOLD, (0, 389), (WIDTH, 389), width=3)
    sheet = _finish(p)
    illuminate(sheet.image, phase, 388)
    precipitation(sheet.image, scene, phase, 388)
    sheet.pen.rectangle((14, 14, WIDTH-15, 77), fill=INK)
    sheet.text(40, 46, "C I V I T A S", 21, GOLD, style="bold")
    sheet.text(540, 48, message(locale, "ui.history_lane" if historic else "ui.towers"),
               39, PAPER, style="serif", anchor="mm", width=580)
    sheet.text(1030, 46, f"—  {page:02}  —", 22, GOLD, style="mono", anchor="rm")
    for x, row in zip(centers, rows):
        if historic:
            portrait = people.get(row.subject)
            if portrait:
                _photo(sheet, x, 278, 53, portrait, GOLD)
            title = portrait.name if portrait else f"№ {row.id}"
            subtitle = row.title
        else:
            title = row.name
            subtitle = message(locale, "district.level"+str(row.level))
        sheet.text(x, 431, title, 31, PAPER, style="bold", width=315, anchor="mm", minimum=24)
        sheet.text(x, 471, subtitle, 23, GOLD if historic else MINT, width=311, anchor="mm", minimum=19)
    return sheet.png()
