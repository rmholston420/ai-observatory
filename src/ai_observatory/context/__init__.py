"""Coding-agent context service (§18).

Inc 1 foundations: project profiles (declarative, never scanned), six intent
modes with per-mode evidence policies, and honest token budgeting (estimated
counts labeled, uncertainty never trimmed to fit facts).
"""

from ai_observatory.context.budgeting import (
    BudgetPlan,
    TokenCounting,
    accounting,
    count_text,
    fits,
    make_plan,
    select_facts,
)
from ai_observatory.context.intents import INTENTS, IntentPolicy, admits, policy_for
from ai_observatory.context.profiles import (
    ProfileError,
    ProfileRevision,
    create_profile,
    get_profile,
    list_profiles,
    profile_content,
    profile_revision,
    update_profile,
)

__all__ = [
    "INTENTS",
    "BudgetPlan",
    "IntentPolicy",
    "ProfileError",
    "ProfileRevision",
    "TokenCounting",
    "accounting",
    "admits",
    "count_text",
    "create_profile",
    "fits",
    "get_profile",
    "list_profiles",
    "make_plan",
    "policy_for",
    "profile_content",
    "profile_revision",
    "select_facts",
    "update_profile",
]
