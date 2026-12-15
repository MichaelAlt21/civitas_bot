"""Illustrated port and cultural district for the city, chronicle and newspaper."""

from .city_art import BRONZE, CREAM, GOLD, INK, MINT, SLATE, TEAL, TERRA

CORAL = "#ED6349"
GLASS = "#70CBD6"
PEARL = "#FFF5DC"


def sea(p, rng):
    p.box("#135064", 0, 156, 1080, 40)
    for _ in range(150):
        u, v = rng.randrange(1080), rng.randrange(157, 195)
        p.box(rng.choice((TEAL, GLASS, MINT, SLATE)), u, v, rng.randrange(4, 25), 1)
    for x, y in ((62, 81), (291, 116), (422, 42), (659, 82), (953, 56), (1001, 71)):
        p.line(PEARL, (x-12, y-3), (x-6, y-3), (x, y+2), (x+6, y-3), (x+12, y-3), width=2)


def lighthouse(p, x, *, lit=True):
    if lit:
        p.poly("#EFBA67", (x, 58), (x+155, 16), (x+155, 77))
        p.line(CREAM, (x, 58), (x+155, 45), width=3)
    p.poly(INK, (x-120, 187), (x-79, 161), (x-32, 146), (x+70, 158), (x+113, 187))
    p.poly(TEAL, (x-76, 162), (x-36, 149), (x+75, 159), (x+87, 168))
    p.box(CREAM, x+21, 129, 56, 32)
    p.poly(TERRA, (x+11, 131), (x+47, 105), (x+87, 131))
    for dx in (35, 59):
        p.box(INK, x+dx, 137, 10, 15)
    p.poly(INK, (x-39, 168), (x-21, 71), (x+21, 71), (x+39, 168))
    for i in range(4):
        y, w = 75+i*22, 17+i*4
        p.poly((CORAL, PEARL)[i%2], (x-w, y), (x+w, y), (x+w+4, y+22), (x-w-4, y+22))
        p.box(INK, x-4, y+6, 8, 12 if i < 3 else 18)
    p.box(INK, x-20, 41, 40, 31)
    p.box(GOLD, x-15, 46, 30, 21)
    p.star(x, 56, 16, PEARL)
    p.box(INK, x-31, 69, 62, 7)
    p.poly(CORAL, (x-26, 42), (x, 19), (x+26, 42))
    p.oval(GOLD, x, 20, 4, 4)
    for y, w in ((179, 27), (185, 51), (191, 31)):
        p.box(GOLD, x-w, y, 2*w, 2)


def marina(p, x):
    for dx, h, col in ((-91, 82, GOLD), (95, 107, CORAL), (0, 147, MINT)):
        u, base = x+dx, 149 + (14 if not dx else 0)
        w = h*.36
        p.box(INK, u-2, base-h, 4, h)
        p.poly(CORAL, (u, base-h), (u+28, base-h+5), (u, base-h+11))
        p.poly(PEARL, (u-6, base-h+15), (u-6, base-7), (u-w, base-7))
        p.poly(col, (u+5, base-h+26), (u+w, base-13), (u+5, base-7))
        p.line(TEAL, (u-9, base-h+34), (u-w+9, base-13), width=2)
        p.poly(INK, (u-w-12, base), (u+w+12, base), (u+w-9, base+18), (u-w+2, base+18))
        p.box(col, u-w-7, base+3, 2*w+12, 4)
        for i in range(-2, 3):
            p.oval(GOLD, u+i*10, base+12, 2, 2)
        p.box(PEARL, u-w, base+19, w*2, 2)


def terminal(p, x):
    for d in (-1, 1):
        u = x+d*75
        p.box(INK, u-55, 100, 110, 67)
        for i in range(-2, 3):
            p.box(GLASS, u+19*i-7, 110, 14, 36)
            p.box(PEARL, u+19*i-7, 110, 4, 36)
        p.poly(CREAM, (u-64, 102), (u+64, 102), (u+64*d, 73))
        p.box(CORAL, u-57, 151, 114, 6)
    p.box(INK, x-31, 68, 62, 103)
    p.box(GOLD, x-26, 68, 52, 78)
    p.box(INK, x-15, 34, 30, 39)
    p.line(GOLD, (x, 12), (x, 47), width=3)
    p.poly(CORAL, (x, 12), (x+38, 19), (x, 26))
    for w, y in ((38, 65), (21, 41)):
        p.box(CREAM, x-w, y, 2*w, 6)
    p.oval(INK, x, 96, 22, 22)
    p.oval(PEARL, x, 96, 18, 18)
    p.line(INK, (x, 82), (x, 96), (x+9, 99), width=3)
    p.box(INK, x-13, 127, 26, 29)
    p.box(INK, x-147, 161, 294, 11)
    for dx in range(-130, 131, 52):
        p.box(BRONZE, x+dx, 162, 7, 26)
        p.oval(CORAL, x+dx, 165, 8, 8)
        p.oval(CREAM, x+dx, 165, 4, 4)


def museum(p, x):
    p.oval(INK, x, 101, 67, 68)
    p.oval(TEAL, x, 100, 62, 62)
    for r in (20, 38, 54):
        p.oval(MINT, x, 100, r, 62, outline=True)
    p.star(x, 31, 12, GOLD)
    p.box(INK, x-117, 102, 234, 86)
    for dx in range(-105, 106, 30):
        u = x+dx
        p.box(GOLD, u-7, 107, 14, 72)
        p.box(PEARL, u-7, 107, 6, 72)
        for y in (110, 172):
            p.box(CREAM, u-10, y, 20, 6)
    for y, w, color in ((49, 136, CREAM), (57, 119, BRONZE), (64, 97, INK)):
        p.poly(color, (x-w, 103), (x, y), (x+w, 103))
    for dx in (-29, 0, 29):
        p.star(x+dx, 86 if dx else 82, 7 if dx else 14, GOLD)
    for i in range(4):
        p.box(CREAM, x-118-5*i, 179+4*i, 236+10*i, 3)
    p.box(GOLD, x-136, 103, 272, 7)


def library(p, x):
    # The illuminated roof opens like the pages of a book.
    p.box(INK, x-117, 97, 234, 96)
    for d in (-1, 1):
        for i in range(3):
            u = x+d*(26+i*36)
            p.oval(GOLD, u, 128, 13, 17)
            p.box(GOLD, u-13, 128, 26, 50)
            for y in (129, 146, 163):
                for j in range(5):
                    h = 7+(i+j*2+y)%7
                    p.box((TERRA, INK, TEAL, BRONZE)[(i+j+y)%4], u-11+j*5, y+12-h, 4, h)
        for j, color in enumerate((CORAL, INK, GOLD, CREAM, PEARL)):
            y = 97-9*j
            p.poly(color, (x, y+16), (x+44*d, y-10), (x+126*d, y-24),
                   (x+126*d, y-6), (x+50*d, y+4), (x, y+30))
    p.star(x, 39, 15, GOLD)
    p.box(CREAM, x-123, 179, 246, 7)


def gallery(p, x):
    for dx, h, col in ((-85, 98, CORAL), (85, 120, MINT), (0, 152, GOLD)):
        u, y = x+dx, 190-h
        p.poly(INK, (u-47, y+17), (u+47, y), (u+47, 190), (u-47, 190))
        p.poly(col, (u-42, y+22), (u+42, y+6), (u+42, 189), (u-42, 189))
        p.box(INK, u-34, y+32, 68, h-41)
        p.box(SLATE, u-29, y+37, 58, h-51)
        p.oval(PEARL, u+10, y+55, 14, 14)
        p.poly(TEAL, (u-29, 176), (u-10, y+44), (u+29, 176))
        p.poly(TERRA, (u-23, 176), (u+16, y+64), (u+29, 176))
    p.box(INK, x-18, 155, 36, 36)
    p.box(CREAM, x-12, 161, 24, 30)
    p.box(BRONZE, x-1, 161, 2, 30)
