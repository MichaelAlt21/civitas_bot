"""Atmosphere and festival decorations in logical pixels, always below the text layer."""

from math import cos, pi, sin
from random import Random

from PIL import Image, ImageDraw, ImageOps

from .illustration import PAPER

BULBS = ("#FF695B", "#FFD476", "#6BECCE", "#A6CCFF", "#FF98B4")
ICE = "#D7F4FF"


def garland(p, left, right, y, sag=18, *, lit=True):
    n = max(6, round((right-left)/15))
    cable = [(left+(right-left)*i/n, y+sag*sin(i*pi/n)) for i in range(n+1)]
    p.line("#0B2438", *cable, width=2)
    for i, (x, v) in enumerate(cable):
        color = BULBS[i % len(BULBS)]
        if lit:
            p.line("#0B2438", (x, v), (x, v+5), width=2)
            p.oval(color, x, v+7, 3.8, 4.5)
            p.oval(PAPER, x-1, v+6, 1.6, 2)
            if i % 6 == 2:
                p.star(x, v+7, 8, PAPER)
        else:
            p.poly(color, (x-6, v+1), (x+6, v+1), (x, v+14))


def burst(p, x, y, radius, color):
    rng = Random(x)
    for i in range(36):
        angle = i*pi/18
        length = radius*rng.uniform(.7, 1.1)
        def point(t):
            return (x+length*t*cos(angle), y+length*t*sin(angle)+radius*.24*t*t)

        p.line(color, point(.16), point(.44), point(.72), point(.89), width=1.6)
        p.line(PAPER, point(.28), point(.53), width=1)
        p.star(*point(1), 3 if i%3 else 5, color if i%2 else PAPER)
        if i%2:
            p.oval(PAPER, *point(1.16), 1.3, 1.3)
    p.star(x, y, 11, PAPER)


def air(p, scene, phase, *, fireworks=True):
    """Cloud banks and high lights sit behind all foreground buildings."""
    dark = phase in ("night", "evening")
    if scene.weather != "clear":
        rng = Random(19)
        for x in range(-30, 1100, 129):
            y = rng.randint(23, 86)
            for i, col in enumerate(("#39496A", "#283A59") if dark else ("#ECF4F7", "#B3C7D7")):
                for dx, r in ((-43, 16), (0, 29), (37, 21), (68, 12)):
                    p.oval(col, x+dx, y-r*.44+i*5, r*1.95, r*.69)
    if scene.holidays and dark and fireworks:
        for x, y, size, color in ((84, 53, 41, BULBS[2]), (405, 55, 48, BULBS[1]),
                                  (708, 61, 54, BULBS[4]), (1000, 46, 32, BULBS[3])):
            burst(p, x, y, size, color)


def decorate_centre(p, scene, phase, indices):
    if scene.holidays:
        dark = phase in ("night", "evening")
        for x in (23, 367, 711):
            garland(p, x, x+344, 245, 24, lit=dark)
        for i in indices:
            x = 196+i%3*344
            y = (153, 106, 147, 393, 395, 406)[i]
            garland(p, x-90, x+90, y, 13, lit=dark)
        for x in (43, 348, 393, 687, 732, 1037):
            p.star(x, 357, 13, "#FFCF73")
            p.star(x, 357, 7, PAPER)
    if scene.weather == "snow":
        for i in indices:
            x = 196+i%3*344
            if i == 0:
                for dx, y in ((-75, 99), (73, 94), (0, 64)):
                    u = x+dx
                    p.line(ICE, (u-44, y+24), (u, y-22), (u+43, y+24), width=6)
            elif i == 1:
                p.line(ICE, (x-128, 100), (x, 42), (x+128, 100), width=6)
            elif i == 2:
                for dx in (-126, 69):
                    p.line(ICE, (x+dx, 142), (x+dx+63, 104), width=5)
                p.line(ICE, (x+10, 138), (x+67, 104), width=5)
                p.line(ICE, (x-64, 79), (x-41, 58), (x-23, 33), (x-5, 58), (x+18, 79), width=5)
            elif i == 3:
                p.box(ICE, x-94, 323, 188, 6)
            elif i == 4:
                p.line(ICE, (x-134, 388), (x, 349), (x+134, 388), width=6)
            else:
                p.box(ICE, x-121, 384, 242, 6)
        for x in (0, 810):
            p.box(ICE, x, 242, 270, 5)


def precipitation(image, scene, phase, height):
    if scene.weather == "clear":
        return
    region = image.crop((0, 0, image.width, height))
    dark = phase in ("night", "evening")
    if scene.weather == "mist":
        gradient = Image.linear_gradient("L").resize(region.size)
        mask = ImageOps.autocontrast(gradient).point(lambda x: max(0, 133-abs(156-x)*1.3))
        region = Image.composite(Image.new("RGB", region.size, "#94B6C5" if dark else "#ECF8FA"), region, mask)
    else:
        region = Image.blend(region, Image.new("RGB", region.size, "#395476" if dark else "#89ABBC"),
                             .08 if scene.weather == "clouds" else .14)
    rng = Random(732+height)
    pen = ImageDraw.Draw(region, "RGBA")
    for _ in range(height*2 if scene.weather in ("snow", "rain") else 0):
        x, y = rng.randrange(image.width), rng.randrange(height)
        if scene.weather == "snow":
            r = rng.choice((.6, .9, 1.1, 1.6, 2))
            pen.ellipse((x-r, y-r, x+r, y+r), (236, 250, 255, rng.randint(105, 237)))
        else:
            pen.line((x, y, x-3, y+rng.randint(6, 14)), (185, 222, 255, rng.randint(44, 110)))
    image.paste(region)
