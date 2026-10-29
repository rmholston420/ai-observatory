"""Recurring intelligence products (spec §21, step 18).

Daily ACT/TEST/WATCH/CORRECT briefs (inc 1), weekly syntheses (inc 2),
and notification adapters with operator approval (inc 3).
"""

from __future__ import annotations

from ai_observatory.briefs.daily import DAILY_CATEGORIES, build_daily_brief
from ai_observatory.briefs.notify import (
    BriefError,
    FileSink,
    NotificationSink,
    approve_brief,
    dispatch_approved_briefs,
    reject_brief,
)
from ai_observatory.briefs.weekly import WEEKLY_SECTIONS, build_weekly_report

__all__ = [
    "DAILY_CATEGORIES",
    "WEEKLY_SECTIONS",
    "BriefError",
    "FileSink",
    "NotificationSink",
    "approve_brief",
    "build_daily_brief",
    "build_weekly_report",
    "dispatch_approved_briefs",
    "reject_brief",
]
