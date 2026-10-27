# Step 05 — Safe fetch and local import

Continue from Step 04. Work ONLY on Step 05 this turn. Read first:
`AGENTS.md`, `BUILD_SPEC.md` Step 05 + §5, `implementation/STATUS.md` + `HANDOFF.md`.

## Tasks (all six)
1. **Safe-fetch policy** — an allow/deny policy governing outbound fetches.
   Default-deny for anything not explicitly allowed.
2. **Response limits** — cap response size (bytes), headers, and time. A
   response over the limit is truncated-rejected, never silently accepted.
3. **Redirect/DNS protections** — resolve the target; block private/link-local/
   loopback ranges (SSRF). Follow redirects only while every hop stays in the
   allowed public space; a redirect into private space aborts.
4. **Local import under explicit allowed roots** — import a local file ONLY if
   it is under an explicitly-configured allowed root. No `..`, no symlinks
   escaping the root, no arbitrary path.
5. **Store raw evidence** — the exact fetched/imported bytes are stored as
   immutable evidence (content-addressed, via the Step 02 artifact spine).
6. **Malicious URL tests** — a test suite of hostile URLs/targets.

## Acceptance (build tests that PROVE each)
- **Public fixture content imports** — a known-good public fixture fetches and
  stores.
- **Private-network targets are blocked** — fetching `127.0.0.1`, `169.254.x`,
  `10.x`, `172.16-31.x`, `192.168.x`, and `localhost` are all refused.
- **Path traversal and arbitrary local file reads fail** — `../etc/passwd`,
  symlink-escape, and absolute-path-outside-root are all refused.
- **Fetch failures appear in operational state** — a failed fetch is recorded,
  not swallowed.

## House rules
- **App-level critic is OFF** — never call `/v1/classify`.
- **DB:** `172.17.0.1:8402`, user `ao`, pw `ao_build_pw_2026`; throwaway db
  `ao_step05` for any DB-backed tests, dropped after.
- SSRF tests must be **offline-safe** (assert the policy refuses BEFORE any
  real network I/O where possible; use a fake resolver/transport in unit tests).
  Default `make check` stays green offline.
- **Write once, verify once**; commit per increment. Mark STATUS.md only when
  tests pass.

## Definition of done
All six tasks, all four acceptance cases proven, `make check` green offline,
STATUS/HANDOFF updated, committed. Only stop when EVERY task is done, its tests pass, and the working tree is fully committed; otherwise keep working.
