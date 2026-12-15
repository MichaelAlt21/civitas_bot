"""Optional bilingual listing copy. Prices and issuance stay with the asset operator."""

from dataclasses import dataclass, replace

from civitas.domain.assets import AssetKind

from .localization import language_for_locale


@dataclass(frozen=True, slots=True)
class Listing:
    kind: AssetKind
    ru: str
    en: str
    story_ru: str
    story_en: str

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
            "A compass and an old street map. Sketch a secret route between districts."),
    Listing(AssetKind.TOOLS, "Печатный станок", "Printing press",
            "Ручной станок с медными литерами. Придумайте плакат или сатирическую листовку.",
            "A hand press with copper type. Design a poster or satirical leaflet."),
    Listing(AssetKind.EQUIPMENT, "Телескоп «Полярис»", "Polaris telescope",
            "Латунная труба и звёздный атлас. Дайте имя созвездию над городом.",
            "A brass telescope and star atlas. Name a constellation over the city."),
    Listing(AssetKind.EQUIPMENT, "Камера «Кадр»", "Frame camera",
            "Плёночная камера первого выпуска. Придумайте сюжет для репортажа из прошлого.",
            "An early film camera. Stage a news report from the past."),
    Listing(AssetKind.EQUIPMENT, "Патефон «Аврора»", "Aurora gramophone",
            "В футляре осталась одна пластинка. Что звучало на первом городском балу?",
            "One record is left in the case. What was playing at the first city ball?"),
)


def listing_name(name, locale):
    return next((item.copy(locale)[0] for item in PROPERTIES if item.name == name), name)


def localized(asset, locale):
    # Persist bilingual text so older records remain readable if the library changes.
    for item in PROPERTIES:
        if (asset.kind, asset.name, asset.purpose) == (item.kind, item.name, item.purpose):
            name, purpose = item.copy(locale)
            return replace(asset, name=name, purpose=purpose)
    return asset
