"""Optional bilingual listing copy. Prices and issuance stay with the asset operator."""

from dataclasses import dataclass, replace

from civitas.app.rewards import IMPORTS, PRIZES
from civitas.domain.assets import AssetKind

from .localization import language_for_locale


@dataclass(frozen=True, slots=True)
class Listing:
    kind: AssetKind
    ru: str
    en: str
    story_ru: str
    story_en: str
    art: str = ""

    @property
    def name(self):
        return f"{self.ru} / {self.en}"

    @property
    def purpose(self):
        return f"{self.story_ru}\n{self.story_en}"

    def copy(self, locale):
        return (self.ru, self.story_ru) if language_for_locale(locale) == "ru" else (self.en, self.story_en)


PROPERTIES = (
    Listing(AssetKind.HOUSING, "Мансарда над театром", "Theatre loft",
            "Из окна слышны репетиции. Устройте читку пьесы с неожиданным финалом.",
            "You can hear rehearsals through the window. Host a reading of a play with a twist."),
    Listing(AssetKind.HOUSING, "Домик смотрителя", "Keeper’s cottage",
            "Дом на краю волнолома. Пригласите команду парома на вечер морских историй.",
            "A cottage by the breakwater. Invite the ferry crew over for an evening of sea stories."),
    Listing(AssetKind.HOUSING, "Пентхаус «Зенит»", "Zenith penthouse",
            "Терраса над деловым кварталом. Организуйте приём в честь новой городской башни.",
            "A terrace above the business district. Host a reception for the newest tower."),
    Listing(AssetKind.HOUSING, "Квартира с зимним садом", "Conservatory flat",
            "Тихая гостиная среди лимонных деревьев. Соберите здесь первый книжный клуб.",
            "A quiet salon under lemon trees. Start a book club here."),
    Listing(AssetKind.OFFICE, "Редакция на набережной", "Waterfront newsroom",
            "За круглым столом помещается вся редакция. Выберите тему завтрашней первой полосы.",
            "The whole paper fits around one table. Pitch tomorrow’s front page."),
    Listing(AssetKind.OFFICE, "Студия «Эфир»", "On Air studio",
            "Студия для интервью. Придумайте позывные и пригласите первого гостя.",
            "An interview studio. Pick a call sign and invite your first guest."),
    Listing(AssetKind.OFFICE, "Салон на площади", "Square salon",
            "Зал с маленькой сценой. Проведите открытые дебаты о будущем одного района.",
            "A hall with a small stage. Hold a debate on the future of a district."),
    Listing(AssetKind.TRANSPORT, "Катер «Чайка»", "Gull motorboat",
            "Быстрый катер для прогулок по гавани. Предложите маршрут ночной экскурсии.",
            "A little motorboat for harbour trips. Plan a night tour."),
    Listing(AssetKind.TRANSPORT, "Ретро-трамвай № 7", "Vintage tram No. 7",
            "Исторический вагон. Дайте остановкам имена в честь событий летописи.",
            "A preserved tram. Name the stops after events in the chronicle."),
    Listing(AssetKind.TRANSPORT, "Фургон уличного кафе", "Food truck",
            "Кухня на колёсах. Придумайте фирменное блюдо городского фестиваля.",
            "A kitchen on wheels. Invent a signature dish for the city festival."),
    Listing(AssetKind.TOOLS, "Набор картографа", "Cartographer’s kit",
            "Компас и старый план улиц. Нарисуйте секретный маршрут между районами.",
            "A compass and an old street map. Sketch a secret route between districts.", "map"),
    Listing(AssetKind.TOOLS, "Печатный станок", "Printing press",
            "Ручной станок с медными литерами. Придумайте плакат или сатирическую листовку.",
            "A hand press with copper type. Design a poster or satirical leaflet."),
    Listing(AssetKind.EQUIPMENT, "Телескоп «Полярис»", "Polaris telescope",
            "Латунная труба и звёздный атлас. Дайте имя созвездию над городом.",
            "A brass telescope and star atlas. Name a constellation over the city.", "scope"),
    Listing(AssetKind.EQUIPMENT, "Камера «Кадр»", "Frame camera",
            "Плёночная камера первого выпуска. Придумайте сюжет для репортажа из прошлого.",
            "An early film camera. Stage a news report from the past.", "camera"),
    Listing(AssetKind.EQUIPMENT, "Патефон «Аврора»", "Aurora gramophone",
            "В футляре осталась одна пластинка. Что звучало на первом городском балу?",
            "One record is left in the case. What was playing at the first city ball?", "record"),
    Listing(AssetKind.EQUIPMENT, "Маяк в миниатюре", "Miniature lighthouse",
            "На донышке вырезана дата. Какое судно вошло в гавань в тот день?",
            "A date is carved into the base. Which ship sailed into port that day?", "beacon"),
    Listing(AssetKind.EQUIPMENT, "Медаль основания", "Founding medal",
            "На обороте оставили место для девиза. Какие слова выбрали бы вы?",
            "There is space for a motto on the back. What would you inscribe?", "medal"),
    Listing(AssetKind.EQUIPMENT, "Маска премьеры", "Opening night mask",
            "Актёр оставил маску после премьеры. Угадайте его последнюю реплику.",
            "An actor left this mask backstage. What was their closing line?", "mask"),
    Listing(AssetKind.EQUIPMENT, "Дирижабль «Ветер»", "Breeze airship",
            "Модель первого почтового рейса. Кому адресована открытка в гондоле?",
            "A model of the first airmail flight. Who is the postcard in its gondola for?", "airship"),
    Listing(AssetKind.EQUIPMENT, "Часы ратуши", "Town hall clock",
            "Стрелки замерли без десяти два. Найдите событие для этой минуты в летописи.",
            "The hands stopped at ten to two. Find a moment in the chronicle that fits.", "clock"),
    Listing(AssetKind.EQUIPMENT, "Снежный шар «Огни»", "City lights snow globe",
            "Внутри идёт снег даже в июле. Какой праздник отмечают жители миниатюрного города?",
            "It snows inside even in July. What is the tiny city celebrating?", "globe"),
)


_ART = {"signal": "beacon", "balloon": "airship", "sofa": "chair", "trolley": "cup"}
# External pieces are recognized in homes and resale, never in the operator's state catalogue.
_DISPLAY = PROPERTIES + tuple(
    Listing(AssetKind(item.kind), item.ru, item.en, ru, en, _ART.get(code, code))
    for catalog, ru, en in ((PRIZES, "Трофей d20", "d20 trophy"), (IMPORTS, "Внешний рынок", "Import"))
    for code, item in catalog.items() if item.kind
)


def piece_art(piece, fallback="books"):
    for item in _DISPLAY:
        if item.name == piece.name and item.purpose == piece.purpose:
            return item.art or fallback
    return fallback


def listing_name(name, locale):
    return next((item.copy(locale)[0] for item in _DISPLAY if item.name == name), name)


def localized(asset, locale):
    # Persist bilingual text so older records remain readable if the library changes.
    for item in _DISPLAY:
        if (asset.kind, asset.name, asset.purpose) == (item.kind, item.name, item.purpose):
            name, purpose = item.copy(locale)
            return replace(asset, name=name, purpose=purpose)
    return asset
