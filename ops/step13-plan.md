# Step 13 plan — Entities and taxonomy (spec §7.4, §14.2)

Service layer over the existing §7.4 tables (all present since the Step 02
spine — no new migrations). Follows the claims/ package conventions from
Steps 11–12: a thin domain package, deterministic core (no LLM on the hot
path), real Postgres live tests, host-verified `make check` gate.

Hard rules (spec §7.4 + §14.2):
- Never use display names as primary identity keys. Entities have a stable
  UUID identity; names are observations (preferred + aliases, each with
  language/script/observed source).
- Never make destructive semantic merges automatically. A merge is a
  proposal (candidate ids + evidence), a decision, and a REVERSIBLE
  apply (never delete the losing identity; record the mapping so it can
  be undone).
- Taxonomy changes (split/merge/rename/reparent) are proposals with an
  impact analysis; only approved ones apply.

## Increments

### Inc 1 — entities.py (stable identity + names/aliases)
- `create_entity(session, workspace, entity_type, *, created_by)`.
- `add_name(session, workspace, entity, name, *, preferred, language, script, observed_source)`:
  idempotent on exact (entity, name); `preferred=True` demotes the prior
  preferred for that entity (exactly one preferred, or zero if none).
- `find_by_name(session, workspace, name)`: match on any alias (casefold),
  return entities — names are a lookup, never the identity.
- `match_external_identities(session, workspace, entity, external_ids)`:
  link an entity to pre-existing `external_identities` rows (from Step 10)
  that refer to the same underlying thing.
- Tests: identity stability (two names → one entity), preferred-demote,
  find_by_name casefold, alias never equals entity id, idempotent add_name.

### Inc 2 — relationships.py (typed edges) + resolution proposals
- `add_relationship(session, workspace, source, target, edge_type, *,
  source_support, applicability, valid_from, valid_to)`: idempotent on
  (source, target, edge_type) with overlapping interval → returns existing.
- `relationships_of(session, workspace, entity)`: outgoing + incoming.
- `propose_merge(session, workspace, candidate_ids, *, evidence, created_by)`:
  ≥2 distinct candidates, idempotent per unordered candidate set.
- Tests: idempotency, temporal fields round-trip, proposal requires ≥2.

### Inc 3 — merge (reversible) + taxonomy
- `decide_merge(session, workspace, proposal, decision, *, rationale)`:
  `approved` → apply a REVERSIBLE merge (pick a survivor, map every
  non-survivor's names/relationships to the survivor, write the mapping in
  the proposal's `evidence`, never delete rows); `rejected` → no-op.
  Re-running an approved merge is a no-op (idempotent); `revert` restores.
- `taxonomy.py`:
  - `create_concept(session, workspace, label, *, parent_id)`.
  - `assign(session, workspace, concept, target_kind, target_id, *, version, provenance)`:
    idempotent on (concept, target_kind, target_id).
  - `propose_change(session, workspace, change_kind, *, payload, created_by)`:
    impact analysis = count of existing assignments affected.
  - `apply_change(session, workspace, proposal)`: only when decided approved;
    rename/reparent apply to the concept row; split/merge create concepts +
    re-point assignments.
- Tests: reversible merge (revert restores), idempotent apply, rename,
  reparent, impact analysis counts, reject → no-op.

Live: one Postgres test per increment proving cross-session durability.
