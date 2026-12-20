"""Quick jobs. Rules and probabilities are independent of Discord and the storage backend."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from .seasons import city_time, conditions

CAPACITY = 5
REFILL = timedelta(minutes=45)


class DiceError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class DiceRules:
    targets: tuple[int, ...] = (7, 11, 15, 20)
    rewards: tuple[int, ...] = (1, 2, 3, 5)
    group_targets: tuple[int, ...] = (7, 11, 10, 9)
    drop_percent: tuple[int, ...] = (8, 20)
    boost_hours: int = 3
    team_cap: int = 4
    age_cap: int = 2
    practice_cap: int = 2
    rotation_minutes: int = 60

    def __post_init__(self):
        if (len(self.targets) != 4 or len(self.rewards) != 4
                or any(type(n) is not int or not 2 <= n <= 20 for n in self.targets)
                or any(type(n) is not int or not 1 <= n <= 1000000 for n in self.rewards)
                or len(self.group_targets) != 4
                or any(type(n) is not int or not 2 <= n <= 20 for n in self.group_targets)
                or len(self.drop_percent) != 2
                or any(type(n) is not int or not 0 <= n <= 100 for n in self.drop_percent)
                or not 1 <= self.boost_hours <= 168
                or any(a >= b for seq in (self.targets, self.rewards) for a, b in zip(seq, seq[1:]))
                or not 1 <= self.rotation_minutes <= 1440
                or any(not 0 <= n <= 10 for n in (self.team_cap, self.age_cap, self.practice_cap))):
            raise ValueError("Invalid d20 rules")


@dataclass(frozen=True, slots=True)
class Energy:
    left: int = CAPACITY
    next_at: datetime | None = None

    def current(self, now: datetime):
        if self.next_at is None or now < self.next_at:
            return self
        gained = 1 + (now - self.next_at) // REFILL
        if gained + self.left >= CAPACITY:
            return Energy()
        return Energy(self.left + gained, self.next_at + gained * REFILL)

    def spend(self, now: datetime):
        energy = self.current(now)
        if not energy.left:
            raise DiceError("empty")
        return Energy(energy.left - 1, energy.next_at or now + REFILL)


@dataclass(frozen=True, slots=True)
class Template:
    audience: str
    ru: str
    en: str
    info_ru: str
    info_en: str
    specialty: str = ""
    outdoors: bool = False
    night: bool = False


# Stable codes are persisted with each publication. User-created jobs qualify for the general profession pool.
TEMPLATES = {
    "cat": Template("all", "Кот мэра", "The mayor’s cat", "Снимите кота с флюгера до начала дебатов.",
                    "Get the cat off the weather vane before the debate.", outdoors=True),
    "radio": Template("all", "Ночной эфир", "Late night radio", "Спасите эфир, пока ведущий ищет свои записи.",
                      "Keep the show running while the host looks for their notes.", night=True),
    "race": Template("all", "Гонка на тележках", "Cart race", "Доставьте десерт в Сенат до того, как он растает.",
                     "Rush dessert to the Senate before it melts.", outdoors=True),
    "opera": Template("all", "Дублёр на премьере", "Opening night", "Подмените пропавшего тенора в третьем акте.",
                      "Stand in for the missing tenor in act three.", night=True),
    "film": Template("all", "Погоня в один дубль", "One-take chase", "Сыграйте каскадёра в городском кино.",
                     "Perform a stunt for a local film.", outdoors=True),
    "lost": Template("all", "Куда исчезла печать?", "Where is the seal?", "Найдите печать до открытия заседания.",
                     "Find the missing seal before the meeting."),
    "light": Template("all", "Свет в старом порту", "Old port lights", "Зажгите фонари для ночной экскурсии.",
                      "Light the way for the night tour.", night=True),
    "cafe": Template("all", "Кофе для посла", "Coffee for the ambassador", "Угадайте рецепт по дипломатической ноте.",
                     "Recreate a coffee recipe from a diplomatic note."),
    "shift": Template("profession", "Срочная смена", "Urgent shift", "Покажите стажёрам, как работает мастер.",
                      "Show the trainees how a professional handles the job."),
    "dock": Template("profession", "Рояль на причале", "Piano on the pier", "Перенесите рояль через качающийся трап.",
                     "Carry a grand piano across a swaying gangway.", "dock", True),
    "network": Template("profession", "Интернет на маяке", "Lighthouse Wi-Fi", "Верните связь смотрителю до рассвета.",
                        "Reconnect the lighthouse keeper before dawn.", "it", night=True),
    "baths": Template("owner", "Золотые ванны в Майами", "Gold bathtubs for Miami", "Доставьте ванны без единой царапины.",
                      "Deliver the bathtubs without a scratch."),
    "expo": Template("owner", "Павильон на ЭКСПО", "Expo pavilion", "Представьте фирму иностранным инвесторам.",
                     "Pitch your company to visiting investors."),
    "client": Template("staff", "Клиент из будущего", "Client from the future", "Разберитесь с заказом, который поступит завтра.",
                       "Process an order that will arrive tomorrow."),
    "launch": Template("staff", "Ночная отгрузка", "Night shipment", "Успейте отгрузить партию до закрытия порта.",
                       "Load the cargo before the port shuts.", night=True),
    "airship": Template("group", "Дирижабль над площадью", "Airship over the square", "Вместе удержите швартовы.",
                        "Hold the mooring lines together.", outdoors=True),
    "band": Template("group", "Оркестр без дирижёра", "No conductor", "Начните гимн одновременно.",
                     "Start the anthem in unison."),
    "vault": Template("group", "Три ключа", "Three keys", "Поверните ключи от городского хранилища одновременно.",
                      "Turn the city vault keys at the same moment."),
}


@dataclass(frozen=True, slots=True)
class Worker:
    citizen: int
    user: int
    company: int | None = None
    founded: datetime | None = None
    employees: int = 0
    profession: str | None = None
    employer: int | None = None
    started: datetime | None = None
    wins: int = 0
    boosts: tuple[str, ...] = ()

    def eligible(self, task: Template):
        if task.audience == "owner":
            return self.company is not None
        if task.audience == "staff":
            return self.employer is not None
        if task.audience == "profession":
            return self.profession is not None and (not task.specialty or task.specialty == self.profession)
        return task.audience in ("all", "group")

    def modifiers(self, task: Template, now: datetime, offset: int, rules: DiceRules):
        if not self.eligible(task):
            raise DiceError("denied")
        result = {}
        if task.audience in self.boosts:
            result["souvenir"] = 1
        if task.audience == "owner":
            result["team"] = min(rules.team_cap, self.employees)
            result["age"] = min(rules.age_cap, max(0, (now - self.founded).days // 14))
        if task.audience in ("profession", "staff"):
            result["skill"] = 1 + min(rules.age_cap, max(0, (now - self.started).days // 14))
        result["practice"] = min(rules.practice_cap, self.wins // 10)
        local = city_time(now, offset)
        if task.outdoors:
            weather = conditions(local).weather
            result["weather." + weather] = {"clear": 1, "clouds": 0}.get(weather, -1)
        if task.night:
            result["night"] = int(local.hour >= 20 or local.hour < 6)
        return result


def wins(face: int, bonus: int, target: int) -> bool:
    if type(face) is not int or not 1 <= face <= 20:
        raise ValueError("Invalid d20")
    return face == 20 or (face != 1 and face + bonus >= target)


def chance(bonus: int, target: int) -> int:
    return sum(wins(i, bonus, target) for i in range(1, 21)) * 5


def required(size: int, rule: str) -> int:
    return {"half": (size + 1) // 2, "majority": size // 2 + 1, "all": size}[rule]
