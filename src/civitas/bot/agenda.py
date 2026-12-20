"""Private menu links to records and draft forms. No personal text or amounts in pickers."""

import discord

from civitas.app.agenda import Diagnostics, Notice

from .localization import message

PAGE_SIZE = 8
PANELS = {
    "president": ("👑", ("decree register", "court nominate", "court propose_removal", "prosecutor nominate",
                        "prosecutor propose_removal", "court case nominate_judge", "court case nominate_prosecutor",
                        "contracts create", "contracts list", "treasury budget", "treasury report",
                        "city projects", "government offices", "law list", "decree list", "court case returns", "city paper")),
    "senator": ("🏛️", ("law register", "law revision", "decree revision", "court nomination", "court removal",
                       "prosecutor motion", "court case substitute", "treasury budget", "treasury approve_budget",
                       "contracts list", "treasury report", "city projects", "government offices",
                       "law list", "decree list", "court case returns", "city paper", "city history")),
    "judge": ("⚖️", ("court case list", "court case show", "court case schedule", "court case recuse",
                     "court case decision", "law list", "decree list")),
    "prosecutor": ("📜", ("court case list", "court case charge", "court case challenge", "court case challenge_decree",
                          "court case recuse", "court appeal file", "law list", "decree list")),
    "arbiter": ("🤝", ("market order", "work mine", "work list")),
    "reviewer": ("📋", ("jobs staff review", "jobs staff publish")),
}

# A notification opens a record. Every operation still needs its normal form or confirmation.
ROUTES = {
    "appeal_vote": ("court appeal show", "case_id"),
    "replace_judge": ("court case nominate_judge", "case_id"),
    "replace_prosecutor": ("court case nominate_prosecutor", "case_id"),
    "sign_judge": ("court case substitute", "proposal_id"),
    "sign_prosecutor": ("court case substitute", "proposal_id"),
    "appeal_deadline": ("court case decision", "case_id"),
    "visit": ("assets homes", "home_id"),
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
    "cancel_vote": ("election commission inspect", "election_id"),
}


QUEUES = {
    "case": {"case", "paused", "hearing", "appeal_deadline"},
    "commission": {"election", "protocol", "appeal", "cancel_vote"},
    "president": {"replace_judge", "replace_prosecutor"},
    "senator": {"law", "decree", "nomination", "removal", "motion", "contract_check",
                "sign_judge", "sign_prosecutor", "monument_review"},
    "justice": {"appeal_vote"},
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
                appeals=str(report.appeals), cases=str(report.open_cases)),
    ]
    if report.open_cases and not report.judge_appointed:
        lines.append(message(locale, "desk.no_judge"))
    if report.commissioners < 2:
        lines.append(message(locale, "desk.shortage"))
    if report.disputes and not report.arbiters:
        lines.append(message(locale, "desk.no_arbiter"))
    return "\n\n".join(lines)
