from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from civitas.app.dice import DiceRules, Energy, DiceError, TEMPLATES, Worker, chance, wins, required
from civitas.app.exchange import settlement

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_energy_does_not_reset_running_timer_or_bank_overflow():
    charges = Energy().spend(NOW).spend(NOW+timedelta(minutes=44))
    assert charges.left == 3 and charges.current(NOW+timedelta(minutes=45)).left == 4
    for _ in range(3):
        charges = charges.spend(NOW+timedelta(minutes=44))
    with pytest.raises(DiceError, match="empty"):
        charges.spend(NOW+timedelta(minutes=44))
    assert charges.current(NOW+timedelta(minutes=224)).left == 4
    assert charges.current(NOW+timedelta(minutes=225)) == Energy()
    assert charges.spend(NOW+timedelta(days=1)).next_at == NOW+timedelta(days=1, minutes=45)


def test_delivery_to_miami_and_critical_bounds():
    worker = Worker(10, 110, company=5, founded=NOW-timedelta(weeks=4), employees=3, wins=20)
    mods = worker.modifiers(TEMPLATES["baths"], NOW, 3, DiceRules())
    assert mods == {"team": 3, "age": 2, "practice": 2}
    assert chance(sum(mods.values()), 20) == 40
    assert wins(15, 7, 20)
    assert not wins(1, 30, 7) and wins(20, -1, 20)
    assert chance(30, 7) == 95 and chance(-5, 20) == 5
    task = SimpleNamespace(code="baths", reward=40, target=20)
    assert settlement(task, 20, mods, True, 100).business == 50
    assert settlement(task, 1, mods, False, 3).business == -3
    assert settlement(task, 1, mods, False, 0).business == 0
    assert settlement(task, 2, mods, False, 20).business == 0


def test_roles_and_employee_shares():
    worker = Worker(1, 101, profession="it", started=NOW, employer=10)
    assert worker.eligible(TEMPLATES["network"])
    assert not worker.eligible(TEMPLATES["dock"])
    assert not worker.eligible(TEMPLATES["baths"])
    for reward in (8,16,24,40):
        task = SimpleNamespace(code="client", reward=reward, target=11)
        result = settlement(task, 20, {}, True, 0)
        assert result.personal == result.business == reward*5//8
        failed = settlement(task, 1, {}, False, 100)
        assert failed.personal == -(reward//8) and not failed.business


def test_team_thresholds_and_own_critical_effects():
    assert [required(4, kind) for kind in ("half","majority","all")] == [2,3,4]
    assert required(3,"half") == required(3,"majority") == 2
    task = SimpleNamespace(code="band", reward=24, target=15)
    assert settlement(task, 1, {}, True, 100).personal == 18
    assert settlement(task, 20, {}, True, 100).personal == 30
    assert settlement(task, 1, {}, False, 100).personal == -6
    assert settlement(task, 20, {}, False, 100).personal == 0


def test_eighths_and_small_critical_shares():
    assert DiceRules().rewards == (1, 2, 3, 5)
    for reward in DiceRules().rewards:
        job = SimpleNamespace(code="client", reward=reward, target=11)
        progress = (0, 0)
        paid = 0
        for _ in range(8):
            result = settlement(job, 20, {}, True, 100, progress)
            assert result.personal == result.business
            paid += result.personal
            progress = result.personal_progress, result.business_progress
        assert paid == reward*5 and progress == (0,0)
    fail = settlement(job, 1, {}, False, 0, (6,7))
    assert (fail.personal,fail.business,fail.personal_progress,fail.business_progress) == (0,0,1,7)
    with pytest.raises(ValueError):
        DiceRules(rewards=(0, 1, 2, 3))
    with pytest.raises(ValueError):
        DiceRules(drop_percent=(10, 101))


def test_group_check_odds_and_bonus():
    rules = DiceRules()
    # More than a third of experienced trios can now clear the vault.
    assert chance(2, rules.group_targets[-1]) ** 3 == 343000
    worker = Worker(1, 101, boosts=("group","group"))
    assert worker.modifiers(TEMPLATES["band"], NOW, 3, rules)["souvenir"] == 1
    assert "souvenir" not in worker.modifiers(TEMPLATES["cat"], NOW, 3, rules)
