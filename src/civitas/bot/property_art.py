"""Category vignettes for the property catalogue. Only public listing fields are drawn."""

from PIL import Image

from civitas.app.districts import Facade
from civitas.domain.assets import AssetKind

from .city_art import _houses, _workshop
from .district_art import _tower
from .graphics import GOLD, ICE, MINT, NAVY, RULE, WHITE, WIDTH, _Print
from .landmarks import marina
from .lighting import heavens, sky
from .localization import message
from .residence_art import draw_piece
from .waterfront import _observatory


def property_card(locale, kind, number, name, price, art=None):
    phase = {
        AssetKind.HOUSING: "evening", AssetKind.TRANSPORT: "day", AssetKind.OFFICE: "night",
        AssetKind.TOOLS: "morning", AssetKind.EQUIPMENT: "night",
    }[kind]
    height = 246
    p = sky(height, 194, phase)
    heavens(p, phase, 66, 58, 26)
    for i in range(18):
        h = 30 + (i * 47) % 61
        p.box("#37486B", i*21, 202-h, 21, h)
        p.box("#293952", i*21, 202-h, 6, h)
        for y in range(211-h, 189, 14):
            p.box(GOLD if i%2 else ICE, i*21+10, y, 5, 6)
    p.box(NAVY, 0, 192, 370, 54)
    if art:
        p.box(NAVY, 0, 0, 365, height)
        for radius, color in ((95, RULE), (90, GOLD), (88, "#1D3D50")):
            p.oval(color, 182, 101, radius, radius)
        draw_piece(p, art, 182, 170, 1.34)
    elif kind == AssetKind.TRANSPORT:
        p.box("#195677", 0, 144, 370, 55)
        marina(p, 180)
    elif kind == AssetKind.OFFICE:
        _tower(p, 177, 196, Facade.SAPPHIRE, 2, .86)
    elif kind == AssetKind.HOUSING:
        _houses(p, 180)
    elif kind == AssetKind.EQUIPMENT:
        _observatory(p, 180)
    else:
        _workshop(p, 180)
    p.box(NAVY, 0, 195, 365, height-195)
    p.box(NAVY, 365, 0, WIDTH-365, height)
    p.box(GOLD, 365, 0, 3, height)
    sheet = _Print(p.image.resize((WIDTH, height), Image.Resampling.LANCZOS))
    sheet.pen.line((412, 154, 1034, 154), RULE, width=2)
    sheet.text(180, 220, "C I V I T A S", 21, GOLD, anchor="mm", style="bold")
    sheet.text(412, 46, message(locale, f"assets.kind.{kind.value}").upper(), 24, MINT, style="bold")
    sheet.text(1034, 46, f"#{number}", 25, ICE, style="mono", anchor="rm", width=300)
    sheet.text(410, 103, name, 49, WHITE, style="serif", width=626, minimum=30)
    sheet.text(412, 197, message(locale, "assets.catalog.title"), 25, ICE, width=315)
    sheet.text(1034, 197, price, 40, GOLD, anchor="rm", style="bold", width=300, minimum=22)
    return sheet.png()
