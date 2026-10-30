# Upstream bug report drafts — OpenHands app-server (collosus:1.36.0)

**STATUS: DRAFTS ONLY — do not post without explicit user approval.**

Observed live against `openhands-agent-server-collosus:1.36.0` (SDK 1.36.0,
app API `1.11.0`, OpenHands upstream v1.x) during the AI-Observatory build,
2026-10-26 → 2026-10-30. Each entry is self-contained: repro steps, actual
vs expected, and severity. Targets: `OpenHands/OpenHands` issues (agent-sdk
/ app-server API area) — verify current upstream labels before posting.

Verified evidence on this host (2026-10-30):

```
GET /api/v1/app-conversations?ids=<real>  -> 200, bare JSON list
  real[0].execution_status = None
  real[0].sandbox_status   = "MISSING"   (literal string, not an enum)
  real[0] has NO "status" key
GET /api/v1/app-conversations?ids=<unknown 32-hex> -> 200, [null]
GET /api/v1/app-conversations/<bad uuid>           -> 200 (not 404)
```

---

## Bug 1 — `execution_status` is always `null` in app-conversation payloads

**Severity:** High (observability). **Area:** app-server API / agent-server
status propagation.

**Actual:** For every conversation in a long-lived deployment (59
conversations, incl. a 3-day build), `GET /api/v1/app-conversations?ids=...`
returns `execution_status: null` on every item — regardless of real agent
state (working, finished, error). There is no other lifecycle field in the
item: no `status`, no `state`.

**Expected:** `execution_status` reflects the agent lifecycle
(`running` / `finished` / `error` / ...) as documented; at minimum a
non-null value while the conversation exists.

**Impact:** External automation cannot detect completion or failure from the
API. We had to infer liveness from `docker ps` state of the per-conversation
agent-server container plus event-log mtime — brittle and undocumented.
A poller built on the documented field silently never fires (12h
unmonitored in our case).

**Repro:** create ≥1 app conversation via the app API; let it finish;
`GET /api/v1/app-conversations?ids=<id>` → `execution_status` is `null`.

**Questions for maintainers:** is `execution_status` populated only while
the app-server holds a live session handle? Should the value be persisted /
derivable from the agent-server?

---

## Bug 2 — Unknown ids return 200 with `[null]` instead of 404

**Severity:** Medium (API contract). **Area:** app-server `app-conversations`
endpoints.

**Actual:**
- `GET /api/v1/app-conversations?ids=<unknown-32-hex>` → `200`, body `[null]`
  (a list whose single element is null) instead of `404` (or omission).
- `GET /api/v1/app-conversations/<invalid-uuid>` → `200` (not 422/404).
- `GET /api/v1/app-conversations/<bad-uuid>/events/count` → `200`.

**Expected:** unknown id → 404 (REST convention); malformed uuid → 422.
A `[null]` in a 200 forces every client to null-guard list elements AND is
indistinguishable from "id exists but payload failed" — both cases collapse
to the same wire format.

**Impact:** Every polling client must special-case `[null]`; silent
misreads are likely (a `items[0]` deref works, then crashes on `.id`).

---

## Bug 3 — `sandbox_status` is the literal string `"MISSING"`

**Severity:** Low/Medium (API hygiene). **Area:** app-server conversation
item serialization.

**Actual:** `sandbox_status` on conversation items is the literal string
`"MISSING"` (for conversations whose sandboxes are paused/stopped — the
normal idle state). The sandbox state is NOT the docker state
(`RUNNING`/`PAUSED`/`EXITED`); it appears to be a sentinel emitted when the
app-server has no live sandbox handle, with no way to distinguish "never
started" from "stopped by reaper" from "paused".

**Expected:** a real enum (or `null`), never a human-readable sentinel; the
actual docker state of the per-conversation agent-server container.

**Impact:** clients cannot determine sandbox liveness from the API (same
workaround as Bug 1: `docker ps` + event-log mtime).

---

## Bug 4 — `title` ignored at creation; POST response id is not the conversation id

**Severity:** Medium (automation ergonomics). **Area:** app-server
conversation creation.

**Actual:**
- The `title` supplied at conversation creation is ignored; list/search show
  auto-generated `Conversation <id8>`.
- The POST creation response contains a **start-task** id, not the
  conversation id — so the caller cannot directly poll the conversation it
  just created.

**Expected:** `title` honored (or a documented rename endpoint), and the
create response returns the conversation id (or its `conversation_url` —
which IS present and usable on list items).

**Impact:** drivers must diff the id-set before/after POST to learn the new
conversation id, and cannot search by title — an "API that fights
automation" (AO-F3).

---

## Bug 5 — agent-init crashes on non-writable `~/.config` (tool preload swallows, init fatals)

**Severity:** High (consistency). **Area:** agent-server tool
initialization / `browser_use` config dir.

**Actual:** When `/home/openhands/.config` is not writable by the agent uid
(10001 — e.g. a `COPY ... .config/...` in a custom image leaves the parent
dir root-owned), agent tool preload logs a warning and skips the browser
tool, but the **agent-init path** (`send_message → _ensure_agent_ready →
agent._initialize → resolve_tool`) does `mkdir ~/.config/browseruse` and
fatals with `PermissionError`, surfacing as `502 "Agent server error: 500"`.
Same condition, two different severities depending on code path.

**Expected:** consistent handling — either both paths degrade (tool
disabled + warning) or the config dir is created/ensured on server start
with correct ownership.

**Impact:** 100% of app-driven conversations failed until the image was
rebuilt with `chown -R 10001:10001 /home/openhands/.config` and a
per-sandbox live workaround was added to our launch driver.

**Related question:** should the browser tool be loadable at all in a
headless, no-display sandbox? (We run `disable_vision=true`; the browser
tool chain is pure overhead there.)

---

## Posting checklist (before any of the above go out)

- [ ] Confirm user approval to post.
- [ ] Check upstream issue tracker for duplicates (esp. `execution_status`).
- [ ] Pin exact versions in each report (app-server 1.36.0 / SDK 1.36.0 /
      OpenHands upstream tag) — already captured above.
- [ ] Redact: none of these payloads contain user data; conversation UUIDs
      are fine, but strip the session_api_key (present in item fields) if
      copying raw JSON.
- [ ] One issue per bug; Bug 1 + Bug 3 can be merged into a single
      "conversation status fields are not reliable" issue if preferred.
