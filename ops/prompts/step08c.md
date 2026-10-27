# Step 08 — increment 3/3: optional document-parser plugin (never a mandatory dependency)

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/parsing/__init__.py — `get_profile(name, version=None)` registry
- src/ai_observatory/parsing/base.py — `ParseProfile` Protocol: `.name`, `.version`,
  `parse(raw, *, media_type) -> ParsedDocument`; `Block`, `BLOCK_KINDS`,
  `ParsedDocument` (profile_name, profile_version, config_hash)
- src/ai_observatory/parsing/markdown.py + html_profile.py — conventions to match
  (byte-stable locators computed on the exact stored bytes; original_text is
  verbatim wording, light normalization only; profile name/version strings)
- src/ai_observatory/pipeline/evidence.py — `import_and_parse`
  (`parser_profile` kwarg → `get_profile(...)`; unknown name raises KeyError)

SPEC CONSTRAINT (governing): "no optional frameworks as mandatory dependencies."
The plugin must be importable by the pipeline ONLY when the user explicitly
selects it. The default pipeline must never import, require, or even
`importlib.util.find_spec`-gate on the plugin at startup.

## Deliverables

1. **src/ai_observatory/parsing/plugin/README.md** (short): how to add an
   external parser plugin — one file exposing a `ParseProfile`-shaped object
   plus a `register(profile)` call, and selecting it via
   `import_and_parse(..., parser_profile="my-parser")`.
2. **Plugin loading** (new module `src/ai_observatory/parsing/plugins.py`):
   - `load_plugin_profiles() -> list[ParseProfile]` — scans a
     `AIO_PARSER_PLUGINS` env var (colon-separated list of `module:attr`
     entries, e.g. `my_pkg.htmlx:HTMLXProfile`). Each entry is imported lazily
     at LOAD time, not app startup; the returned objects are validated
     against the ParseProfile Protocol shape (has `.name`, `.version`,
     `.parse`) and registered into the profile registry.
   - `register_profiles(profiles) -> None` — merges into `get_profile`'s
     registry (extend the existing registry to be mutable in a clean way —
     read how it's built first; keep `get_profile(name, version)` behavior
     and its KeyError contract identical for built-in names).
   - Import errors from a bad entry: raise `PluginError` (new exception,
     defined in plugins.py) with the entry in the message — a broken plugin
     must fail loudly at selection time, never break built-in parsing.
3. **Wiring**: `import_and_parse`'s `parser_profile` path calls
   `load_plugin_profiles()` lazily on the FIRST `parser_profile` selection
   that is not a built-in name (module-level cache so the env is scanned
   once per process). Built-in names and the None path never touch plugin
   loading.
4. **A real in-repo example plugin** (test-only, NOT in dependencies):
   `tests/plugins/dummy_pdf_profile.py` — a `ParseProfile`-shaped class
   (`name="dummy-pdf"`, `version="1.0"`) that turns a trivial
   `BYPDF:<lines...>` text format into `paragraph` blocks with valid byte
   locators. This proves the plugin path end-to-end WITHOUT any new
   dependency (spec: no optional framework becomes mandatory).
5. **Tests** — tests/test_parsing_plugins.py (offline):
   - `AIO_PARSER_PLUGINS` unset → `load_plugin_profiles()` returns [] and
     built-in `get_profile` behavior is unchanged (markdown + html both
     resolve; unknown name still KeyError).
   - With `AIO_PARSER_PLUGINS=tests.plugins.dummy_pdf_profile:DUMMY_PDF`
     (set via monkeypatch, path made importable) → dummy profile selectable;
     `import_and_parse(parser_profile="dummy-pdf")` on a `BYPDF:` file →
     completed parse run with the plugin's blocks, locator integrity holds.
   - Bad entry (`does_not_exist:Nope`) → PluginError at load; built-ins
     still resolve after the failed load.
   - Protocol-shape validation: an object missing `.parse` is rejected with
     PluginError.

Gate: `make check` green before committing. One commit.
