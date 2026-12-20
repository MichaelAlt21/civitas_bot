"""Small illustrated rooms and collection labels. Inputs contain no private financial data."""

from math import cos, pi, sin
from random import Random

from PIL import Image, ImageOps

from .graphics import GOLD, ICE, MINT, NAVY, RULE, WHITE, WIDTH, _Print
from .illustration import Canvas, PAPER, SCALE
from .lighting import SKIES
from .localization import message

INK = "#101726"
OAK = "#8F493A"
BRASS = "#C68049"
RED = "#E45F46"
JADE = "#228177"
PALE = "#FFD990"
PALETTES = {
    "amber": ("#673A3C", "#A76043", "#3A2634", "#914038", "#F3BC73"),
    "jade": ("#123A40", "#247466", "#122B34", "#206155", "#82E0B7"),
    "blue": ("#19294B", "#385182", "#141D37", "#304989", "#93CCF7"),
}


def draw_piece(p, kind, x, base, scale=1):
    def box(c, a, b, w, h):
        p.box(c, x+a*scale, base+b*scale, w*scale, h*scale)

    def oval(c, a, b, w, h):
        p.oval(c, x+a*scale, base+b*scale, w*scale, h*scale)

    def poly(c, *pts):
        p.poly(c, *((x+a*scale, base+b*scale) for a, b in pts))

    def line(c, w, *pts):
        p.line(c, *((x+a*scale, base+b*scale) for a, b in pts), width=w*scale)

    def star(a, b, r):
        p.star(x+a*scale, base+b*scale, r*scale, PAPER)

    oval(INK, 0, 0, 57, 4)
    if kind == "bathtub":
        for a in (-35, 28):
            box(BRASS, a, -19, 9, 18)
            oval(GOLD, a+4, -3, 7, 4)
        line(GOLD, 7, (-43,-55),(-43,-83),(-22,-83),(-22,-74))
        oval(MINT, -22, -66, 3, 5)
        poly(BRASS, (-58,-51),(58,-51),(46,-21),(31,-12),(-31,-12),(-46,-21))
        poly(GOLD, (-50,-48),(43,-48),(32,-21),(-31,-21))
        oval(PALE, 0,-54,61,11)
        oval(ICE, 0,-54,52,6)
        for a,b,r in ((6,-64,10),(21,-70,13),(37,-63,7),(4,-80,5)):
            oval(PAPER,a,b,r,r)
        star(-34,-36,10)
    elif kind == "chair":
        fabric = RED
        for a in (-38,28):
            box(BRASS,a,-21,10,21)
        oval(fabric,0,-67,40,36)
        box(fabric,-40,-68,80,45)
        for a in (-17,0,17):
            oval(PALE,a,-70,3,3)
        box(OAK,-48,-42,96,25)
        box("#F58260",-43,-46,86,15)
        for a in (-42,42):
            oval(fabric,a,-41,11,18)
            oval(GOLD,a,-43,4,4)
        box(BRASS,-40,-23,80,4)
    elif kind == "cat":
        line(PALE, 9, (20,-8),(45,-23),(48,-40),(40,-48))
        oval(PAPER,0,-29,28,28)
        poly(PAPER,(-26,-65),(-29,-97),(-8,-83),(8,-83),(29,-97),(26,-65))
        oval(PAPER,0,-66,28,23)
        for a in (-11,11):
            oval(JADE,a,-68,5,6)
            oval(INK,a,-68,2,5)
            oval(PALE,a,-5,11,5)
        oval(RED,0,-58,4,3)
        box(RED,-22,-49,44,6)
        oval(GOLD,0,-42,6,6)
    elif kind == "key":
        box(BRASS,-38,-8,76,8)
        oval(GOLD,0,-78,24,24)
        oval(INK,0,-78,15,15)
        box(GOLD,-5,-58,10,51)
        for h in (-22,-12):
            box(PALE,0,h,20,6)
        star(-15,-92,7)
    elif kind in ("model", "cabinet"):
        box(OAK,-42,-85,84,85)
        box(JADE,-36,-79,72,71)
        for h in (-65,-33):
            for a in (-21,0,21):
                box(ICE,a-5,h,9,16)
            box(GOLD,-39,h+16,78,4)
        if kind == "model":
            poly(GOLD,(-51,-82),(0,-111),(51,-82))
        else:
            box(BRASS,-45,-91,90,7)
    elif kind == "cup":
        oval(BRASS,0,-71,43,21)
        oval(INK,0,-71,37,14)
        poly(GOLD,(-31,-95),(31,-95),(20,-44),(0,-30),(-20,-44))
        box(BRASS,-6,-38,12,33)
        box(GOLD,-31,-11,62,11)
        star(0,-66,13)
    elif kind in ("piano", "film"):
        box(INK,-48,-55,96,48)
        if kind == "piano":
            oval(INK,0,-60,48,25)
            for a in range(-42,42,12):
                box(PAPER,a,-47,10,26)
                box(INK,a+8,-47,5,13)
            for a in (-39,34):
                box(BRASS,a,-15,6,15)
        else:
            line(INK,17,(-45,-64),(43,-92))
            for a in range(-38,45,20):
                line(PALE,7,(a,-57),(a+6,-47))
                line(PALE,7,(a,-72-a*.3),(a+6,-62-a*.3))
            star(0,-28,15)
    elif kind == "baton":
        box(BRASS,-36,-8,72,8)
        line(PAPER,4,(-20,-5),(29,-97))
        line(GOLD,12,(-20,-5),(-6,-31))
        star(29,-97,9)
    elif kind == "beacon":
        oval(BRASS, 0, -82, 28, 28)
        oval(PALE, 0, -82, 23, 23)
        poly(INK, (-28, 0), (-15, -75), (15, -75), (28, 0))
        poly(PAPER, (-23, -4), (-12, -72), (12, -72), (23, -4))
        for i in range(3):
            y, w = -16-i*21, 23-3*i
            poly(RED, (-w, y), (-w+2, y-11), (w-3, y-17), (w-1, y-6))
        box(INK, -21, -73, 42, 6)
        box(INK, -13, -93, 26, 21)
        box("#FFF7AD", -9, -90, 18, 17)
        poly(RED, (-19, -92), (0, -108), (19, -92))
        box(INK, -6, -15, 12, 15)
        star(0, -81, 14)
    elif kind == "airship":
        for side in (-1, 1):
            line(GOLD, 2, (0, -9), (side*24, -54))
            poly(RED, (45, -63), (73, -63+side*31), (68, -63))
        box(OAK, -21, -42, 42, 14)
        box(GOLD, -20, -41, 39, 5)
        for r, color in ((32, INK), (29, RED), (22, PALE), (14, PAPER), (6, JADE)):
            oval(color, -6, -67, 64-r*.1, r)
        for a in (-43, -22, 3, 28):
            oval(INK, a, -66, 3, 3)
        box(BRASS, -34, -8, 68, 8)
        box(GOLD, -30, -10, 60, 4)
    elif kind in ("medal", "clock", "map"):
        box(BRASS, -37, -12, 74, 12)
        box(GOLD, -42, -7, 84, 4)
        for r, color in ((46, INK), (43, BRASS), (40, PALE), (36, INK), (33, JADE if kind=="medal" else PAPER)):
            oval(color, 0, -54, r, r)
        for i in range(12):
            a = i*pi/6
            oval(GOLD if kind=="medal" else OAK, cos(a)*28, -54+sin(a)*28, 2, 2)
        if kind == "clock":
            line(INK, 4, (-19, -66), (0, -54), (12, -63))
        elif kind == "map":
            poly(RED, (-14, -34), (-7, -57), (14, -74), (7, -51))
            poly(INK, (-14, -34), (-7, -57), (14, -74))
        else:
            poly(GOLD, (-20, -59), (0, -72), (20, -59))
            for a in (-12, 0, 12):
                box(PALE, a-3, -56, 6, 16)
            box(GOLD, -20, -38, 40, 4)
    elif kind == "globe":
        oval(PAPER, 0, -57, 49, 49)
        oval("#62C7D4", 0, -57, 46, 46)
        oval("#315888", 0, -57, 41, 41)
        for i, h in enumerate((18, 33, 52, 27, 23)):
            a = -31+i*13
            box(INK, a, -29-h, 11, h)
            for b in range(-25-h, -34, 8):
                box(PALE, a+3, b, 5, 3)
        oval(PAPER, 0, -30, 34, 8)
        for a, b in ((-25,-75),(18,-82),(29,-66),(-14,-56),(8,-89)):
            star(a, b, 4)
        poly(OAK, (-28,-23),(28,-23),(43,0),(-43,0))
        box(GOLD, -43,-6,86,5)
        oval(PAPER, -26,-82,5,8)
    elif kind == "mask":
        box(BRASS, -3, -55, 6, 53)
        box(GOLD, -31, -6, 62, 6)
        poly(GOLD, (-42,-91), (0,-83), (42,-91), (32,-51), (0,-25), (-32,-51))
        poly(RED, (0,-83),(42,-91),(32,-51),(0,-25))
        for d in (-1, 1):
            poly(INK, (d*5,-60),(d*22,-73),(d*31,-72),(d*19,-60))
            star(d*35,-95,10)
        line(INK, 3, (-12,-47),(0,-42),(12,-47))
    elif kind == "scope":
        for a in (-37, 0, 37):
            line(GOLD, 5, (0,-60),(a,0))
        line(INK, 28, (-39,-44),(44,-87))
        line(BRASS, 21, (-39,-44),(44,-87))
        line(PALE, 6, (-39,-50),(44,-93))
        line(INK, 9, (37,-102),(53,-72))
        star(63,-97,9)
    elif kind == "camera":
        box(INK,-54,-67,108,67)
        box(GOLD,-52,-65,104,13)
        box(BRASS,-49,-47,98,43)
        box(INK,-19,-79,38,20)
        for r, col in ((30, INK),(26,PALE),(22,INK),(16,JADE),(10,NAVY)):
            oval(col,0,-32,r,r)
        star(8,-42,7)
    elif kind == "record":
        box(OAK,-50,-27,100,27)
        box(GOLD,-54,-25,108,4)
        line(BRASS,10,(30,-25),(26,-59),(-15,-68))
        poly(GOLD, (26,-53),(-25,-105),(-36,-40))
        oval(BRASS,-30,-72,23,34)
        oval(INK,-30,-72,16,25)
        oval(PALE,0,-13,7,5)
    else:
        for i, col in enumerate((OAK, JADE, RED, "#427CB0")):
            h = 68 + i*7
            box(INK, i*23-46,-h,23,h)
            box(col, i*23-44,-h+2,19,h-3)
            for y in (-h+12,-13):
                box(GOLD,i*23-44,y,19,3)


def _window(p, phase):
    rng = Random(124)
    top, mid, low = SKIES[phase]
    grad = Image.linear_gradient("L").resize((328*SCALE, 274*SCALE))
    glass = ImageOps.colorize(grad, top, low, mid=mid)
    q = Canvas(glass)
    if phase == "night":
        for _ in range(42):
            q.star(rng.randrange(12,315), rng.randrange(10,158), rng.choice([1,2,3]))
    q.oval(PAPER, 268, 69, 25, 25)
    if phase == "night":
        q.oval(top, 277, 64, 22, 22)
    for i in range(17):
        h = rng.randrange(66,158)
        x = 20*i
        q.box("#22304A", x, 274-h, 21, h)
        q.box("#435579", x+3, 274-h+3, 16, h)
        for y in range(280-h, 268, 13):
            q.box(rng.choice([GOLD,INK,INK]), x+7,y,7,5)
    p.box(INK, 363, 101, 354, 292)
    p.image.paste(glass, (376*SCALE,112*SCALE))
    for x in (374, 480, 596, 703):
        p.box(INK,x-4,108,8,281)
        p.box(BRASS,x-4,108,2,281)
    p.box(INK,370,214,338,8)
    p.box(GOLD,361,381,358,4)


def _scene(p, theme, phase):
    dark, wall, trim, fabric, accent = PALETTES[theme]
    p.box(dark, 0, 0, 1080, 490)
    for x in (31, 749):
        for d, col in ((0,trim),(5,BRASS),(7,dark),(19,wall)):
            p.box(col,x+d,111+d,300-2*d,316-2*d)
        for i in range(9):
            p.box(dark,x+27+i*30,135,2,265)
    for y, h, col in ((92,7,BRASS),(99,7,trim),(400,45,trim),(439,5,BRASS),(444,80,"#6A3E35")):
        p.box(col,0,y,1080,h)
    for x in range(-200,1400,91):
        p.line(trim,(x,444),(x+(x-540)*.35,523),width=3)
    p.oval(INK,540,492,370,29)
    p.oval(fabric,540,490,366,28)
    for w in (348,333,285):
        p.oval(accent,540,490,w,w/14,outline=True)
    _window(p, phase)
    for sign in (-1,1):
        u = 540+sign*178
        p.poly(trim, (u-sign*55,105),(u+sign*43,105),(u+sign*20,380),(u-sign*5,380),(u+sign*4,250))
        for i in (1,2,3):
            p.line(fabric, (u+sign*(i*20-58),108),(u+sign*(i*6-6),248),
                   (u+sign*(i*10-16),376),width=10)
        p.box(GOLD,u-16,246,44,7)
        for x in (540+sign*270,540+sign*430):
            p.line(GOLD,(x,103),(x,175),width=2)
            p.oval(BRASS,x,178,18,22)
            p.oval(PALE,x,178,15,18)
            p.oval(PAPER,x,176,8,15)
            p.box(trim,x-13,150,26,14)
            p.star(x,207,5)
        x = 540+sign*350
        if theme == "blue":
            for level in (182, 237):
                p.box(trim, x-54, level-50, 108, 51)
                for j, color in enumerate((OAK, JADE, GOLD, wall, BRASS, JADE, fabric, RED)):
                    h = 24 + ((j + level) * 7) % 22
                    p.box(color, x-48+j*12, level-h, 10, h)
                    p.box(PALE, x-48+j*12, level-h+6, 10, 2)
                p.box(GOLD, x-55, level, 110, 3)
            continue
        if theme == "jade":
            for i in (-1, 1):
                for k in range(8):
                    u = x + i*(113+sin(k)*4)
                    v = 136+k*15
                    p.line(JADE, (x+i*113, 113), (u, v), width=3)
                    p.oval(MINT if k%2 else JADE, u+(-1)**k*6, v, 6, 11)
        for r,c in ((56,trim),(52,BRASS),(49,INK),(43,wall)):
            p.oval(c,x,196,r,r)
        p.oval(PALE,x+9,184,13,13)
        p.poly(fabric,(x-39,206),(x-15,173),(x+21,211))
        p.poly(trim,(x-39,206),(x,190),(x+19,199),(x+38,183),(x+38,210),(x+14,230),(x-16,230))
        p.oval(GOLD,x,196,43,43,outline=True)
    for x in (42,1038):
        for i in range(-3,4):
            p.line(JADE,(x,398),(x+i*11,347+abs(i)*6),width=4)
            p.oval(MINT if i%2 else JADE,x+i*11,334+abs(i)*7,7,20)
        p.poly(BRASS,(x-23,393),(x+23,393),(x+14,455),(x-14,455))
        p.box(GOLD,x-25,390,50,9)


def _furniture(p, theme, x, y):
    p.oval(INK,x,y+89,115,9)
    if theme == "jade":
        for side in (-1, 1):
            u = x+side*85
            p.box(INK, u-13, y+6, 26, 82)
            p.box(JADE, u-10, y+6, 19, 76)
            for dx in (-5, 1, 7):
                p.box(MINT, u+dx, y+28, 1, 45)
            p.box(BRASS,u-15,y+78,30,8)
        p.box(INK,x-109,y+5,218,32)
        p.box(JADE,x-104,y+10,208,21)
        for dx in range(-90,91,30):
            p.star(x+dx,y+21,8,GOLD)
        p.box(INK,x-118,y-1,236,12)
        p.box(PAPER,x-117,y,234,6)
        p.box(BRASS,x-117,y+6,234,3)
        return
    if theme == "blue":
        p.box(INK,x-99,y+6,198,81)
        for dx in (-48,48):
            p.box("#33537F", x+dx-44,y+14,88,62)
            p.box("#182A43", x+dx-39,y+19,78,52)
            p.oval(GOLD,x+dx//3,y+43,4,4)
        p.box(BRASS,x-104,y+83,208,4)
    else:
        for d in (-1,1):
            p.box(INK,x+d*87-6,y+42,12,47)
            p.box(BRASS,x+d*87-5,y+81,10,8)
        for offset,color in ((0,INK),(5,BRASS),(8,OAK),(12,PALETTES[theme][2])):
            p.box(color,x-108+offset,y+4+offset,216-offset*2,68-offset*2)
        for dx in (-48,48):
            p.box(OAK,x+dx-43,y+21,86,36)
            p.box(GOLD,x+dx-14,y+32,28,5)
    p.box(INK,x-119,y,238,13)
    p.box(GOLD,x-117,y,234,4)


def interior_card(locale, name, number, theme, phase, details):
    p = Canvas(Image.new("RGB",(WIDTH*SCALE,620*SCALE),NAVY))
    _scene(p, theme, phase)
    placed = {slot:(kind,label) for slot, kind, label in details}
    for i,x in enumerate((190,540,890),1):
        y = 405 if i==2 else 370
        _furniture(p, theme, x, y)
        if i in placed:
            draw_piece(p, placed[i][0], x, y-3, 1.18 if i==2 else 1)
        else:
            p.oval(GOLD,x,y-3,48,4,outline=True)
    p.box(NAVY,0,0,1080,92)
    sheet = _Print(p.image.resize((WIDTH,620),Image.Resampling.LANCZOS))
    sheet.text(38,44,name,44,WHITE,style="serif",width=657,minimum=28)
    sheet.text(1040,45,f"{message(locale,'home.'+theme)}  ·  #{number}",24,GOLD,style="bold",anchor="rm",width=325)
    for i,x in enumerate((190,540,890),1):
        sheet.text(x,548,message(locale,f"home.slot{i}").upper(),18,GOLD,anchor="mm",style="bold")
        sheet.text(x,583,placed[i][1] if i in placed else message(locale,"home.vacant"),28,
                   WHITE if i in placed else ICE,style="bold",anchor="mm",width=330,minimum=21)
    return sheet.png()


def exhibit_card(locale, art, name, number, date, transfers):
    p = Canvas(Image.new("RGB",(WIDTH*SCALE,306*SCALE),NAVY))
    for r,c in ((139,RULE),(132,INK),(116,BRASS),(114,"#1D3D50")):
        p.oval(c,161,153,r,r)
    draw_piece(p, art, 161, 241, 1.68)
    sheet = _Print(p.image.resize((WIDTH,306),Image.Resampling.LANCZOS))
    sheet.text(337,66,message(locale,"home.collection").upper(),23,MINT,style="bold")
    sheet.text(333,135,name,51,WHITE,style="serif",width=703,minimum=30)
    sheet.pen.line((337,190,1034,190),RULE,width=2)
    sheet.text(337,239,message(locale,"home.provenance",id=number,date=date,n=transfers),
               24,GOLD,style="bold",width=700,minimum=18)
    return sheet.png()
