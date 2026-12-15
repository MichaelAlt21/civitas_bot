"""Evening waterfront. Geometry depends only on the stage of each public project."""

from functools import lru_cache
from io import BytesIO
from math import cos, pi, sin
from random import Random

from PIL import Image

from civitas.domain.treasury import Project
from civitas.app.seasons import Conditions
from .festival_art import air, garland, precipitation

from .city_art import BRONZE, CREAM, GOLD, INK, MINT, SLATE, TEAL, _trees
from .graphics import WIDTH, _Print
from .illustration import PAPER
from .lighting import heavens, illuminate, lampposts, sky
from .landmarks import gallery, library, lighthouse, marina, museum, sea, terminal
from .localization import message

ROSE = "#E06952"
WINE = "#912F41"
BLUE = "#5495BC"
LIGHT = "#ADDEDC"
DISTRICTS = {
    "water": (Project.PARK, Project.THEATRE, Project.OBSERVATORY),
    "port": (Project.LIGHTHOUSE, Project.MARINA, Project.TERMINAL),
    "culture": (Project.MUSEUM, Project.LIBRARY, Project.GALLERY),
}


def district_of(project):
    return next(key for key, projects in DISTRICTS.items() if project in projects)


def district_stages(projects, district):
    values = {key: status.value.lower() for key, status in projects}
    return tuple(values.get(key, "empty") for key in DISTRICTS[district])


def stages(sites):
    projects = tuple((s.project, s.status) for s in sites)
    return tuple(stage for key in DISTRICTS for stage in district_stages(projects, key))


def _park(p, x):
    # Ferris wheel and fountain
    for r, col in ((67, GOLD), (61, ROSE), (45, MINT)):
        p.oval(col, x, 98, r, r, outline=True)
    for i in range(16):
        a = pi*i/8
        u, v = x + 65*cos(a), 98 + 65*sin(a)
        p.line(CREAM, (x, 98), (u, v), width=1.5)
        p.box(INK, u-7, v, 14, 12)
        p.box((GOLD, MINT, ROSE, CREAM)[i%4], u-5, v+3, 10, 7)
        p.line(GOLD, (u-7, v), (u+7, v), width=2)
    p.oval(GOLD, x, 98, 10, 10)
    for k in (-1, 1):
        p.line(INK, (x, 98), (x+k*37, 189), width=10)
        p.line(GOLD, (x, 98), (x+k*37, 189), width=3)
        for dx, h in ((118, 85), (92, 57), (71, 82), (44, 48)):
            u = x+k*dx
            p.box(INK, u-4, 190-h, 8, h)
            p.oval(INK, u, 187-h, 24, 31)
            p.oval(TEAL, u, 182-h, 21, 27)
            p.oval("#62AB88", u-6, 174-h, 14, 17)
            p.oval(CREAM, u-10, 166-h, 3, 3)
    p.oval(INK, x, 185, 80, 12)
    p.oval(MINT, x, 182, 76, 8)
    for dx in (-48, -27, 27, 48):
        p.line(LIGHT, *((x+dx*t/20, 160-abs(dx)*.8*sin(t*pi/20)+21*t/20) for t in range(21)), width=3)
    p.box(BRONZE, x-6, 155, 12, 27)
    p.oval(GOLD, x, 157, 28, 6)
    p.star(x, 135, 9)


def _theatre(p, x):
    for d in (-1, 1):
        u = x+94*d
        p.box(INK, u-31, 85, 62, 107)
        p.box(WINE, u-27, 90, 54, 99)
        for a in (-16, 0, 16):
            p.box(GOLD, u+a-4, 99, 8, 43)
            p.box(INK, u+a-4, 157, 8, 32)
        p.line(GOLD, (u-30, 86), (u+30, 86), width=4)
    p.oval(INK, x, 108, 84, 69)
    p.oval(ROSE, x, 108, 77, 62)
    p.oval(WINE, x, 108, 65, 53)
    p.box(INK, x-82, 100, 164, 92)
    for dx in range(-56, 57, 28):
        u = x+dx
        p.oval(CREAM, u, 106, 10, 14)
        p.box(GOLD, u-10, 106, 20, 24)
        p.box(WINE, u-10, 153, 20, 36)
        p.line(GOLD, (u, 156), (u, 189), width=2)
    for dx in (-73, 73):
        p.box(ROSE, x+dx-6, 90, 12, 100)
        p.box(GOLD, x+dx-6, 90, 4, 100)
    for dx in (-33, 0, 33):
        p.star(x+dx, 74 if dx else 65, 11 if dx else 18, GOLD)
    p.poly(INK, (x-108, 124), (x+108, 124), (x+99, 154), (x-99, 154))
    for y in (128, 148):
        p.line(GOLD, (x-103, y), (x+103, y), width=2)
    for dx in range(-90, 91, 10):
        p.oval(CREAM, x+dx, 138, 2.8, 2.8)
    for i in range(3):
        p.box(GOLD, x-80-i*8, 185+i*4, 160+16*i, 2)


def _observatory(p, x):
    p.oval(INK, x, 135, 87, 83)
    p.oval(BLUE, x, 135, 82, 78)
    for r in (30, 55, 73):
        p.oval(LIGHT, x, 135, r, 78, outline=True)
    p.poly(INK, (x-13, 50), (x+20, 50), (x+50, 136), (x+4, 136))
    for w, col in ((31, INK), (24, GOLD), (14, BRONZE)):
        p.line(col, (x+15, 102), (x+103, 46), width=w)
    for dx in (0, -13):
        p.line(INK, (x+95+dx, 29-dx*.6), (x+115+dx, 60-dx*.6), width=9)
        p.line(CREAM, (x+95+dx, 29-dx*.6), (x+115+dx, 60-dx*.6), width=4)
    p.star(x+127, 29, 10)
    p.box(INK, x-101, 126, 202, 67)
    p.box(GOLD, x-98, 129, 196, 5)
    p.box(BLUE, x-94, 138, 188, 4)
    for dx in range(-80, 81, 20):
        p.box(TEAL, x+dx-6, 149, 12, 35)
        p.box(CREAM, x+dx-6, 149, 9, 25)
    p.box(INK, x-21, 145, 42, 44)
    p.oval(GOLD, x, 165, 13, 13, outline=True)
    p.star(x, 165, 10, GOLD)


def _works(p, x, stage):
    if stage in ("empty", "proposed"):
        for dx in (-62, -22, 22, 62):
            p.oval(TEAL, x+dx, 185, 28, 14)
        if stage == "proposed":
            p.box(INK, x-5, 111, 10, 81)
            p.box(CREAM, x-52, 92, 104, 62)
            p.box(SLATE, x-48, 96, 96, 54)
            for i in range(4):
                p.box(BLUE, x-41+22*i, 101, 1, 44)
            p.line(MINT, (x-28, 141), (x-28, 121), (x, 107), (x+28, 121), (x+28, 141), (x-28, 141), width=3)
        return
    for a in range(-90, 80, 36):
        p.box(SLATE, x+a, 113, 33, 77)
        for b in (120, 146, 172):
            p.box(BRONZE, x+a+5, b, 20, 10)
    for y in (105, 133, 161, 189):
        p.line(GOLD, (x-102, y), (x+100, y), width=3)
    for dx in range(-96, 97, 48):
        p.line(INK, (x+dx, 98), (x+dx, 191), width=6)
    for dx in (-83, -67):
        p.line(GOLD, (x+dx, 57), (x+dx, 188), width=4)
    p.line(GOLD, (x-130, 60), (x-75, 23), (x+108, 60), width=2)
    p.box(INK, x-133, 55, 252, 13)
    for i in range(-130, 108, 14):
        p.line(GOLD, (x+i, 56), (x+i+7, 67), (x+i+14, 56), width=2)
    p.box(ROSE, x-91, 66, 32, 22)
    p.box(CREAM, x-78, 68, 17, 11)
    p.line(INK, (x+63, 67), (x+63, 90), width=3)
    p.box(GOLD, x+37, 89, 52, 8)


@lru_cache(maxsize=36)
def waterfront(locale, state, district="water", phase="evening", *, celestial=True, scene=Conditions()):
    top, horizon, mid, buildings = {
        "water": ("#142444", "#C76557", "#5B537B", (_park, _theatre, _observatory)),
        "port": ("#073451", "#FFB977", "#247D90", (lighthouse, marina, terminal)),
        "culture": ("#251A43", "#FF896B", "#8A4972", (museum, library, gallery)),
    }[district]
    p = sky(286, 194, phase, sunset=(top, mid, horizon))
    rng = Random(771)
    if phase == "evening":
        for _ in range(110):
            p.star(rng.randint(18, 1062), rng.randint(12, 140), rng.choice((1, 2, 3, 5)), CREAM)
        if celestial:
            p.oval(CREAM, 711, 54, 24, 24)
    else:
        heavens(p, phase, 711, 87 if phase == "morning" else 49, 25, celestial=celestial)
    air(p, scene, phase, fireworks=celestial)
    for x in range(0, 1080, 21):
        h = rng.randint(26, 87)
        p.box(SLATE, x, 194-h, 21, h)
        for y in range(202-h, 179, 11):
            p.box(GOLD if phase == "night" and (x+y)%3 else BRONZE, x+6, y, 4, 4)
    p.box(INK, 0, 190, WIDTH, 100)
    if district == "port":
        sea(p, rng)
    else:
        for x in (62, 322, 411, 670, 755, 1015):
            _trees(p, x, 192, 72)
    for i, (stage, build) in enumerate(zip(state, buildings, strict=True)):
        x = 196+i*344
        if stage in ("paid", "submitted"):
            if build is lighthouse:
                build(p, x, lit=phase in ("evening", "night"))
            else:
                build(p, x)
        if stage != "paid" and not (district == "port" and stage == "empty"):
            _works(p, x, stage)
    if phase in ("evening", "night") and district != "port":
        lampposts(p, (45, 350, 391, 689, 731, 1035), 193)
    if scene.holidays:
        for x in (24, 368, 712):
            garland(p, x, x+344, 157, 17, lit=phase in ("evening", "night"))
    p.box(INK, 0, 196, WIDTH, 90)
    p.line(GOLD, (0, 196), (1080, 196), width=2)
    sheet = _Print(p.image.resize((WIDTH, 286), Image.Resampling.LANCZOS))
    illuminate(sheet.image, phase, 196)
    precipitation(sheet.image, scene, phase, 196)
    for i, (project, stage) in enumerate(zip(DISTRICTS[district], state, strict=True)):
        x = 196+344*i
        sheet.text(x, 222, message(locale, "city."+project.value), 29, PAPER, style="serif", anchor="mm", width=316)
        sheet.text(x, 258, message(locale, "city."+stage).upper(), 19,
                   MINT if stage == "paid" else GOLD, style="bold", anchor="mm", width=318)
    return sheet.png()


def overview(locale, state, phase="evening", scene=Conditions()):
    """Keep the menu compact even with all nine sites under construction."""
    rows = [(key, state[i*3:i*3+3]) for i, key in enumerate(DISTRICTS)]
    active = [(key, values) for key, values in rows if any(v != "empty" for v in values)]
    if len(active) == 1:
        key, values = active[0]
        return Image.open(BytesIO(waterfront(locale, values, key, phase, celestial=False, scene=scene)))
    sheet = _Print(Image.new("RGB", (WIDTH, 136), INK))
    for i, (key, values) in enumerate(rows):
        strip = Image.open(BytesIO(waterfront(locale, values, key, phase, celestial=False, scene=scene)))
        strip = strip.crop((0, 0, WIDTH, 196))
        sheet.image.paste(strip.resize((360, 66), Image.Resampling.LANCZOS), (i*360, 0))
        title = message(locale, "city."+key)
        sheet.text(i*360+180, 99, f"{title}  ·  {values.count('paid')}/3", 24, PAPER,
                   style="serif", anchor="mm", width=314)
    return sheet.image
