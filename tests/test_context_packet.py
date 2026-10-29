"""Inc 2 — packet assembly core (§18.4/§18.6/§18.7).

Offline tests for the PURE assembly core: §18.4 fact items shaped from
pinned assertions (machine-readable provenance, provisional labeling) and
the builder that budgets sections, trims only facts in rank order, keeps
uncertainty whole, and degrades to INSUFFICIENT_EVIDENCE instead of
fabricating.
"""

from __future__ import annotations

import uuid

from ai_observatory.context import (
    INSUFFICIENT_EVIDENCE,
    assemble_packet,
    make_plan,
    shape_claim_fact,
)


def _assertion(**over) -> dict:
    base = {
        "id": str(uuid.uuid4()),
        "claim_id": str(uuid.uuid4()),
        "subject": "engine",
        "predicate": "sustained",
        "typed_object": {"value": "42 rpm"},
        "applicability": {"region": "eu"},
    }
    base.update(over)
    return base


# --- §18.4 fact items -------------------------------------------------------


def test_shape_fact_carries_provenance():
    a = _assertion()
    fact = shape_claim_fact(a, rank=0, status="SOURCE_CHECKED")
    assert fact["kind"] == "claim"
    assert fact["ref_id"] == a["id"]
    assert fact["rank"] == 0
    # statement rendered from typed parts — self-describing, not invented
    assert "engine" in fact["text"] and "sustained" in fact["text"] and "42 rpm" in fact["text"]
    prov = fact["provenance"]
    assert prov["claim_id"] == a["claim_id"]
    assert prov["status"] == "SOURCE_CHECKED"
    assert prov["subject"] == "engine"
    assert prov["predicate"] == "sustained"
    assert prov["applicability"] == {"region": "eu"}


def test_shape_fact_labels_provisional_only_when_flagged():
    fact = shape_claim_fact(_assertion(provisional=True), rank=0)
    assert fact["labels"] == ["provisional"]
    fact = shape_claim_fact(_assertion(), rank=0)
    assert fact["labels"] == []


def test_shape_fact_attaches_evidence_and_assessments():
    a = _assertion()
    ev = [{"block_id": "b1", "stance": "supports", "verification": "primary"}]
    fact = shape_claim_fact(a, rank=2, evidence=ev, latest_assessments={"directness": "primary"})
    assert fact["provenance"]["evidence"] == ev
    assert fact["provenance"]["assessments"] == {"directness": "primary"}


def test_shape_fact_no_invented_statement_when_parts_empty():
    a = _assertion(subject="", predicate="", typed_object=None)
    fact = shape_claim_fact(a, rank=0)
    assert fact["text"] == ""


# --- §18.6/§18.7 builder ----------------------------------------------------


def test_assemble_ok_keeps_facts_in_rank_order():
    plan = make_plan(4000, tokenizer=None)
    facts = [
        shape_claim_fact(_assertion(), rank=5),
        shape_claim_fact(_assertion(), rank=1),
        shape_claim_fact(_assertion(), rank=3),
    ]
    payload = assemble_packet(
        intent="EXPLORE",
        profile={"name": "p"},
        snapshot={"publication_revision": 1},
        facts=facts,
        plan=plan,
    )
    assert payload["status"] == "OK"
    assert payload["degraded"] is None
    ranks = [f["rank"] for f in payload["selected_evidence"]]
    assert ranks == sorted(ranks)
    assert len(payload["selected_evidence"]) == 3
    assert payload["token_accounting"]["facts_included"] == 3
    assert payload["token_accounting"]["facts_trimmed"] == 0
    # estimated mode never claims exact compliance
    assert payload["token_accounting"]["exact_compliance"] is False


def test_assemble_trims_only_facts_never_uncertainty():
    plan = make_plan(120, tokenizer=None)  # tiny facts capacity
    # a huge single fact that will not fit
    big = shape_claim_fact(_assertion(typed_object={"value": "x" * 4000}), rank=0)
    payload = assemble_packet(
        intent="EXPLORE",
        profile={"name": "p"},
        snapshot={"publication_revision": 1},
        facts=[big],
        contradictions=[{"claim_a": "a", "claim_b": "b", "kind": "contradiction"}],
        warnings=["w1"],
        plan=plan,
    )
    # the fact is trimmed (does not fit), but the contradiction is KEPT whole
    assert len(payload["selected_evidence"]) == 0
    assert len(payload["warnings"]) >= 1  # w1 + overflow note
    # uncertainty kept whole even over its reserve -> overflow reported
    acc = payload["token_accounting"]
    assert "budget_overflow" in acc or payload["status"] == "DEGRADED"


def test_assemble_insufficient_evidence_is_degraded_not_fabricated():
    plan = make_plan(2000, tokenizer=None)
    payload = assemble_packet(
        intent="IMPLEMENT",
        profile={"name": "p"},
        snapshot={"publication_revision": 1, "assertion_count": 0},
        facts=[],
        plan=plan,
    )
    assert payload["status"] == "DEGRADED"
    assert payload["degraded"] == INSUFFICIENT_EVIDENCE
    assert payload["selected_evidence"] == []
    joined = " ".join(payload["warnings"]).lower()
    assert "fabricat" in joined
    assert payload["token_accounting"]["facts_included"] == 0


def test_assemble_uncertainty_overflow_warns_but_keeps_whole():
    plan = make_plan(500, tokenizer=None, reserve_overrides={"warnings": 0.02})
    facts = [shape_claim_fact(_assertion(), rank=0)]
    payload = assemble_packet(
        intent="EXPLORE",
        profile={"name": "p"},
        snapshot={"publication_revision": 1},
        facts=facts,
        warnings=["a very long warning that exceeds the tiny reserve " * 5],
        plan=plan,
    )
    # facts fit, so status is OK; the warnings overflow is surfaced, not trimmed
    assert payload["status"] == "OK"
    assert len(payload["warnings"]) >= 2  # the long one + the overflow note
    acc = payload["token_accounting"]
    assert acc.get("budget_overflow", {}).get("warnings", 0) > 0
    assert acc.get("warning")


def test_assemble_exact_mode_with_tokenizer_claims_compliance():
    # deterministic tokenizer: 1 token per char
    facts = [shape_claim_fact(_assertion(), rank=0)]
    plan = make_plan(1000, tokenizer=lambda s: len(s))
    payload = assemble_packet(
        intent="EXPLORE",
        profile={"name": "p"},
        snapshot={"publication_revision": 1},
        facts=facts,
        plan=plan,
        tokenizer=lambda s: len(s),
    )
    assert payload["token_accounting"]["method"] == "exact"
    assert payload["token_accounting"]["exact_compliance"] is True


def test_assemble_request_pins_profile_and_budget():
    plan = make_plan(3000, tokenizer=None)
    payload = assemble_packet(
        intent="DEBUG",
        profile={"name": "p", "revision": "abc"},
        snapshot={"publication_revision": 7},
        facts=[shape_claim_fact(_assertion(), rank=0)],
        plan=plan,
        question="why does it stall",
    )
    req = payload["request"]
    assert req["intent"] == "DEBUG"
    assert req["question"] == "why does it stall"
    assert req["profile"]["revision"] == "abc"
    assert req["token_budget"] == 3000
    assert payload["snapshot"] == {"publication_revision": 7}
