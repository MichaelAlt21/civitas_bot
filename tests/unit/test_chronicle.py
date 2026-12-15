from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from civitas.app.chronicle import panorama, project_history
from civitas.app.districts import DistrictView
from civitas.domain.treasury import ContractStatus, Project
from civitas.bot.lighting import phase_at


def test_lighting_windows_follow_city_time_including_midnight():
    midnight = datetime(2026, 12, 1, tzinfo=UTC)
    expected = ["night"]*5 + ["morning"]*4 + ["day"]*9 + ["evening"]*4 + ["night"]*2
    assert [phase_at(midnight+timedelta(hours=h), 0) for h in range(24)] == expected
    assert phase_at(midnight+timedelta(hours=2)) == "morning"
    assert phase_at(midnight, -5) == "evening"
    assert phase_at(midnight+timedelta(hours=21)) == "night"


def test_replay_spans_terms_and_drops_cancelled_site_only_at_closure():
    boundary = datetime(2026, 12, 1, tzinfo=UTC)
    day = timedelta(days=1)
    original = SimpleNamespace(project="marina", status="CANCELLED", created_at=boundary-day*3,
                               reserved_at=boundary-day*2, submitted_at=None, closed_at=boundary)
    replacement = SimpleNamespace(project="marina", status="PAID", created_at=boundary+day,
                                  reserved_at=boundary+day*2, submitted_at=boundary+day*3,
                                  closed_at=boundary+day*4)
    events = project_history([original, replacement])

    def at(delta):
        return dict(panorama(events, boundary+day*delta, DistrictView()).sites).get(Project.MARINA)

    assert at(-3) is None
    assert at(-2) == ContractStatus.PROPOSED
    assert at(0) == ContractStatus.RESERVED
    assert at(1) is None
    assert at(2) == ContractStatus.PROPOSED
    assert at(3) == ContractStatus.RESERVED
    assert at(4) == ContractStatus.SUBMITTED
    assert at(5) == ContractStatus.PAID
