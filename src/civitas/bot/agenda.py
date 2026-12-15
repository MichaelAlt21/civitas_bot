"""Menu links to existing read-only commands. No personal text or amounts in pickers."""

import discord

from civitas.app.agenda import Diagnostics, Notice

from .localization import message

PAGE_SIZE = 8
PANELS = {
    "president": ("👑", ("decree register", "court nominate", "court propose_removal", "prosecutor nominate",
                        "prosecutor propose_removal", "court case nominate_judge", "court case nominate_prosecutor",
                        "contracts create", "contracts list", "treasury budget")),
    "senator": ("🏛️", ("law register", "law revision", "decree revision", "court nomination", "court removal",
                       "prosecutor motion", "court case substitute", "treasury budget", "treasury approve_budget",
                       "contracts list")),
    "judge": ("⚖️", ("court case list", "court case show", "court case schedule", "court case recuse",
                     "court case decision", "law list", "decree list")),
    "prosecutor": ("📜", ("court case list", "court case charge", "court case challenge", "court case challenge_decree",
                          "court case recuse", "court appeal file", "law list", "decree list")),
    "arbiter": ("🤝", ("market order", "work mine", "work list")),
    "reviewer": ("📋", ("jobs staff review", "jobs staff publish")),
}

# A notification opens a record. Every operation still needs its normal form or confirmation.
ROUTES = {
    "monument_consent": ("city history", "monument_id"),
    "monument_review": ("city history", "monument_id"),
    **{key: ("market order", "order_id") for key in ("deliver", "accept", "order_dispute")},
    **{key: ("work list", "job_id") for key in ("job_dispute", "job_submit", "job_late", "job_accept")},
    "npc_submit": ("jobs list", "task_id"),
    "npc_review": ("jobs staff review", "task_id"),
    "contract_submit": ("contracts list", "contract_id"),
    "contract_check": ("contracts list", "contract_id"),
    "law": ("law revision", "revision_id"),
    "decree": ("decree revision", "revision_id"),
    "nomination": ("court nomination", "nomination_id"),
    "removal": ("court removal", "proposal_id"),
    "motion": ("prosecutor motion", "motion_id"),
    **{key: ("court case show", "case_id") for key in ("case", "hearing", "paused")},
    "appeal": ("court appeal show", "case_id"),
    "election": ("election commission inspect", "election_id"),
    "protocol": ("election commission inspect", "election_id"),
}


def label(locale, notice: Notice) -> str:
    return f"{message(locale, 'notice.' + notice.kind)}  ·  #{notice.reference}"


def describe(locale, notices: tuple[Notice, ...]) -> str:
    lines = []
    for item in notices:
        date = f"  ·  {discord.utils.format_dt(item.at, 'f')}" if item.at else ""
        lines.append(f"• {label(locale, item)}{date}")
    return "\n".join(lines) or message(locale, "desk.empty")


def diagnostics(locale, report: Diagnostics) -> str:
    lines = [
        message(locale, "desk.paused" if report.read_only else "desk.running"),
        message(locale, "desk.people", commission=str(report.commissioners), reviewers=str(report.reviewers),
                arbiters=str(report.arbiters)),
        message(locale, "desk.pending", disputes=str(report.disputes), late=str(report.overdue_jobs),
                appeals=str(report.appeals)),
    ]
    if report.commissioners < 2:
        lines.append(message(locale, "desk.shortage"))
    if report.disputes and not report.arbiters:
        lines.append(message(locale, "desk.no_arbiter"))
    return "\n\n".join(lines)
