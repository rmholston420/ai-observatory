"""Coding-agent context service (§18).

Inc 1 foundations: project profiles (declarative, never scanned), six intent
modes with per-mode evidence policies, and honest token budgeting (estimated
counts labeled, uncertainty never trimmed to fit facts).

Inc 2: the pure packet assembly core — §18.4 fact items shaped from pinned
assertions and the builder that budgets sections and degrades to
INSUFFICIENT_EVIDENCE instead of fabricating — plus the DB-backed service
(``build_context`` / ``get_packet``) that pins a snapshot, admits candidates
under the intent policy, and persists the reproducibility manifest.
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
from ai_observatory.context.export import (
    packet_fields,
    packet_to_json,
    packet_to_markdown,
)
from ai_observatory.context.feedback import (
    FEEDBACK_TYPES,
    FeedbackError,
    submit_feedback,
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
from ai_observatory.context.service import (
    ContextRequest,
    ContextRequestError,
    build_context,
    get_packet,
    parse_context_request,
)

__all__ = [
    "INTENTS",
    "FEEDBACK_TYPES",
    "INSUFFICIENT_EVIDENCE",
    "BudgetPlan",
    "ContextRequest",
    "ContextRequestError",
    "FeedbackError",
    "IntentPolicy",
    "ProfileError",
    "ProfileRevision",
    "TokenCounting",
    "accounting",
    "admits",
    "assemble_packet",
    "build_context",
    "count_text",
    "create_profile",
    "fits",
    "get_packet",
    "get_profile",
    "list_profiles",
    "make_plan",
    "parse_context_request",
    "packet_fields",
    "packet_to_json",
    "packet_to_markdown",
    "policy_for",
    "profile_content",
    "profile_revision",
    "select_facts",
    "shape_claim_fact",
    "submit_feedback",
    "update_profile",
]
