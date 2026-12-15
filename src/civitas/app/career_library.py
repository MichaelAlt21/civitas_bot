"""Optional one-seat presets. Operators decide what to open in the current season."""

from dataclasses import dataclass

from .careers import DEFAULT_ROSTER, Terms


@dataclass(frozen=True, slots=True)
class Profession:
    terms: Terms
    idea_ru: str
    idea_en: str


PROFESSIONS = (
    Profession(DEFAULT_ROSTER[0], "На причале забыли ящик без адреса. Придумайте, как найти владельца.",
               "A crate with no address was left on the pier. Find its owner."),
    Profession(DEFAULT_ROSTER[1], "Доставьте письмо человеку, которого в городе знают только по прозвищу.",
               "Deliver a letter to someone known only by a nickname."),
    Profession(DEFAULT_ROSTER[2], "Выберите из летописи три события для новой экспозиции.",
               "Pick three moments from the chronicle for a new exhibition."),
    Profession(DEFAULT_ROSTER[3], "Объявите об изменении маршрута из-за городской ярмарки.",
               "Announce a route change for the city fair."),
    Profession(DEFAULT_ROSTER[4], "Предложите необычное освещение городского моста.",
               "Design a light display for the city bridge."),
    Profession(DEFAULT_ROSTER[5], "Придумайте полезную функцию для следующей версии городских сервисов.",
               "Pitch a feature for the next version of the city services."),
    Profession(Terms("Расклейщик афиш", "Bill poster", 1, 1),
               "Напишите афишу первого выступления вымышленной группы.", "Write a poster for a fictional band’s debut."),
    Profession(Terms("Смотритель маяка", "Lighthouse keeper", 1, 2),
               "Опишите странный огонёк, который виден с маяка в тумане.", "Describe a strange light in the fog."),
    Profession(Terms("Уличный музыкант", "Street musician", 1, 3, 0, 12),
               "Спросите прохожих, какой должна быть первая песня о городе.",
               "Ask passers-by what the first song about the city should sound like."),
    Profession(Terms("Экскурсовод", "City guide", 1, 3, 10),
               "Составьте прогулку по трём местам, связанным с одним президентом.",
               "Plan a walk through three places connected to one president."),
    Profession(Terms("Фотокорреспондент", "Photojournalist", 1, 4, 10, 18),
               "Придумайте три подписи к одной панораме для разных газет.",
               "Write three captions for one skyline in three different papers."),
    Profession(Terms("Ведущий радио", "Radio host", 1, 5, 16, 24),
               "Возьмите короткое интервью у двух конкурирующих предпринимателей.",
               "Interview two rival business owners."),
    Profession(Terms("Реставратор", "Art restorer", 1, 6, 25, 25),
               "Что обнаружилось под краской на старом портрете в музее?",
               "What did you uncover beneath the paint of an old museum portrait?"),
    Profession(Terms("Капитан парома", "Ferry captain", 1, 7, 40, 20),
               "Назовите новый маршрут и напишите приветствие пассажирам.",
               "Name a new route and welcome its first passengers."),
    Profession(Terms("Астроном", "Astronomer", 1, 9, 50, 55),
               "Объявите конкурс на название новой кометы над городом.",
               "Hold a contest to name a comet above the city."),
)


def match(terms):
    return next((p for p in PROFESSIONS if (p.terms.name_ru, p.terms.name_en) ==
                 (terms.name_ru, terms.name_en)), None)
