"""Discord job board and work slips. Only the unprinted port panorama is cached."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache
from math import cos, pi, sin

from PIL import Image, ImageOps

from civitas.domain.jobs import JobClaimStatus, JobTask
from civitas.domain.private_jobs import PrivateJob

from .graphics import WIDTH, _font, _Print
from .illustration import PAPER, SCALE, Canvas
from .localization import language_for_locale, message

INK = "#0C2037"
PANEL = "#142F45"
MINT = "#84E8CD"
GOLD = "#FFCB7B"
CORAL = "#FF9B83"
ICE = "#B5CDDA"
SEA = "#236975"
RUST = "#CD5C3E"


@dataclass(frozen=True, slots=True)
class Listing:
    """Only display fields. No proof, private reasons, worker or payment identifiers."""
    number: int
    title: str
    reward: int
    deadline: datetime
    category: str
    state: str
    company_id: int | None = None
    was_claimed: bool = False
    was_submitted: bool = False

    @classmethod
    def npc(cls, task: JobTask, status: JobClaimStatus | None = None, *, available=True):
        state = status.value.lower() if status else "open" if available else "unavailable"
        return cls(task.id, task.title, task.reward, task.expires_at, task.category.value, state)

    @classmethod
    def company(cls, job: PrivateJob):
        return cls(job.id, job.title, job.amount, job.deadline, "company", job.status.value.lower(),
                   job.company_id, job.claimed_at is not None, job.submitted_at is not None)

    def category_label(self, locale):
        if self.company_id is not None:
            return message(locale, "board.company", number=str(self.company_id))
        return message(locale, "jobs.category." + self.category)

    def tag(self, locale):
        return self.category_label(locale) if self.state == "open" else message(locale, "board." + self.state)

    def description(self, locale, symbol):
        return f"{self.reward} {symbol} · {self.tag(locale)} · {_date(self.deadline)} UTC"

    def at(self, instant: datetime):
        """Show a missed deadline without changing the recorded job status."""
        if self.state in ("open", "claimed") and instant >= self.deadline:
            return replace(self, state="expired", was_claimed=self.state == "claimed")
        return self


def _crane(p, x, y, side):
    # Lattice tower, counterweight and a suspended crate.
    for a in (-8, 8):
        p.box(INK, x+a-2, y+27, 5, 112)
    for i in range(6):
        b = y+30+i*17
        p.line(INK, (x-8, b), (x+8, b+17), width=2)
    p.line(INK, (x-8, y+30), (x, y), (x+8, y+30), width=3)
    p.line(INK, (x-37*side, y+28), (x, y), (x+100*side, y+28), width=2)
    p.line(INK, (x-38*side, y+30), (x+109*side, y+30), width=7)
    p.line(GOLD, (x-38*side, y+26), (x+109*side, y+26), width=1.5)
    p.box(INK, x-30*side-9, y+30, 18, 13)
    p.box(INK, x-15, y+30, 30, 20)
    p.box(GOLD, x-10, y+35, 8, 8)
    a = x+83*side
    p.line(INK, (a, y+32), (a, y+64), width=2)
    p.line(INK, (a-15, y+74), (a, y+62), (a+15, y+74), width=2)
    p.box(INK, a-18, y+74, 36, 20)
    p.box(RUST, a-16, y+76, 32, 16)
    for i in range(-12, 16, 6):
        p.box(GOLD, a+i, y+77, 2, 13)
    p.star(x, y, 5, PAPER)


@lru_cache(maxsize=1)
def _harbor():
    size = (WIDTH*SCALE, 262*SCALE)
    ramp = Image.linear_gradient("L").resize(size)
    p = Canvas(ImageOps.colorize(ramp, "#34486A", "#F6BF72", mid="#CE6E59", midpoint=83, whitepoint=157))
    for r in (101, 107, 124):
        p.oval(GOLD, 814, 139, r, r, outline=True)
    for i in range(30):
        a = pi*i/30
        p.line(GOLD, *((814+r*cos(a), 139-r*sin(a)) for r in (108, 123 if i%5 == 0 else 115)))
    p.oval("#FFE298", 814, 139, 94, 94)
    for y in range(57, 158, 6):
        w = (94**2-(y-139)**2)**.5
        p.line("#F4AA62", (814-w, y), (814+w, y), width=1.5)
    for x, y in ((630, 41), (754, 26), (1037, 57), (590, 77)):
        p.star(x, y, 5)
    for x, y in ((759, 79), (787, 67), (920, 47)):
        p.line(INK, (x-11, y-4), (x-4, y-3), (x, y+1), (x+6, y-4), (x+10, y-5), width=2)
    for i, color in enumerate(("#A6575C", "#554261", "#253D56")):
        ridge = [(x, 132+19*i+12*sin(x/23+i)+4*cos(x/7)) for x in range(410, WIDTH+5, 5)]
        p.poly(color, *ridge, (WIDTH, 201), (410, 201))
    for x in range(470, WIDTH, 21):
        y = 169+12*cos(x/8)
        p.box(INK, x, y, 20, 44)
        for dx in (4, 11):
            p.box(GOLD, x+dx, y+6, 3, 6)
    _crane(p, 668, 60, 1)
    _crane(p, 977, 33, -1)
    p.box(INK, 0, 192, WIDTH, 70)
    for i in range(48):
        x = 540+(i*97)%524
        y = 198+i%7*6
        p.line((SEA, "#338C92", "#DFA064")[i%3], (x, y), (x+23+i%27, y), width=1.6)
    # Container ship, bridge and navigation lights.
    p.poly(INK, (679, 183), (951, 183), (925, 219), (711, 219))
    p.poly(RUST, (696, 202), (937, 202), (925, 217), (711, 217))
    p.box(PAPER, 679, 183, 272, 3)
    p.box(GOLD, 735, 220, 178, 2)
    p.box(INK, 846, 100, 4, 52)
    p.box(INK, 839, 110, 19, 3)
    p.box(PAPER, 822, 129, 51, 55)
    p.box(INK, 815, 125, 65, 6)
    for a in range(827, 872, 11):
        p.box(INK, a, 135, 7, 11)
    for i, (x, y) in enumerate(((719, 164), (769, 164), (769, 144), (819, 164), (869, 164), (869, 144))):
        p.box(INK, x, y, 50, 20)
        p.box((SEA, RUST, GOLD)[i%3], x+2, y+2, 46, 16)
        for a in range(x+6, x+46, 7):
            p.box(INK, a, y+4, 1, 12)
    fade = Image.linear_gradient("L").rotate(90).point(lambda i: max(0, min(255, (i-126)*8))).resize(size)
    image = Image.composite(p.image, Image.new("RGB", size, INK), fade)
    return image.resize((WIDTH, 262), Image.Resampling.LANCZOS)


_COLORS = {"industry": GOLD, "services": MINT, "events": CORAL, "logistics": "#91C9FF", "company": "#D0B4F8"}


def _icon(d, x, y, kind):
    c = _COLORS[kind]
    d.rounded_rectangle((x-30, y-30, x+30, y+30), 12, fill=INK, outline=c, width=2)
    if kind == "industry":
        d.polygon([(x-19,y+14), (x-19,y-4), (x-5,y-13), (x-5,y-4), (x+8,y-13),
                   (x+8,y-3), (x+12,y-3), (x+12,y-17), (x+18,y-17), (x+18,y+14)], fill=c)
        for a in (-14,-4,6):
            d.rectangle((x+a,y+3,x+a+5,y+9), fill=INK)
    elif kind == "logistics":
        d.polygon([(x,y-19), (x+18,y-9), (x+18,y+9), (x,y+19), (x-18,y+9), (x-18,y-9)], fill=c)
        d.line((x-18,y-10,x,y,x+18,y-10), INK, 3)
        d.line((x,y,x,y+19), INK, 3)
        d.line((x-9,y-14,x+9,y-5,x+9,y+2), INK, 3)
    elif kind == "events":
        d.polygon([(x+round(cos(i*pi/5-pi/2)*(21 if i%2 == 0 else 10)),
                    y+round(sin(i*pi/5-pi/2)*(21 if i%2 == 0 else 10))) for i in range(10)], fill=c)
    elif kind == "services":
        d.line((x-12,y+12,x+9,y-9), c, 9)
        d.ellipse((x-18,y+6,x-6,y+18), fill=c)
        d.ellipse((x-3,y-19,x+19,y+3), fill=c)
        d.line((x+22,y-21,x+7,y-6), INK, 9)
    else:
        d.rounded_rectangle((x-8,y-17,x+8,y), 3, outline=c, width=3)
        d.rounded_rectangle((x-19,y-10,x+19,y+14), 4, fill=c)
        d.line((x-19,y,x+19,y), INK, 3)
        d.rectangle((x-3,y-3,x+3,y+4), fill=c)


def _paper(height):
    image = Image.new("RGB", (WIDTH, height), INK)
    image.paste(_harbor())
    sheet = _Print(image)
    d = sheet.pen
    d.rectangle((14, 14, WIDTH-15, height-15), outline="#D9AC69", width=2)
    for a in (14, WIDTH-15):
        for b in (14, height-15):
            d.polygon(((a-6,b),(a,b-6),(a+6,b),(a,b+6)), fill=GOLD)
    return sheet


def _date(deadline):
    return deadline.astimezone(UTC).strftime("%d.%m · %H:%M")


def profession(locale, position):
    return position.terms.name_ru if language_for_locale(locale) == "ru" else position.terms.name_en


def vacancies(locale, positions, symbol, page=1):
    sheet = _paper(311 + 94*len(positions))
    sheet.text(52, 62, "C I V I T A S", 23, GOLD, style="bold")
    sheet.text(50, 127, message(locale, "ui.careers"), 57, PAPER, style="serif", width=478)
    sheet.text(54, 196, message(locale, "jobs.page.title", title=message(locale, "career.heading"),
                              page=str(page)), 27, MINT, style="bold", width=496)
    for x, key in ((128, "position"), (605, "open"), (797, "daily"), (1024, "entry")):
        sheet.text(x, 255, message(locale, "career."+key).upper(), 22, ICE, style="bold",
                   anchor="lm" if x == 128 else "rm")
    for i, p in enumerate(positions):
        y = 326 + 94*i
        d = sheet.pen
        d.rounded_rectangle((36, y-43, 1044, y+43), 12, fill=PANEL if i%2 == 0 else "#112B40")
        cost = p.terms.training + p.terms.gear
        level = 0 if not cost else 1 if cost < 50 else 2
        colour = (MINT, ICE, GOLD)[level]
        for j in range(level+1):
            h = y + 8*level - 16*j
            d.line([(61,h+5),(81,h-6),(101,h+5)], colour, 6, joint="curve")
        sheet.text(128, y-13, profession(locale, p), 29, PAPER, style="bold", width=328, minimum=22)
        tier = ("basic", "middle", "senior")[level]
        sheet.text(128, y+20, message(locale, "career."+tier).upper(), 17, colour, style="bold")
        sheet.text(605, y, f"{p.free} / {p.terms.slots}", 28, MINT if p.free else CORAL,
                   anchor="rm", style="bold", width=145)
        sheet.text(797, y, f"{p.terms.daily} {symbol}", 31, GOLD, anchor="rm", style="bold", width=177)
        fee = f"{p.price} {symbol}" if p.price else message(locale, "career.free")
        sheet.text(1024, y, fee, 26, ICE if p.price else MINT, anchor="rm", style="bold", width=203)
    return sheet.png()


def board(locale, rows: tuple[Listing, ...], symbol, section, page):
    sheet = _paper(306 + 100*len(rows))
    sheet.text(52, 62, "C I V I T A S", 23, GOLD, style="bold")
    sheet.text(52, 127, message(locale, "board.title"), 56, PAPER, style="serif", width=478)
    subtitle = message(locale, "jobs.page.title", title=message(locale, section), page=str(page))
    sheet.text(54, 196, subtitle, 29, MINT, style="bold", width=505, minimum=22)
    if not rows:
        sheet.text(54, 254, message(locale, "board.empty"), 24, ICE, width=490)
        return sheet.png()
    for a, key in ((132, "board.task"), (747, "art.reward"), (1024, "board.due")):
        sheet.text(a, 256, message(locale, key).upper(), 22, ICE, style="bold", anchor="lm" if a == 132 else "rm")
    for i, row in enumerate(rows):
        y = 324 + 100*i
        sheet.pen.rounded_rectangle((36, y-46, 1044, y+46), 11, fill=PANEL if i%2 == 0 else "#112B40")
        _icon(sheet.pen, 85, y, row.category)
        amount = f"{row.reward} {symbol}"
        # Make space for large company rewards before shortening the title.
        reward_width = min(373, max(141, 19*len(amount)))
        text_width = 592 - reward_width
        sheet.text(135, y-17, row.title, 31, PAPER, style="bold", width=text_width, minimum=27)
        sheet.text(135, y+20, f"#{row.number}   ·   {row.tag(locale)}", 23, _COLORS[row.category], width=text_width)
        sheet.text(747, y, amount, 33, GOLD, style="bold", anchor="rm", width=reward_width, minimum=16)
        sheet.text(1024, y, _date(row.deadline), 28, PAPER, style="mono", anchor="rm", width=255)
    return sheet.png()


def _steps(state, claimed, submitted):
    if state == "unavailable":
        return ("unavailable",)
    if state in ("cancelled", "expired"):
        steps = ["open"]
        if claimed:
            steps.append("claimed")
        if submitted:
            steps.append("submitted")
        return (*steps, state)
    return ("open", "claimed", "submitted", state if state in ("disputed", "rejected") else "paid")


def _track(sheet, locale, y, state, *, claimed=False, submitted=False):
    steps = _steps(state, claimed, submitted)
    active = steps.index(state)
    accent = MINT
    if state in ("rejected", "cancelled", "unavailable", "expired"):
        accent = CORAL
    elif state == "disputed":
        accent = GOLD
    centers = [540] if len(steps) == 1 else [147+i*786//(len(steps)-1) for i in range(len(steps))]
    d = sheet.pen
    d.rounded_rectangle((39, y-43, 1041, y+88), 17, fill=PANEL)
    for i, x in enumerate(centers[1:], 1):
        d.line((centers[i-1], y, x, y), MINT if i<=active else "#45627B", 4)
    for i, (x, name) in enumerate(zip(centers, steps, strict=True)):
        color = accent if i == active else MINT if i < active else "#6B889C"
        if i == active:
            d.ellipse((x-28, y-28, x+28, y+28), fill=PANEL, outline=color, width=2)
        d.ellipse((x-19, y-19, x+19, y+19), fill=color if i<=active else INK, outline=color, width=3)
        if i < active or name == state == "paid":
            d.line((x-10,y,x-3,y+7,x+10,y-7), INK, 5)
        else:
            sheet.text(x, y-1, "!" if i == active and accent != MINT else str(i+1),
                       24, INK if i<=active else ICE, anchor="mm", style="bold")
        sheet.text(x, y+51, message(locale, "board." + name), 27, color if i<=active else ICE,
                   style="bold", anchor="mm", width=213, minimum=21)


def _title(sheet, title):
    title = " ".join(title.split())
    font = _font("serif", 34)
    if font.getlength(title) <= 521 or " " not in title:
        sheet.text(48, 128, title, 45, PAPER, style="serif", width=521, minimum=32)
        return
    breaks = [i for i, char in enumerate(title) if char == " " and font.getlength(title[:i]) <= 521]
    if not breaks:
        sheet.text(48, 128, title, 34, PAPER, style="serif", width=521)
        return
    split = breaks[-1]
    sheet.text(48, 105, title[:split], 34, PAPER, style="serif", width=521)
    sheet.text(48, 146, title[split+1:], 34, PAPER, style="serif", width=521, minimum=29)


def job_card(locale, row: Listing, symbol):
    sheet = _paper(485)
    sheet.text(50, 58, f"CIVITAS    /    {row.category_label(locale)}    ·    #{row.number}",
               24, _COLORS[row.category], style="bold", width=519, minimum=18)
    _title(sheet, row.title)
    sheet.text(48, 212, f"{row.reward} {symbol}", 58, GOLD, style="bold", width=512, minimum=20)
    sheet.pen.line((47, 266, 1033, 266), "#435669", width=2)
    sheet.text(50, 305, message(locale, "art.deadline"), 29, ICE, style="bold")
    stamp = row.deadline.astimezone(UTC).strftime("%d.%m.%Y   ·   %H:%M UTC")
    sheet.text(1030, 305, stamp, 32, PAPER, style="mono", anchor="rm")
    _track(sheet, locale, 374, row.state, claimed=row.was_claimed, submitted=row.was_submitted)
    return sheet.png()


def claim_update(locale, number, status: JobClaimStatus):
    sheet = _paper(410)
    sheet.text(52, 64, f"C I V I T A S    /    NPC    ·    #{number}", 24, GOLD, style="bold", width=495)
    sheet.text(52, 143, message(locale, "board." + status.value.lower()), 51, PAPER, style="serif", width=510)
    _track(sheet, locale, 289, status.value.lower())
    return sheet.png()
