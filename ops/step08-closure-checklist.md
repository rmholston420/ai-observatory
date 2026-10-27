# Step 08 closure checklist (supervisor runs after increment 3 host-verify)

Spec acceptance (BUILD_SPEC §Step 08) → verification action:

1. "Every block resolves to a document version."
   → existing: test_parsing_html.py loops all blocks, raw[byte_start:byte_end]
     contains original_text. ADD to inc2/3 tests if new block paths appear.
   → live: one `import_and_parse` of an HTML file via db-marked test; assert
     every ContentBlockModel.locator slice matches the stored artifact bytes.

2. "Code is preserved."
   → unit: html `<pre class="language-x">` exact chars incl. backslashes/indent.
   → markdown profile already covers fenced blocks (Step 06 tests).

3. "Malformed documents do not crash workers."
   → unit: garbage/binary/unclosed-tag inputs → no exception.
   → inc2: oversize/undecodable/over-limit → quarantined parse run, no raise,
     result.quarantined visible.

4. "Parser upgrades create new parse runs."
   → unit (inc2): same version, two profiles → two runs, old untouched,
     re-same-profile idempotent.

Also verify at closure:
- `make check` EXIT=0 on host (never trust sandbox gate claims — AO-F15).
- `pytest -m db` green with `AIO_DATABASE_URL="$(python3 ops/db_url.py)"`.
- registry: get_profile("html") and ("markdown") resolve; unknown → KeyError.
- plugin path (inc3): default pipeline never imports plugins; bad entry →
  PluginError without breaking built-ins.
- git log: exactly one commit per increment, host-side.
