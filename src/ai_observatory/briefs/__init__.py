"""Recurring intelligence products (spec §21, step 18).

Daily ACT/TEST/WATCH/CORRECT briefs (inc 1), weekly syntheses (inc 2),
and notification adapters with operator approval (inc 3).
"""

from __future__ import annotations

from ai_observatory.briefs.daily import DAILY_CATEGORIES, build_daily_brief

__all__ = [
    "DAILY_CATEGORIES",
    "build_daily_brief",
]
