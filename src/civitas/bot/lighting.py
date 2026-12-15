"""City light is evaluated once per interaction. Only the phase enters image caches."""

from datetime import UTC, datetime
from random import Random

from PIL import Image, ImageChops, ImageFilter, ImageOps

from .illustration import Canvas, SCALE

PHASES = ("morning", "day", "evening", "night")
SKIES = {
    "morning": ("#578CC2", "#F8A58B", "#FFDF9D"),
    "day": ("#257FC2", "#78CFE6", "#E9F5CF"),
    "evening": ("#203658", "#D67767", "#FFCA83"),
    "night": ("#060E29", "#172956", "#536199"),
}


def phase_at(at, offset=3):
    hour = (at.astimezone(UTC).hour + offset) % 24
    if 5 <= hour < 9:
        return "morning"
    if 9 <= hour < 18:
        return "day"
    if 18 <= hour < 22:
        return "evening"
    return "night"


def lighting(click, at=None):
    offset = getattr(getattr(click, "client", None), "city_utc_offset", 3)
    return phase_at(at or getattr(click, "created_at", None) or datetime.now(UTC), offset)


def sky(height, horizon, phase, *, sunset=None):
    top, mid, base = sunset if phase == "evening" and sunset else SKIES[phase]
    ramp = Image.linear_gradient("L").resize((1080*SCALE, height*SCALE))
    return Canvas(ImageOps.colorize(ramp, top, base, mid=mid, midpoint=int(155*horizon/height),
                                    whitepoint=int(250*horizon/height)))


def heavens(p, phase, x, y, size, *, celestial=True):
    rng = Random(844)
    if phase == "night":
        for _ in range(172):
            p.star(rng.randint(10, 1070), rng.randint(6, int(y+size+24)),
                   rng.choice((1, 1, 2, 3, 4)), "#CCE4FF")
        if not celestial:
            return
        for r in (1.18, 1.32, 1.7):
            p.oval("#435588", x, y, size*r, size*r, outline=True)
        p.oval("#FFEFBE", x, y, size, size)
        p.oval("#13244B", x+size*.38, y-size*.29, size*.88, size*.88)
        return
    light = "#FFFADD" if phase == "day" else "#FFDD9F"
    if celestial:
        p.oval(light, x, y, size, size)
        for k in (1.16, 1.28):
            p.oval(light, x, y, size*k, size*k, outline=True)
    if celestial and phase == "morning":
        for i in range(1, 5):
            p.box("#FFAD82", x-size, y+size*i*.2, 2*size, 2)
    for u in (44, 258, 587, 872):
        v = rng.randint(36, max(40, int(y+20)))
        for dx, r in ((0, 13), (25, 21), (54, 15), (81, 9)):
            p.oval(light, u+dx, v-r*.42, r*1.7, r*.54)


def lampposts(p, positions, base):
    for x in positions:
        p.box("#081730", x-2, base-42, 4, 42)
        p.box("#081730", x-5, base-7, 10, 7)
        p.oval("#081730", x, base-42, 7, 11)
        p.oval("#FFF3A8", x, base-42, 5, 8)
        p.star(x, base-42, 10, "#FFFDF2")


def illuminate(image, phase, height):
    """Composite warm window light and cool neon before drawing any typography."""
    if phase not in ("night", "evening"):
        return image
    region = image.crop((0, 0, image.width, height))
    red, green, blue = region.split()
    warm = ImageChops.darker(red, green.point(lambda n: n*1.33))
    neon = ImageChops.darker(blue, green)
    mask = ImageChops.lighter(warm, neon).point(lambda n: (n-195)*4)
    if phase == "night":
        shadow = Image.merge("RGB", (red.point(lambda n: n*.5), green.point(lambda n: n*.62),
                                      blue.point(lambda n: n*.79+5)))
        region = Image.composite(region, shadow, mask)
    lights = Image.composite(region, Image.new("RGB", region.size), mask)
    glow = lights.filter(ImageFilter.GaussianBlur(5))
    glow = Image.blend(Image.new("RGB", region.size), glow, .84 if phase == "night" else .32)
    image.paste(ImageChops.screen(region, glow))
    return image
