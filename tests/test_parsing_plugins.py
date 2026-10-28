"""Offline tests for Step 08 (increment 3): optional document-parser plugins.

Run fully offline (no network, no real DB): the pipeline is exercised
against the SQLite engine from ``tests.db_helpers`` and the plugin is the
in-repo, dependency-free ``tests.plugins.dummy_pdf_profile`` (a trivial
``BYPDF:`` text format). Nothing here imports an optional framework — the
spec forbids an optional framework becoming a mandatory dependency, so the
end-to-end proof uses zero new dependencies.

Covered:

- ``AIO_PARSER_PLUGINS`` unset -> ``load_plugin_profiles()`` returns ``[]``
  and built-in ``get_profile`` behavior is unchanged (markdown + html
  resolve; unknown name still KeyError).
- ``AIO_PARSER_PLUGINS=tests.plugins.dummy_pdf_profile:DUMMY_PDF`` (set via
  monkeypatch, repo root importable) -> the dummy profile is selectable and
  ``import_and_parse(parser_profile="dummy-pdf")`` on a ``BYPDF:`` file
  yields a completed parse run with the plugin's blocks; every block
  locator's byte span slices back to the stored artifact verbatim.
- A broken entry (``does_not_exist:Nope``) -> ``PluginError`` at load;
  built-ins still resolve after the failed load.
- Protocol-shape validation: an object missing ``parse`` is rejected with
  ``PluginError``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import ArtifactModel, ContentBlockModel, ParseRunModel
from ai_observatory.db.records import Records
from ai_observatory.parsing import HtmlProfile, MarkdownProfile, get_profile
from ai_observatory.parsing.plugins import (
    ENV_PLUGINS,
    PluginError,
    clear_cache,
    load_plugin_profiles,
)
from ai_observatory.pipeline import import_and_parse

REPO_ROOT = Path(__file__).resolve().parents[1]

DUMMY_BODY = (
    b"BYPDF:\nFirst paragraph line one.\nFirst paragraph line two, wrapped.\n\nSecond paragraph.\n"
)

BROKEN_SHAPE_ENTRY = "tests.plugins.broken_shapes:MissingParseProfile"
BROKEN_IMPORT_ENTRY = "does_not_exist:Nope"


@pytest.fixture(autouse=True)
def reset_plugin_state() -> None:
    """Every test starts from a clean process-level plugin cache + registry."""
    import ai_observatory.parsing as parsing

    clear_cache()
    parsing.clear_plugin_profiles()
    yield
    clear_cache()
    parsing.clear_plugin_profiles()


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("parsing-plugins-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source, tmp_path
    session.close()
    engine.dispose()


def _write(tmp_path: Path, name: str, payload: bytes) -> Path:
    path = tmp_path / "imports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _blocks_for_run(session, parse_run_id):
    return list(
        session.scalars(
            select(ContentBlockModel)
            .where(ContentBlockModel.parse_run_id == parse_run_id)
            .order_by(ContentBlockModel.ordinal)
        )
    )


# --- AIO_PARSER_PLUGINS unset ------------------------------------------------


class TestEnvUnset:
    def test_load_returns_empty_list(self) -> None:
        assert load_plugin_profiles() == []

    def test_builtin_get_profile_behavior_unchanged(self) -> None:
        assert isinstance(get_profile("markdown"), MarkdownProfile)
        assert isinstance(get_profile("html"), HtmlProfile)
        assert isinstance(get_profile("html", "1.0"), HtmlProfile)
        with pytest.raises(KeyError):
            get_profile("does-not-exist")

    def test_unset_load_registers_nothing(self) -> None:
        # The spec: an unset var loads nothing; no plugin name resolves.
        load_plugin_profiles()
        with pytest.raises(KeyError):
            get_profile("dummy-pdf")


# --- dummy plugin selectable + end-to-end import_and_parse --------------------


class TestDummyPluginEndToEnd:
    def test_dummy_profile_selectable_via_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_PLUGINS, "tests.plugins.dummy_pdf_profile:DUMMY_PDF")
        profiles = load_plugin_profiles()
        assert [p.name for p in profiles] == ["dummy-pdf"]
        assert profiles[0].version == "1.0"
        # Registered into the registry: get_profile resolves it.
        assert get_profile("dummy-pdf").name == "dummy-pdf"
        # Built-ins still resolve alongside the plugin.
        assert isinstance(get_profile("markdown"), MarkdownProfile)
        assert isinstance(get_profile("html"), HtmlProfile)

    def test_import_and_parse_with_plugin_profile(
        self, env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        records, session, workspace, source, tmp_path = env
        monkeypatch.setenv(ENV_PLUGINS, "tests.plugins.dummy_pdf_profile:DUMMY_PDF")
        doc = _write(tmp_path, "doc.bypdf", DUMMY_BODY)

        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=[tmp_path / "imports"],
            media_type="application/pdf",
            parser_profile="dummy-pdf",
        )
        session.commit()

        assert result.block_count == 3
        runs = list(
            session.scalars(
                select(ParseRunModel).where(ParseRunModel.input_version_id == result.version_id)
            )
        )
        assert len(runs) == 1
        run = runs[0]
        assert run.parser_name == "dummy-pdf"
        assert run.parser_version == "1.0"
        assert run.status == "completed"

        # The plugin's blocks, verbatim.
        blocks = _blocks_for_run(session, run.id)
        assert [b.original_text for b in blocks] == [
            "First paragraph line one.",
            "First paragraph line two, wrapped.",
            "Second paragraph.",
        ]
        assert all(b.block_kind == "paragraph" for b in blocks)

        # Locator integrity: every byte span slices back to the stored
        # artifact verbatim (byte-stable locators, spec §5).
        artifact = session.scalar(
            select(ArtifactModel).where(ArtifactModel.id == result.artifact_id)
        )
        assert artifact is not None
        body = records.store.read(artifact)
        for b in blocks:
            loc = b.locator
            span = body[loc["byte_start"] : loc["byte_end"]]
            assert span.decode("utf-8") == b.original_text
            # Line span agrees with the byte span.
            line_slice = body.split(b"\n")[loc["line_start"] - 1 : loc["line_end"]]
            assert b"\n".join(line_slice).decode("utf-8").strip() == b.original_text.strip()


# --- broken entry: PluginError, built-ins survive ------------------------------


class TestBrokenEntry:
    def test_bad_import_entry_raises_plugin_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_PLUGINS, BROKEN_IMPORT_ENTRY)
        with pytest.raises(PluginError, match="does_not_exist"):
            load_plugin_profiles()
        # Built-ins still resolve after a failed load.
        assert isinstance(get_profile("markdown"), MarkdownProfile)
        assert isinstance(get_profile("html"), HtmlProfile)
        with pytest.raises(KeyError):
            get_profile("dummy-pdf")

    def test_broken_entry_surfaces_at_selection_time(
        self, env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A broken plugin fails loudly at selection time, never built-ins."""
        records, session, workspace, source, tmp_path = env
        monkeypatch.setenv(ENV_PLUGINS, BROKEN_IMPORT_ENTRY)
        doc = _write(tmp_path, "doc.bypdf", DUMMY_BODY)

        with pytest.raises(PluginError, match="does_not_exist"):
            import_and_parse(
                session,
                records,
                workspace=workspace,
                source=source,
                target=doc,
                allowed_roots=[tmp_path / "imports"],
                parser_profile="dummy-pdf",
            )

        # Built-in selection is untouched: markdown still parses fine.
        md_doc = _write(tmp_path, "doc.md", b"# T\n\nhello\n")
        result = import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=md_doc,
            allowed_roots=[tmp_path / "imports"],
            parser_profile="markdown",
        )
        session.commit()
        assert result.block_count == 2

    def test_broken_entry_still_raises_on_later_selection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The cached failure keeps failing loudly (no silent degradation)."""
        monkeypatch.setenv(ENV_PLUGINS, BROKEN_IMPORT_ENTRY)
        with pytest.raises(PluginError):
            load_plugin_profiles()
        # Second selection in the same process: same loud failure.
        with pytest.raises(PluginError, match="does_not_exist"):
            load_plugin_profiles()


# --- protocol-shape validation --------------------------------------------------


class TestProtocolShapeValidation:
    def test_object_missing_parse_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_PLUGINS, BROKEN_SHAPE_ENTRY)
        with pytest.raises(PluginError, match="'parse'"):
            load_plugin_profiles()
        # Not registered: the broken name does not resolve.
        with pytest.raises(KeyError):
            get_profile("broken-shape")
        assert isinstance(get_profile("markdown"), MarkdownProfile)

    def test_non_string_name_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_PLUGINS, "tests.plugins.broken_shapes:NonStringNameProfile")
        with pytest.raises(PluginError, match="'name'"):
            load_plugin_profiles()

    def test_missing_attribute_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_PLUGINS, "tests.plugins.dummy_pdf_profile:NO_SUCH_ATTR")
        with pytest.raises(PluginError, match="NO_SUCH_ATTR"):
            load_plugin_profiles()


# --- lazy-load discipline --------------------------------------------------------


class TestLazyLoad:
    def test_env_scanned_once_per_process(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_PLUGINS, "tests.plugins.dummy_pdf_profile:DUMMY_PDF")
        first = load_plugin_profiles()
        # The env changes after the first scan; the cache must ignore it.
        monkeypatch.delenv(ENV_PLUGINS)
        second = load_plugin_profiles()
        assert first == second
        assert [p.name for p in second] == ["dummy-pdf"]

    def test_builtin_selection_never_calls_plugin_load(
        self, env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Built-in parser_profile and the None path never trigger a plugin scan."""
        records, session, workspace, source, tmp_path = env
        monkeypatch.setenv(ENV_PLUGINS, "tests.plugins.dummy_pdf_profile:DUMMY_PDF")

        calls: list[str] = []

        def spy() -> list:
            calls.append("load")
            return []

        # Spy on the exact function the pipeline would call (local import in
        # evidence.py pulls the attribute from this module at call time).
        monkeypatch.setattr("ai_observatory.parsing.plugins.load_plugin_profiles", spy)
        doc = _write(tmp_path, "doc.md", b"# T\n\nhello\n")

        # Built-in name: resolves without touching the plugin loader.
        import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc,
            allowed_roots=[tmp_path / "imports"],
            parser_profile="markdown",
        )
        assert calls == []
        with pytest.raises(KeyError):
            get_profile("dummy-pdf")

        # Media-type path (parser_profile=None): also untouched.
        doc2 = _write(tmp_path, "doc2.md", b"# T\n\nworld\n")
        import_and_parse(
            session,
            records,
            workspace=workspace,
            source=source,
            target=doc2,
            allowed_roots=[tmp_path / "imports"],
            media_type="text/markdown",
        )
        session.commit()
        assert calls == []
        with pytest.raises(KeyError):
            get_profile("dummy-pdf")
