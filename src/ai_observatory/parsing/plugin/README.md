# Document-parser plugins (optional, never mandatory)

A parser plugin adds a new parser profile to the pipeline. The pipeline never
imports, requires, or gates on a plugin at startup: the plugin is loaded
lazily — at most once per process — the first time a document is parsed with
an explicitly selected, non-built-in profile name. Nothing in the default
pipeline changes when no plugin is configured (spec: no optional framework
becomes a mandatory dependency).

## How to add one

1. Write a single file exposing a `ParseProfile`-shaped object:

   - string attributes `name` and `version`,
   - a `parse(raw: bytes, *, media_type: str | None) -> ParsedDocument` method
     that returns blocks with byte-stable locators (compute byte spans on the
     exact stored bytes, as `markdown.py` / `html_profile.py` do),
   - `original_text` must be verbatim wording (light normalization only).

2. Register it, either inline in the plugin file or at startup:

   ```python
   from ai_observatory.parsing import register_profile

   register_profile(MyProfile())
   ```

   (Registration is also done for you automatically when the plugin is
   loaded via the environment variable below.)

3. Point `AIO_PARSER_PLUGINS` at it. The variable is a colon-separated list
   of `module:attr` entries (modules must be importable):

   ```
   AIO_PARSER_PLUGINS=my_pkg.pdfx:PDFXProfile
   ```

4. Select it explicitly per import:

   ```python
   import_and_parse(..., parser_profile="my-parser")
   ```

   `parser_profile` must name the profile's `name` attribute. A name still
   unknown after the plugin load raises `KeyError` — the pipeline fails
   loudly rather than silently falling back.

## Rules

- A broken entry (bad import, missing attribute, missing `parse`) raises
  `ai_observatory.parsing.plugins.PluginError` **at selection time** and
  never breaks built-in parsing: `markdown` and `html` keep resolving.
- The in-repo test-only example is
  `tests/plugins/dummy_pdf_profile.py` (`dummy-pdf`); see
  `tests/test_parsing_plugins.py` for the end-to-end selection path. It is
  not a dependency of the package.
