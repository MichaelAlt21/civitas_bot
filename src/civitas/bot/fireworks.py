"""A loop over the civic waterfront. No guild, player or interaction data."""

from functools import lru_cache
from io import BytesIO
from math import cos, exp, pi, sin
from random import Random
from threading import Lock

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from .city_art import GOLD, INK, _capitol, _court, _market, _skyline, _trees
from .festival_art import air, garland, precipitation
from .graphics import _Print
from .lighting import heavens, illuminate, lampposts, sky

WIDTH, HEIGHT, BANK = 720, 372, 304
FRAMES = 60
_LOCK = Lock()
SHOW = (
    (0, 144, 110, 97, (255, 66, 53)),
    (9, 552, 80, 73, (45, 179, 255)),
    (19, 332, 101, 108, (255, 172, 43)),
    (29, 620, 120, 72, (255, 61, 177)),
    (34, 83, 98, 72, (47, 255, 161)),
    (43, 460, 82, 69, (255, 80, 40)),
    (49, 246, 95, 83, (255, 213, 126)),
)


def _stage(scene=None):
    phase = "evening" if scene else "night"
    p = sky(456, 416, phase)
    heavens(p, phase, 845, 107, 29)
    if scene:
        air(p, scene, phase)
    rng = Random(39)
    for x in range(0, 1080, 42):
        h = rng.randrange(54, 172)
        p.box("#172C50", x, 452-h, 39, h)
        for dx in range(4, 38, 9):
            for y in range(460-h, 438, 13):
                if rng.random() < .5:
                    p.box(rng.choice((GOLD, "#79B4E0")), x+dx, y, 4, 6)
    _skyline(p, 450, rng, "#15394D", INK)
    for x in (34, 325, 382, 707, 759, 1046):
        _trees(p, x, 448, 93)
    _market(p, 179)
    _capitol(p, 540)
    _court(p, 901)
    for x in (0, 270, 540, 810):
        garland(p, x, x+270, 392, 26)
    lampposts(p, tuple(range(0, 1081, 90)), 450)
    p.box(INK, 0, 448, 1080, 8)
    p.box(GOLD, 0, 449, 1080, 2)
    if scene:
        photo = illuminate(p.image.resize((1080, 456), Image.Resampling.LANCZOS), phase, 456)
        precipitation(photo, scene, phase, 456)
        return photo
    return illuminate(p.image.resize((WIDTH, BANK), Image.Resampling.LANCZOS), "night", BANK)


def postcard(scene, title, day):
    sheet = _Print(Image.new("RGB", (1080, 536), INK))
    sheet.image.paste(_stage(scene))
    sheet.pen.line((0, 456, 1080, 456), GOLD, 2)
    sheet.text(34, 495, title, 38, "#FFF2D7", style="serif", width=741, minimum=25)
    sheet.text(1046, 495, day.strftime("%d.%m.%Y"), 29, GOLD, style="mono", anchor="rm")
    return sheet.png()


def _particles(x, y, radius, color):
    rng = Random(x)
    for ring, count in ((1, 60), (.63, 34), (.35, 19)):
        for i in range(count):
            angle = (i+rng.random()*.45)*2*pi/count
            speed = radius*ring*rng.uniform(.84, 1.1)
            yield (speed*cos(angle), speed*sin(angle), rng.uniform(.7, 1.1),
                   color if i%4 else (255, 245, 190))


def _frame(stage, launches, n):
    layer = Image.new("RGB", stage.size)
    draw = ImageDraw.Draw(layer)
    for (start, x, y, _, color), particles in launches:
        age = (n-start+10) % FRAMES - 10
        if age < 0:
            t = -age/10
            u, v = x+13*t, y+(226-y)*t**1.45
            draw.line((u, v, u+2, v+12), color, 2)
            draw.ellipse((u-2, v-2, u+2, v+2), "#FFF6C9")
            continue
        if age > 25:
            continue
        t = age/23
        for vx, vy, life, tint in particles:
            if t >= life:
                continue
            def position(dt):
                length = 1-exp(-3.2*dt)
                return (x+vx*length+7*dt, y+vy*length+52*dt**2)

            head = position(t)
            brightness = min(1, (life-t)*2.6)
            draw.line((position(max(0, t-.15)), head), tuple(int(c*brightness*.61) for c in tint))
            draw.line((position(max(0, t-.045)), head), tuple(int(c*brightness) for c in tint), 2)
            if age % 3 and tint != color:
                draw.point(head, tuple(int(255*brightness) for _ in tint))
    halo = layer.filter(ImageFilter.GaussianBlur(3))
    frame = Image.new("RGB", (WIDTH, HEIGHT), "#102846")
    city = ImageChops.screen(stage, ImageChops.add(layer, halo))
    frame.paste(city)
    water = ImageOps.flip(city).resize((WIDTH, HEIGHT-BANK), Image.Resampling.BILINEAR)
    water = Image.blend(Image.new("RGB", water.size, "#102846"), water, .55)
    for row in range(HEIGHT-BANK):
        dx = round((2+row*.08)*sin(row*1.7+n*pi/15))
        frame.paste(ImageChops.offset(water.crop((0, row, WIDTH, row+1)), dx, 0), (0, BANK+row))
    return frame


@lru_cache(maxsize=1)
def _render():
    launches = [(spec, tuple(_particles(*spec[1:]))) for spec in SHOW]
    stage = _stage()
    reference = Image.new("RGB", (WIDTH, HEIGHT*3))
    for i, n in enumerate((7, 26, 40)):
        reference.paste(_frame(stage, launches, n), (0, HEIGHT*i))
    palette = reference.quantize(colors=160)
    frames = [_frame(stage, launches, (n+7) % FRAMES).quantize(palette=palette, dither=Image.Dither.NONE)
              for n in range(FRAMES)]
    output = BytesIO()
    frames[0].save(output, "GIF", save_all=True, append_images=frames[1:], duration=70, loop=0,
                   optimize=False, disposal=1)
    return output.getvalue()


def fireworks():
    # Simultaneous first clicks share the same render in the worker pool.
    with _LOCK:
        return _render()
