"""Offline tests for Step 08 (increment 2) import_and_parse behaviors.

Run fully offline (no network, no real DB): the evidence pipeline is exercised
against the SQLite engine from ``tests/db_helpers`` (the same pattern the Step
05 store tests use), so every claim here is checked against real rows.

Covered (spec Step 08, increment 2):

- ``select_profile`` is pure and deterministic (HTML media types -> HtmlProfile,
  everything else / None -> MarkdownProfile).
- ``parser_profile`` kwarg overrides media-type selection; an unknown name
  propagates ``KeyError`` (fail loudly, registry contract).
- Parser upgrades create NEW parse runs: same version can carry multiple
  completed runs (one per profile); a matching completed run is idempotent;
  old runs are never deleted or mutated.
- Quarantine bounds the parse surface (size / undecodable / block-limit): the
  parse run is recorded ``status="quarantined"`` with no blocks, the result
  carries ``quarantined=True`` + a reason, the function does NOT raise, and the
  artifact's byte integrity is left alone (the parse-run row is the record).
- The normal happy path still records one completed run + its blocks.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import ArtifactModel, ContentBlockModel, ParseRunModel
from ai_observatory.db.records import Records
from ai_observatory.parsing import HtmlProfile, MarkdownProfile, get_profile, select_profile
from ai_observatory.pipeline import import_and_parse
from ai_observatory.pipeline.evidence import MAX_BLOCKS, MAX_PARSE_BYTES

# --- fixtures ----------------------------------------------------------------


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("evidence-import-parse-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source, tmp_path
    session.close()
    engine.dispose()


def _write(tmp_path: Path, name: str, payload: bytes) -> Path:
    path = tmp_path / "imports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _runs_for_version(session, version_id):
    return list(
        session.scalars(
            select(ParseRunModel)
            .where(ParseRunModel.input_version_id == version_id)
            .order_by(ParseRunModel.created_at)
        )
    )


def _block_count(session, parse_run_id) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(ContentBlockModel)
            .where(ContentBlockModel.parse_run_id == parse_run_id)
        )
        or 0
    )


# A markdown-ish body both profiles can turn into blocks (md -> many, html -> 1).
MD_BODY = b"# Title\n\nSome paragraph text here.\n\n- item one\n- item two\n"
# An HTML body both profiles can turn into blocks (html -> many, md -> 1).
HTML_BODY = (
    b"<html><head><title>T</title></head><body>"
    b"<p>First paragraph of the page.</p>"
    b"<ul><li>a</li><li>b</li><li>c</li></ul>"
    b"</body></html>"
)


# --- select_profile (pure, deterministic) -------------------------------------


class TestSelectProfile:
    def test_html_media_type_selects_html_profile(self) -> None:
        assert isinstance(select_profile("text/html"), HtmlProfile)

    def test_xhtml_media_type_selects_html_profile(self) -> None:
        assert isinstance(select_profile("application/xhtml+xml"), HtmlProfile)

    def test_html_media_type_is_case_and_param_insensitive(self) -> None:
        # "text/html; charset=utf-8" still starts with text/html.
        assert isinstance(select_profile("Text/HTML; charset=utf-8"), HtmlProfile)

    def test_markdown_media_type_selects_markdown_profile(self) -> None:
        assert isinstance(select_profile("text/markdown"), MarkdownProfile)

    def test_plain_text_media_type_selects_markdown_profile(self) -> None:
        assert isinstance(select_profile("text/plain"), MarkdownProfile)

    def test_unknown_media_type_selects_markdown_profile(self) -> None:
        assert isinstance(select_profile("application/pdf"), MarkdownProfile)

    def test_none_media_type_selects_markdown_profile(self) -> None:
        assert isinstance(select_profile(None), MarkdownProfile)

    def test_selection_is_deterministic(self) -> None:
        # Same input -> same profile class on every call (no global mutation).
        assert type(select_profile("text/html")) is type(select_profile("text/html"))
        assert type(select_profile(None)) is type(select_profile("nope/unknown"))


# --- profile selection through import_and_parse -------------------------------


class TestProfileSelection:
    def test_parser_profile_kwarg_overrides_media_type(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "page.html", HTML_BODY)

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=[tmp_path / "imports"],
            # media type says markdown (-> markdown profile by default)...
            media_type="text/markdown",
            # ...but the explicit registry name wins.
            parser_profile="html",
        )
        session.commit()

        assert result.block_count > 0
        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].parser_name == "html"
        assert runs[0].status == "completed"

    def test_media_type_drives_selection_when_no_kwarg(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "page.html", HTML_BODY)

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/html",
        )
        session.commit()

        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].parser_name == "html"

    def test_unknown_parser_profile_raises_keyerror(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "page.md", MD_BODY)

        with pytest.raises(KeyError):
            import_and_parse(
                session,
                records,
                workspace=workspace,
                source=source,
                target=doc,
                allowed_roots=[tmp_path / "imports"],
                media_type="text/markdown",
                parser_profile="does-not-exist",
            )


# --- parser upgrades create NEW parse runs ------------------------------------


class TestParserUpgradeRule:
    def test_upgrade_creates_second_run_on_same_version(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "doc.md", MD_BODY)
        roots = [tmp_path / "imports"]

        # Two imports with the default (markdown) profile -> one parse run.
        first = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=roots,
            media_type="text/markdown",
        )
        session.commit()
        second = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=roots,
            media_type="text/markdown",
        )
        session.commit()
        assert first.reused_version is False
        assert second.reused_version is True
        assert len(_runs_for_version(session, first.version_id)) == 1

        # Upgrade to the HTML profile -> a NEW run on the SAME version.
        upgraded = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=roots,
            media_type="text/markdown",
            parser_profile="html",
        )
        session.commit()
        assert upgraded.version_id == first.version_id, "same content -> same version"

        runs = _runs_for_version(session, first.version_id)
        assert len(runs) == 2, "upgrade adds a second run on the same version"
        by_name = {r.parser_name: r for r in runs}
        assert set(by_name) == {"markdown", "html"}
        # Both runs completed, each with its own blocks; the old run is untouched.
        assert by_name["markdown"].status == "completed"
        assert by_name["html"].status == "completed"
        assert _block_count(session, by_name["markdown"].id) > 0, "old run keeps its blocks"
        assert _block_count(session, by_name["html"].id) > 0, "new run has its own blocks"

        # Importing the same (html) profile again -> idempotent, still 2 runs.
        again = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=roots,
            media_type="text/markdown",
            parser_profile="html",
        )
        session.commit()
        assert again.reused_version is True
        assert len(_runs_for_version(session, first.version_id)) == 2

    def test_upgrade_reverse_order_html_then_markdown(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "page.html", HTML_BODY)
        roots = [tmp_path / "imports"]

        html_first = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=roots,
            media_type="text/html",
        )
        session.commit()
        run_names = [r.parser_name for r in _runs_for_version(session, html_first.version_id)]
        assert run_names == ["html"]

        # Now parse the same version with the markdown profile -> second run.
        md_second = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=roots,
            media_type="text/markdown",
        )
        session.commit()
        assert md_second.version_id == html_first.version_id
        runs = _runs_for_version(session, html_first.version_id)
        assert len(runs) == 2
        assert {r.parser_name for r in runs} == {"html", "markdown"}
        assert all(r.status == "completed" for r in runs)
        assert all(_block_count(session, r.id) > 0 for r in runs)


# --- quarantine + resource limits ---------------------------------------------


class TestQuarantine:
    def test_size_limit_quarantines_without_parsing(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        big = _write(tmp_path, "big.md", b"# Title\n\n" + b"x" * 2000)

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=big,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/markdown",
            max_parse_bytes=100,  # injected tiny limit; body is ~2000 bytes
        )
        session.commit()

        assert result.quarantined is True
        assert result.quarantine_reason == "size-limit"
        assert result.block_count == 0
        # The version was still published and carries a quarantined run.
        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].status == "quarantined"
        assert "size-limit" in (runs[0].error or "")
        # No content blocks were recorded for the quarantined run.
        assert _block_count(session, runs[0].id) == 0
        # The artifact bytes stay verified (quarantine is parseability, not bytes).
        artifact = session.get(ArtifactModel, result.artifact_id)
        assert artifact.integrity_state == "verified"
        assert artifact.quarantined_at is None

    def test_undecodable_bytes_quarantine_markdown_without_raising(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        # Not valid UTF-8; MarkdownProfile.decode raises ValueError -> quarantined.
        bad = _write(tmp_path, "bad.md", b"\xff\xfe\x00\x01not-utf8")

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=bad,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/markdown",
        )
        session.commit()

        assert result.quarantined is True
        assert result.quarantine_reason == "undecodable"
        assert result.block_count == 0
        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].status == "quarantined"
        assert "undecodable" in (runs[0].error or "")
        assert _block_count(session, runs[0].id) == 0
        # Bytes left verified on disk.
        artifact = session.get(ArtifactModel, result.artifact_id)
        assert artifact.integrity_state == "verified"

    def test_block_limit_quarantines_without_recording_blocks(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        # List-heavy doc: one block per list item (50 items).
        items = "\n".join(f"- item {i}" for i in range(50)) + "\n"
        listy = _write(tmp_path, "listy.md", items.encode())

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=listy,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/markdown",
            max_blocks=5,  # injected tiny limit; the doc parses to 50 blocks
        )
        session.commit()

        assert result.quarantined is True
        assert result.quarantine_reason == "block-limit"
        assert result.block_count == 0
        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].status == "quarantined"
        assert "block-limit" in (runs[0].error or "")
        assert _block_count(session, runs[0].id) == 0  # NO blocks recorded

    def test_module_defaults_are_sane(self) -> None:
        assert MAX_PARSE_BYTES == 5 * 1024 * 1024
        assert MAX_BLOCKS == 20000

    def test_within_limits_is_not_quarantined(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "ok.md", MD_BODY)

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/markdown",
            max_parse_bytes=1024,
            max_blocks=100,
        )
        session.commit()

        assert result.quarantined is False
        assert result.quarantine_reason is None
        assert result.block_count > 0
        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].status == "completed"


# --- normal happy path unchanged ----------------------------------------------


class TestHappyPath:
    def test_normal_import_records_one_completed_run_and_blocks(self, env) -> None:
        records, session, workspace, source, tmp_path = env
        doc = _write(tmp_path, "report.md", MD_BODY)

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/markdown",
        )
        session.commit()

        assert result.reused_version is False
        assert result.quarantined is False
        assert result.block_count > 0
        runs = _runs_for_version(session, result.version_id)
        assert len(runs) == 1
        assert runs[0].status == "completed"
        assert runs[0].error is None
        assert runs[0].config_hash == get_profile("markdown").config_hash
        # Blocks hang off the parse run and match the reported count.
        assert _block_count(session, runs[0].id) == result.block_count
