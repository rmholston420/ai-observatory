"""Offline tests for the HTML parser profile (Step 08 increment 1).

Covers: known-answer blocks on a realistic page (headings, paragraphs,
ordered/unordered lists, a language-tagged ``<pre>``, a ``<table>`` with
``<th>`` header and ``<caption>``, script/style junk, ``&amp;``/``&#169;``
entities, malformed unclosed tags), locator integrity for EVERY block
(``raw[byte_start:byte_end]`` covers the source markup region and its
text contains the block's decoded text), exact code preservation, exact
table cells, malformed-input robustness (never crashes), heading_path
nesting, and registry wiring (name resolution + stable config hash).
"""

from __future__ import annotations

import html
import re

import pytest

from ai_observatory.parsing import HTML_PROFILE_NAME, HtmlProfile, get_profile
from ai_observatory.parsing.base import Block

_TAG_RE = re.compile(r"<[^>]*>")
_WS_RE = re.compile(r"\s+")

# A realistic page: chrome to skip, h1/h2/h3, paragraphs, ol + ul, a
# language-tagged <pre>, a table with th header + caption, script/style
# junk, entities, and a malformed unclosed <b> at the end.
PAGE = """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>Deep Dive Guide</title>
  <style>body { font-family: sans-serif; }</style>
</head>
<body>
  <nav><a href="/">home</a> | <a href="/about">about</a></nav>
  <main>
    <h1>Deep Dive Guide &amp; Rules</h1>
    <p>
      This is the first paragraph. It spans two source lines
      and contains the entities &amp; and &#169; 2026 inline.
    </p>
    <h2>API</h2>
    <h3>Endpoints</h3>
    <p>
      Use the <code>/v1</code> endpoints for everything.
      <b>Malformed tail
    </p>
    <ol>
      <li>First ordered</li>
      <li>Second ordered</li>
    </ol>
    <ul>
      <li>alpha &amp; beta</li>
      <li>gamma</li>
    </ul>
    <pre class="language-python">def f(x):
    return x\\y
if x &lt; 0:
        x = -x
</pre>
    <table>
      <caption>Sales figures</caption>
      <tr><th>Q1</th><th>Q2</th></tr>
      <tr><td>10</td><td>20</td></tr>
      <tr><td>30</td><td>40</td></tr>
    </table>
    <script>alert("nope")</script>
  </main>
  <footer>&copy; footer junk</footer>
</body>
</html>
"""

RAW = PAGE.encode("utf-8")
CODE_TEXT = "def f(x):\n    return x\\y\nif x < 0:\n        x = -x\n"


def _region_text(region: str) -> str:
    """Region content as plain text: tags removed, entities decoded."""
    return html.unescape(_TAG_RE.sub(" ", region))


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _blocks():
    parsed = get_profile(HTML_PROFILE_NAME).parse(RAW)
    return parsed, parsed.blocks


@pytest.fixture(scope="module")
def parsed():
    return get_profile(HTML_PROFILE_NAME).parse(RAW)


def test_registry_returns_html_profile():
    profile = get_profile("html")
    assert isinstance(profile, HtmlProfile)
    assert profile.name == "html"
    assert profile.version == "1.0"
    # version-qualified resolution works too; unknown names fail loudly
    assert isinstance(get_profile("html", "1.0"), HtmlProfile)
    with pytest.raises(KeyError):
        get_profile("html", "9.9")
    with pytest.raises(KeyError):
        get_profile("nope")


def test_config_hash_stable_and_distinct():
    h1 = get_profile("html").parse(RAW).config_hash
    h2 = get_profile("html").parse(RAW).config_hash
    assert h1 == h2
    assert h1 != get_profile("markdown").parse(b"# x\n").config_hash


def test_kinds_and_order(parsed):
    kinds = [b.block_kind for b in parsed.blocks]
    assert kinds == [
        "heading",
        "paragraph",
        "heading",
        "heading",
        "paragraph",
        "list_item",
        "list_item",
        "list_item",
        "list_item",
        "code",
        "caption",
        "table",
    ]


def test_chrome_is_skipped(parsed):
    all_text = " ".join(b.original_text for b in parsed.blocks)
    assert "home | about" not in all_text  # nav
    assert "footer junk" not in all_text  # footer
    assert "alert(" not in all_text  # script
    assert "font-family" not in all_text  # style
    assert "Deep Dive Guide</title>" not in all_text


def test_entities_decoded_in_text(parsed):
    h1 = parsed.blocks[0]
    assert h1.original_text == "Deep Dive Guide & Rules"
    first_para = parsed.blocks[1]
    assert first_para.original_text == (
        "This is the first paragraph. It spans two source lines "
        "and contains the entities & and \u00a9 2026 inline."
    )


def test_malformed_tail_becomes_paragraph(parsed):
    p4 = parsed.blocks[4]
    assert p4.block_kind == "paragraph"
    assert p4.original_text == "Use the /v1 endpoints for everything. Malformed tail"


def test_lists_exact(parsed):
    assert parsed.blocks[5].original_text == "First ordered"
    assert parsed.blocks[6].original_text == "Second ordered"
    assert parsed.blocks[7].original_text == "alpha & beta"
    assert parsed.blocks[8].original_text == "gamma"


def test_code_preserved_exactly(parsed):
    code = parsed.blocks[9]
    assert code.block_kind == "code"
    assert code.language == "python"
    assert code.original_text == CODE_TEXT


def test_caption_and_table_cells_exact(parsed):
    caption = parsed.blocks[10]
    table = parsed.blocks[11]
    assert caption.block_kind == "caption"
    assert caption.original_text == "Sales figures"
    assert table.block_kind == "table"
    assert table.original_text == "Q1 | Q2\n10 | 20\n30 | 40"


def test_heading_path_nesting(parsed):
    # Same convention as the Markdown profile: a heading's own path includes
    # its text; content blocks carry the enclosing chain.
    paths = [b.locator["heading_path"] for b in parsed.blocks]
    assert paths[0] == ["Deep Dive Guide & Rules"]
    assert paths[1] == ["Deep Dive Guide & Rules"]
    assert paths[2] == ["Deep Dive Guide & Rules", "API"]
    assert paths[3] == ["Deep Dive Guide & Rules", "API", "Endpoints"]
    assert paths[11] == ["Deep Dive Guide & Rules", "API", "Endpoints"]
    # h2 path does not repeat the h1 text
    assert "Deep Dive Guide & Rules" not in paths[2][1:]


def test_locator_integrity_every_block(parsed):
    """Every block resolves to the document version: the byte span covers
    the source markup region, whose (tag-stripped, entity-decoded) text
    contains the block's original_text."""
    assert parsed.blocks, "expected at least one block"
    for b in parsed.blocks:
        b.validate()
        loc = b.locator
        assert loc["line_start"] >= 1
        assert loc["line_end"] >= loc["line_start"]
        assert loc["byte_end"] > loc["byte_start"]
        assert 0 <= loc["byte_start"] < loc["byte_end"] <= len(RAW)
        region = RAW[loc["byte_start"] : loc["byte_end"]].decode("utf-8")
        region_text = _norm(_region_text(region))
        assert region_text, f"block {b.ordinal}: empty region"
        if b.block_kind == "code":
            # code spans must contain the exact characters (entities decoded)
            inner = html.unescape(region[region.index(">") + 1 : region.rindex("</pre>")])
            assert CODE_TEXT in inner
            continue
        if b.block_kind == "table":
            # pipe-rendered: every cell must appear in the region's cell sequence
            cells = region_text.split(" ")
            for row in b.original_text.split("\n"):
                for cell in row.split(" | "):
                    assert cell in cells, f"block {b.ordinal}: cell {cell!r} not in {region!r}"
            continue
        assert _norm(b.original_text) in region_text, (
            f"block {b.ordinal} ({b.block_kind}): {b.original_text!r} not in region {region!r}"
        )


def test_locator_lines_match_bytes():
    lines = RAW.decode("utf-8").split("\n")
    base: list[int] = []
    off = 0
    for ln in lines:
        base.append(off)
        off += len(ln) + 1
    for b in get_profile("html").parse(RAW).blocks:
        loc = b.locator
        assert 1 <= loc["line_start"] <= loc["line_end"] <= len(lines)
        # the span starts on line_start and ends within line_end
        assert base[loc["line_start"] - 1] <= loc["byte_start"] < base[loc["line_start"]]
        assert base[loc["line_end"] - 1] <= loc["byte_end"] - 1 < base[loc["line_end"]]


def test_malformed_input_never_crashes():
    profile = get_profile("html")
    cases = [
        b"<<<garbage>>>",
        bytes(range(256)),  # random binary as text
        b"\x00\x01\x02",
        b"<div><p>unclosed",
        b"<p></div></span>text</p>",
        b"no tags at all, just words",
        b"",
        b"&amp;&unknown;&#xZZ;",
    ]
    for raw in cases:
        parsed = profile.parse(raw)  # must not raise
        for b in parsed.blocks:
            b.validate()
        # every returned block still resolves into the artifact
        for b in parsed.blocks:
            loc = b.locator
            region = raw[loc["byte_start"] : loc["byte_end"]].decode("utf-8", "replace")
            assert len(region) > 0
    # plain text degrades to a whole-page paragraph block
    assert profile.parse(b"no tags at all").blocks[0].original_text == "no tags at all"
    # empty input is fine: zero blocks
    assert profile.parse(b"").blocks == []


def test_latin1_fallback_for_non_utf8():
    raw = "<p>caf\u00e9 &amp; x</p>".encode("latin-1")  # 0xE9 -> invalid utf-8
    parsed = get_profile("html").parse(raw)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].original_text == "caf\u00e9 & x"
    region = raw[parsed.blocks[0].locator["byte_start"] : parsed.blocks[0].locator["byte_end"]]
    assert b"caf" in region


def test_article_root_and_media_type_kw():
    page = (
        b"<html><body>"
        b"<header>chrome</header>"
        b"<article><h1>Rooted</h1><p>Inside the article.</p></article>"
        b"</body></html>"
    )
    parsed = get_profile("html").parse(page, media_type="text/html")
    texts = [b.original_text for b in parsed.blocks]
    assert texts == ["Rooted", "Inside the article."]
    assert all(b.validate() is None for b in parsed.blocks)
    assert all(isinstance(b, Block) for b in parsed.blocks)
