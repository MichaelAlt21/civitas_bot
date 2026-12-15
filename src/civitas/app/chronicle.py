"""Read-only reconstruction of public landmarks at presidential boundaries."""

from dataclasses import dataclass
from datetime import datetime

from civitas.app.districts import DistrictView
from civitas.domain.treasury import ContractStatus, Project


@dataclass(frozen=True, slots=True)
class Presidency:
    id: int
    president: int
    start: datetime
    end: datetime
    impeached: bool
    openings: tuple[Project, ...] = ()


@dataclass(frozen=True, slots=True)
class Capsule:
    id: int
    author: int
    sealed_at: datetime
    wait_terms: int
    elapsed: int
    opened_at: datetime | None
    body: str | None = None


@dataclass(frozen=True, slots=True)
class Milestone:
    at: datetime
    kind: str
    project: Project | None = None


@dataclass(frozen=True, slots=True)
class Panorama:
    sites: tuple[tuple[Project, ContractStatus], ...]
    districts: DistrictView


@dataclass(frozen=True, slots=True)
class Chronicle:
    term: Presidency | None
    as_of: datetime
    start: Panorama | None
    finish: Panorama
    events: tuple[Milestone, ...]


def project_history(records):
    # In a tie, finish the cancelled contract before replaying its replacement.
    events = []
    for row in records:
        for at, kind in ((row.created_at, "proposed"), (row.reserved_at, "reserved"),
                         (row.submitted_at, "submitted"), (row.closed_at, row.status.lower())):
            if at is not None:
                events.append(Milestone(at, kind, Project(row.project)))
    return sorted(events, key=lambda event: event.at)


def panorama(events, before, districts):
    sites = {}
    for event in events:
        if event.at >= before:
            break
        if event.kind == "cancelled":
            sites.pop(event.project, None)
        else:
            sites[event.project] = ContractStatus(event.kind.upper())
    return Panorama(tuple(sites.items()), districts)
