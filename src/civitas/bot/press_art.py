"""A personal copy of the front page. Never cache player-written text."""

from io import BytesIO

from PIL import Image, ImageOps

from .city_art import atlas
from .graphics import WIDTH, _Print, _font
from .localization import language_for_locale, message
from .waterfront import DISTRICTS, district_of, waterfront

INK = "#192C36"
PAPER = "#F6EBD3"
RED = "#993824"


def _wrap(text, size, width):
    font = _font("serif", size)
    rows = [""]
    for word in text.split():
        line = (rows[-1]+" "+word).strip()
        if rows[-1] and font.getlength(line) > width:
            rows.append(word)
        else:
            rows[-1] = line
    return rows


def front_page(locale, items, page=1):
    lead = items[0]
    height = 490 + 63*(len(items)-1) + (55 if len(items)>1 else 0)
    sheet = _Print(Image.new("RGB", (WIDTH, height), PAPER))
    d = sheet.pen
    d.rectangle((16, 16, 1063, height-17), outline=INK, width=2)
    d.line((40, 66, 1040, 66), INK, 2)
    sheet.text(44, 42, "C I V I T A S", 21, RED, style="bold")
    sheet.text(540, 42, message(locale, "paper.issue" if page == 1 else "paper.archive"),
               21, INK, style="bold", anchor="mm")
    sheet.text(1035, 42, lead.published_at.strftime("%d.%m.%Y"), 22, INK, style="mono", anchor="rm")
    sheet.text(540, 120, message(locale, "paper.title"), 82, INK, style="serif", anchor="mm", width=943)
    for y in (177, 184):
        d.line((40, y, 1040, y), INK, 3)
    # A two-ink engraving of the town centre, with no names or profile photos.
    caption = message(locale, "paper.front")
    if lead.draft.project:
        # Editorial illustration of the design, independent of construction status.
        district = district_of(lead.draft.project)
        x = 196 + 344 * DISTRICTS[district].index(lead.draft.project)
        row = waterfront(language_for_locale(locale), ("paid",)*3, district)
        town = Image.open(BytesIO(row)).crop((x-169, 12, x+169, 197))
        caption = message(locale, "city."+lead.draft.project.value).upper()
    else:
        town = Image.open(BytesIO(atlas(tuple((i, "") for i in range(6))))).crop((320, 22, 760, 177))
    town = ImageOps.colorize(town.convert("L"), INK, PAPER)
    sheet.image.paste(town.resize((397, 157), Image.Resampling.LANCZOS), (636, 224))
    for y in range(225, 381, 5):
        d.line((636, y, 1033, y), "#B0A58F")
    d.rectangle((631, 219, 1038, 386), outline=INK, width=2)
    sheet.text(835, 417, caption, 19, RED, anchor="mm", style="bold", width=390)
    category = message(locale, "paper."+lead.draft.category.value)
    sheet.text(47, 228, f"№ {lead.id}    /    {category.upper()}", 25, RED, style="bold", width=554)
    for size in range(52, 31, -2):
        lines = _wrap(lead.draft.headline, size, 555)
        if len(lines)*(size+6) <= 188:
            break
    for i, line in enumerate(lines[:4]):
        sheet.text(46, 285+i*(size+6), line, size, INK, style="serif", width=560)
    if len(items)>1:
        d.line((40, 458, 1040, 458), INK, 3)
        sheet.text(46, 486, message(locale, "paper.more"), 21, RED, style="bold")
        for i, item in enumerate(items[1:]):
            y = 540+i*63
            d.line((40, y-30, 1040, y-30), "#9D907F")
            sheet.text(48, y, f"№ {item.id}", 22, RED, style="bold", width=102)
            sheet.text(164, y, item.draft.headline, 29, INK, style="serif", width=650, minimum=22)
            sheet.text(1034, y, message(locale, "paper."+item.draft.category.value), 23, RED,
                       anchor = "rm", style="bold", width=205)
    return sheet.png()
