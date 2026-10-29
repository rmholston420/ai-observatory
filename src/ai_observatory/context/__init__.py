"""Coding-agent context service (§18).

Inc 1 foundations: project profiles (declarative, never scanned), six intent
modes with per-mode evidence policies, and honest token budgeting (estimated
counts labeled, uncertainty never trimmed to fit facts).

Inc 2: the pure packet assembly core — §18.4 fact items shaped from pinned
assertions and the builder that budgets sections and degrades to
INSUFFICIENT_EVIDENCE instead of fabricating.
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
from ai_observatory.context.packet import (
    INSUFFICIENT_EVIDENCE,
    assemble_packet,
    shape_claim_fact,
)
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
    "INSUFFICIENT_EVIDENCE",
    "BudgetPlan",
    "IntentPolicy",
    "ProfileError",
    "ProfileRevision",
    "TokenCounting",
    "accounting",
    "admits",
    "assemble_packet",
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
    "shape_claim_fact",
    "update_profile",
]
