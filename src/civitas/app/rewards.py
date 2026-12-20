"""Season defaults for earned memorabilia, imports and cosmetic commissions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    ru: str
    en: str
    price: int = 0
    kind: str = "equipment"
    hours: int = 0
    corporate: bool = False


# An empty kind denotes a service. Store a bilingual identity on transferable
# pieces so existing owners and future buyers see the same name in the registry.
PRIZES = {
    "bathtub": Item("Золотая ванна из Майами", "Miami gold bathtub"),
    "piano": Item("Рояль в бутылке", "Grand piano in a bottle"),
    "signal": Item("Неоновый маяк", "Neon lighthouse"),
    "balloon": Item("Латунный дирижабль", "Brass airship"),
    "key": Item("Ключ от хранилища", "Vault key"),
    "baton": Item("Палочка маэстро", "Maestro’s baton"),
    "model": Item("Павильон в миниатюре", "Expo scale model"),
    "sofa": Item("Бархатное кресло", "Velvet armchair"),
    "globe": Item("Звёздный глобус", "Celestial globe"),
    "cat": Item("Фарфоровый кот мэра", "Mayor’s porcelain cat"),
    "film": Item("Золотая хлопушка", "Golden clapperboard"),
    "trolley": Item("Кубок гонщика", "Racer’s cup"),
}
SPECIAL = {
    "baths": "bathtub", "dock": "piano", "network": "signal", "airship": "balloon",
    "band": "baton", "vault": "key", "expo": "model", "cat": "cat", "film": "film", "race": "trolley",
}

# Proposed catalogue. All items are optional, paid once, with no automatic renewal.
IMPORTS = {
    "chair": Item("Кресло «Ривьера»", "Riviera armchair", 65),
    "cabinet": Item("Витрина из палисандра", "Rosewood cabinet", 95),
    "car": Item("Кабриолет «Аврора»", "Aurora convertible", 350, "transport"),
    "medal": Item("Памятная медаль города", "City commemorative medal", 45),
    "crown": Item("Шпиль из хрусталя", "Crystal spire", 220, "", corporate=True),
    "neon": Item("Подсветка башни", "Tower lights", 48, "", 72, True),
    "ad": Item("Реклама фирмы на панораме", "Skyline advertising", 60, "", 24, True),
    "party": Item("Вечер частных встреч", "Private reception", 80, "", 24),
}


def prize(code, tier):
    return SPECIAL.get(code, "sofa" if tier == 2 else "globe")


def drop_rate(tier, rules):
    return rules.drop_percent[tier-2] if tier >= 2 else 0


def progress_change(points, eighths, available):
    """Keep progress outside the ledger. Never create negative progress or debt."""
    if eighths >= 0:
        return divmod(points + eighths, 8)
    charge, fraction = divmod(-eighths, 8)
    return -min(available, charge), max(0, points - fraction)

