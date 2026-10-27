# Step 08 — increment 1/2: HTML main-text profile (byte-locator blocks, tables + code preserved)

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/parsing/base.py — `Block` (frozen dataclass: ordinal,
  block_kind, original_text, locator dict, language; `validate()` enforces
  BLOCK_KINDS + non-empty text + byte span keys with byte_end > byte_start),
  `ParsedDocument` (blocks, profile_name, profile_version, `config_hash`
  property), `ParseProfile` Protocol (`.name`, `.version`,
  `parse(raw, *, media_type) -> ParsedDocument`; raises ValueError on
  undecodable input), `BLOCK_KINDS` frozenset
- src/ai_observatory/parsing/markdown.py — `MarkdownProfile`: copy its
  structure and conventions (locator shape: line_start/line_end 1-based
  inclusive, byte_start 0-based inclusive, byte_end 0-based exclusive,
  heading_path; profile_name/profile_version naming)
- src/ai_observatory/parsing/__init__.py — registry: `get_profile(name)`
  + `MARKDOWN_PROFILE_NAME` (add the new name the same way)
- tests/test_evidence_pipeline.py (or similar — find the Step 06 parsing
  tests) — test patterns to copy

CONSTRAINT: no new dependencies. `trafilatura==2.3.1` is already installed
but returns plain text WITHOUT byte offsets — it is USELESS for locators.
Build the HTML profile with the **stdlib `html.parser.HTMLParser`**, which
tracks character positions. Do the same approach MarkdownProfile does:
parse on the exact stored bytes, compute byte spans on those exact bytes.

## Deliverables

1. **src/ai_observatory/parsing/html_profile.py**
   - `HtmlProfile` implementing ParseProfile (name `html`, version `1.0`).
   - Decode raw bytes (utf-8, fallback latin-1 on error — if undecodable at
     all, raise ValueError like MarkdownProfile does).
   - Walk the document with a subclass of `html.parser.HTMLParser` that
     records `self.getpos()` / raw offsets. Use `convert_charrefs=False` so
     charref/entity spans map to real bytes. Produce blocks for the
     main content of the page:
     - `<h1>`–`<h6>` → `heading` (heading_path = the h1..h6 chain, same
       convention as the Markdown profile)
     - `<p>`, `<li>` → `paragraph` / `list_item` (intra-block line breaks
       joined with a single space, exact wording otherwise — same light
       normalization as MarkdownProfile)
     - `<pre>`, `<code>` → `code` with `language` from class `language-*`
       (exact characters, no joining)
     - `<table>` → `table` (render as pipe table: header row from `<th>`,
       cells joined; exact cell text) + one `caption` block for `<caption>`
     - Skip: `<script>`, `<style>`, `<noscript>`, `<template>`, `<head>`,
       nav/footer/header chrome when present (use `<main>` or `<article>`
       if present as the content root; otherwise `<body>`).
   - Every block's locator must satisfy: `raw[byte_start:byte_end]` contains
     the block's text (entities decoded in text; spans cover the SOURCE
     markup region). `Block.validate()` must pass for every block.
   - `parse()` must NEVER crash on malformed HTML (HTMLParser is lenient by
     design; also wrap in try/except and degrade to a single whole-page
     `paragraph` block on any internal error — spec: malformed documents do
     not crash workers).
2. **Registry**: export `HTML_PROFILE_NAME = "html"` + register in
   `get_profile` (parsing/__init__.py), following the existing pattern.
3. **Tests** — tests/test_parsing_html.py (offline, stdlib only):
   - known-answer: a realistic HTML page (title, h1/h2/h3, paragraphs,
     ordered + unordered lists, a `<pre>` code block with language class,
     a table with `<th>` header + `<caption>`, `<script>`/`<style>` junk,
     entities like `&amp;` and `&#169;`, malformed unclosed tags) — assert
     exact block kinds/order/text for a curated subset (don't assert the
     entire document; assert the interesting blocks).
   - locator integrity for EVERY block: `raw[byte_start:byte_end]`
     decode-contains the original_text (write one test that loops all
     blocks — this is the spec acceptance "every block resolves to the
     document version").
   - code preserved exactly (backslashes, indentation intact).
   - table cells exact.
   - malformed HTML (garbage, `<<<`, random binary as text) → no exception,
     ≥1 valid block or empty blocks, never a crash.
   - heading_path nesting correct for h1 > h2 > h3.
   - registry: `get_profile("html")` returns HtmlProfile; config_hash stable.

Gate: `make check` green before committing. One commit.
