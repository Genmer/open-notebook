"""Tests for export_data/import_data (commands/data_transfer_commands.py).

repo_query/repo_upsert are stubbed (QueryRecorder pattern), so no database is
touched; the zip handling runs for real against tmp directories.
"""

import hashlib
import json
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from surrealdb import RecordID

import commands.data_transfer_commands as dtc
from commands.data_transfer_commands import (
    ExportDataInput,
    ImportDataInput,
    export_data_command,
    import_data_command,
)

SOURCE_ID = "source:s1"
NOTEBOOK_ID = "notebook:n1"
NOTE_ID = "note:note1"
VIEW_ID = "source_view:v1"
GROUP_ID = "source_group:g1"
INSIGHT_ID = "source_insight:si1"
EMB_IDS = ["source_embedding:e1", "source_embedding:e2"]
ANNOTATION_ID = "source_annotation:sa1"
TRANSFORMATION_ID = "transformation:t1"
CREDENTIAL_ID = "credential:c1"
MODEL_ID = "model:m1"
CIPHER_KEY_ENV = "test-encryption-key"
# Deterministic ciphertext for CIPHER_KEY_ENV; setup in the encryption fixture.
CREDENTIAL_CIPHER = "placeholder-set-by-fixture"

_PAGE_RE = re.compile(
    r"^SELECT (.+?) FROM ([a-z_]+)(?: WHERE (.+?))? ORDER BY id LIMIT \$limit$"
)
_CONFIG_ROW_RE = re.compile(r"^SELECT \* FROM open_notebook:([a-z_]+) LIMIT 1$")


def _source_row(file_path: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": SOURCE_ID,
        "asset": {"file_path": file_path, "url": "https://example.com/report.pdf"}
        if file_path
        else None,
        "title": "Report",
        "topics": ["a"],
        "full_text": "report text",
        "last_viewed_at": datetime(2026, 9, 1, tzinfo=timezone.utc),
        "embedding_status": "completed",
        "embedding_error": None,
        "total_chunks": 2,
        "embedded_chunks": 2,
        "created": datetime(2026, 9, 1, tzinfo=timezone.utc),
        "updated": datetime(2026, 9, 2, tzinfo=timezone.utc),
    }


def _default_rows() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "notebook": [
            {
                "id": NOTEBOOK_ID,
                "name": "Research",
                "description": "",
                "archived": False,
            }
        ],
        "transformation": [
            {
                "id": TRANSFORMATION_ID,
                "name": "Sum",
                "title": "Sum",
                "description": "d",
                "prompt": "p",
                "apply_default": False,
                "model_id": "model:m1",
            }
        ],
        "source_view": [
            {
                "id": "source_view:ai_content",
                "name": "AI Content",
                "view_type": "ai_content",
            },
            {"id": VIEW_ID, "name": "Custom", "view_type": "custom"},
        ],
        "source_group": [
            {"id": GROUP_ID, "name": "G", "source_view": VIEW_ID, "parent": None}
        ],
        "source": [_source_row()],
        "source_insight": [
            {
                "id": INSIGHT_ID,
                "source": SOURCE_ID,
                "insight_type": "Summary",
                "content": "insight",
                "embedding": [0.1, 0.2, 0.3],
            }
        ],
        "note": [
            {
                "id": NOTE_ID,
                "title": "N",
                "note_type": "human",
                "content": "note",
                "embedding": [0.4, 0.5, 0.6],
            }
        ],
        "source_annotation": [
            {
                "id": ANNOTATION_ID,
                "source": SOURCE_ID,
                "color": "gold",
                "line_style": "wavy",
                "body": "易错点",
                "display_position": None,
                "quote": "划线文字",
                "text_anchor": None,
                "pdf_anchor": {
                    "page": 3,
                    "quads": [{"x1": 10, "y1": 700, "x2": 300, "y2": 715}],
                },
                "page": 3,
                "start_offset": None,
            },
        ],
        "reference": [{"id": "reference:r1", "in": SOURCE_ID, "out": NOTEBOOK_ID}],
        "artifact": [{"id": "artifact:a1", "in": NOTE_ID, "out": NOTEBOOK_ID}],
        "source_group_member": [
            {"id": "source_group_member:m1", "in": SOURCE_ID, "out": GROUP_ID}
        ],
        "source_embedding": [
            {
                "id": EMB_IDS[0],
                "source": SOURCE_ID,
                "order": 0,
                "content": "chunk 0",
                "embedding": [0.1, 0.2, 0.3],
            },
            {
                "id": EMB_IDS[1],
                "source": SOURCE_ID,
                "order": 1,
                "content": "chunk 1",
                "embedding": [0.4, 0.5, 0.6],
            },
        ],
        "content_settings": [
            {
                "id": "open_notebook:content_settings",
                "default_content_processing_engine_doc": "auto",
                "chunk_size": 800,
                "chunk_overlap": 100,
                "usage_tracking_enabled": True,
                "internal_runtime_state": "must not be exported",
            }
        ],
        "default_prompts": [
            {
                "id": "open_notebook:default_prompts",
                "transformation_instructions": "Custom prompt test",
            }
        ],
        "credential": [
            {
                "id": CREDENTIAL_ID,
                "name": "Main",
                "provider": "openai",
                "modalities": ["language", "embedding"],
                "api_key": CREDENTIAL_CIPHER,
                "base_url": None,
                "config": {"num_ctx": 8192},
                "created": datetime(2026, 9, 1, tzinfo=timezone.utc),
                "updated": datetime(2026, 9, 2, tzinfo=timezone.utc),
            }
        ],
        "annotation_settings": [
            {
                "id": "open_notebook:annotation_settings",
                "color_names": {"gold": "重点"},
            }
        ],
        "model": [
            {
                "id": MODEL_ID,
                "name": "GPT",
                "provider": "openai",
                "type": "language",
                "credential": CREDENTIAL_ID,
                "price_input_per_m": 0.5,
                "price_output_per_m": 1.5,
                "price_source": "manual",
                "price_matched_key": None,
                "price_fetched_at": None,
            },
        ],
        "default_models": [
            {
                "id": "open_notebook:default_models",
                "default_chat_model": MODEL_ID,
                "default_transformation_model": None,
                "large_context_model": None,
                "default_text_to_speech_model": None,
                "default_speech_to_text_model": None,
                "default_embedding_model": None,
                "default_tools_model": None,
                "default_qa_model": None,
            }
        ],
    }


class TransferRecorder:
    """Routes SQL to canned results and records every query/write."""

    def __init__(
        self,
        tables: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        existing_ids: Optional[Dict[str, Set[str]]] = None,
        existing_pairs: Optional[Dict[str, Set[Tuple[str, str]]]] = None,
        models: Optional[List[str]] = None,
        embedding_lengths: Optional[List[int]] = None,
        existing_transformation_titles: Optional[Dict[str, str]] = None,
    ):
        self.tables = _default_rows() if tables is None else tables
        self.existing_ids = existing_ids or {}
        self.existing_pairs = existing_pairs or {}
        self.existing_transformation_titles = existing_transformation_titles or {}
        self.models = models or []
        self.embedding_lengths = embedding_lengths or []
        self.queries: List[Tuple[str, Optional[Dict[str, Any]]]] = []
        self.writes: List[Tuple[str, Optional[Dict[str, Any]]]] = []
        self.states: List[Tuple[str, Dict[str, Any]]] = []

    async def __call__(self, sql: str, params: Optional[Dict[str, Any]] = None):
        self.queries.append((sql, params))
        if sql.startswith("UPSERT $target SET"):
            assert params is not None
            data: Dict[str, Any] = {
                "kind": params["kind"],
                "progress": params["progress"],
            }
            if "command_id" in params:
                data["command_id"] = params["command_id"]
            if "result" in params:
                data["result"] = params["result"]
            self.states.append((str(params["target"]), data))
            return []
        if sql.startswith("UPSERT open_notebook:"):
            self.writes.append((sql, params))
            return []
        if sql.startswith(("CREATE", "RELATE")) or sql.startswith("UPDATE $id SET"):
            self.writes.append((sql, params))
            return []
        if sql.startswith("SELECT id FROM notebook WHERE id IN"):
            # resolve_notebook_scope existence check
            wanted = {str(v) for v in (params or {}).get("ids", [])}
            return [
                {"id": r["id"]}
                for r in self.tables.get("notebook", [])
                if str(r["id"]) in wanted
            ]
        if sql.startswith("SELECT VALUE in FROM reference WHERE out IN"):
            # Membership lookup for scope="notebooks" (in=source, out=notebook);
            # SELECT VALUE strips the field, SurrealDB returns bare values.
            wanted = {str(v) for v in (params or {}).get("notebooks", [])}
            return [
                str(r["in"])
                for r in self.tables.get("reference", [])
                if str(r.get("out")) in wanted
            ]
        if sql.startswith("SELECT VALUE in FROM artifact WHERE out IN"):
            wanted = {str(v) for v in (params or {}).get("notebooks", [])}
            return [
                str(r["in"])
                for r in self.tables.get("artifact", [])
                if str(r.get("out")) in wanted
            ]
        if "SELECT VALUE count()" in sql:
            table = sql.split("FROM ")[1].split()[0]
            rows = self.tables.get(table, [])
            rows = _apply_scope_where(sql, params, rows)
            return [{"count": len(rows)}]
        if sql in ("SELECT * FROM credential", "SELECT * FROM model"):
            table = sql[len("SELECT * FROM ") :]
            return list(self.tables.get(table, []))
        if "SELECT VALUE id FROM model" in sql:
            return list(self.models)
        if "SELECT VALUE id FROM " in sql:
            table = sql[len("SELECT VALUE id FROM ") :].strip()
            return sorted(self.existing_ids.get(table, set()))
        if "SELECT VALUE array::len" in sql:
            return list(self.embedding_lengths)
        if "SELECT in, out FROM " in sql:
            edge = sql[len("SELECT in, out FROM ") :].strip()
            return [
                {"in": a, "out": b}
                for a, b in sorted(self.existing_pairs.get(edge, set()))
            ]
        if "SELECT title, prompt FROM transformation" in sql:
            return [
                {"title": title, "prompt": prompt}
                for title, prompt in sorted(self.existing_transformation_titles.items())
            ]
        if sql == "SELECT id, name FROM project_env":
            return [
                {"id": r["id"], "name": r.get("name")}
                for r in self.tables.get("project_env", [])
            ]
        if sql.startswith("SELECT * FROM project_env_verification WHERE project_env ="):
            env_ref = str((params or {}).get("id"))
            runs = [
                r
                for r in self.tables.get("project_env_verification", [])
                if str(r.get("project_env")) == env_ref
            ]
            runs.sort(key=lambda r: str(r.get("created") or ""))
            return runs[-1:]
        match = _CONFIG_ROW_RE.match(sql)
        if match:
            return self.tables.get(match.group(1), [])[:1]
        match = _PAGE_RE.match(sql)
        if match:
            _, table, where = match.groups()
            rows = list(self.tables.get(table, []))
            rows = _apply_scope_where(sql, params, rows)
            if where and "id NOT IN $defaults" in where and params:
                defaults = {str(d) for d in params.get("defaults", [])}
                rows = [r for r in rows if str(r["id"]) not in defaults]
            if where and "id > $last" in where and params and params.get("last"):
                last = str(params["last"])
                rows = [r for r in rows if str(r["id"]) > last]
            return rows
        raise AssertionError(f"Unexpected query: {sql[:160]!r}")

    def state_stages(self, kind: str) -> List[str]:
        prefix = f"data_transfer_state:{kind}"
        return [d["progress"]["stage"] for t, d in self.states if t == prefix]

    def state_percents(self, kind: str) -> List[int]:
        prefix = f"data_transfer_state:{kind}"
        return [d["progress"]["percent"] for t, d in self.states if t == prefix]


_DEFAULTS = SimpleNamespace(default_embedding_model="model:emb")


def _apply_scope_where(
    sql: str, params: Optional[Dict[str, Any]], rows: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Apply the notebook-scope IN filters the notebook-scope export injects.

    Handles "<field> IN $<param>" clauses for the field names the command
    actually emits (id, source, in, out, notebook); other SQL passes through.
    """
    if "(source IN $sources) OR (target_type = 'source_group')" in sql:
        # model_essay_mark: 来源级标记跟选中来源，文件夹级标记整表带走
        wanted = {str(v) for v in (params or {}).get("sources", [])}
        return [
            r
            for r in rows
            if str(r.get("source")) in wanted or r.get("target_type") == "source_group"
        ]
    for field, param in (
        ("id", "notebooks"),
        ("id", "sources"),
        ("id", "notes"),
        ("source", "sources"),
        ("in", "sources"),
        ("out", "notebooks"),
        ("notebook", "notebooks"),
    ):
        if f"{field} IN ${param}" in sql and params and params.get(param):
            wanted = {str(v) for v in params[param]}
            rows = [r for r in rows if str(r.get(field)) in wanted]
    return rows


@pytest.fixture
def encryption_key(monkeypatch):
    """Real OPEN_NOTEBOOK_ENCRYPTION_KEY with the module-level cache reset
    (encryption.py caches the key on first use, so env changes are otherwise
    ignored within one test session)."""
    import open_notebook.utils.encryption as enc

    monkeypatch.setenv("OPEN_NOTEBOOK_ENCRYPTION_KEY", CIPHER_KEY_ENV)
    monkeypatch.setattr(enc, "_ENCRYPTION_KEY", None)
    monkeypatch.setitem(
        globals(), "CREDENTIAL_CIPHER", enc.encrypt_value("sk-secret-1234")
    )
    yield CIPHER_KEY_ENV


@pytest.fixture
def no_encryption_key(monkeypatch):
    """Force the 'no key configured' path even if .env carries one."""
    import open_notebook.utils.encryption as enc

    monkeypatch.delenv("OPEN_NOTEBOOK_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("OPEN_NOTEBOOK_ENCRYPTION_KEY_FILE", raising=False)
    monkeypatch.setattr(enc, "_ENCRYPTION_KEY", None)
    # get_fernet() caches its instance; a stale one would outlive the deleted key
    monkeypatch.setattr(enc, "_FERNET", None)
    monkeypatch.setattr(enc, "_FERNET_LEGACY", None)
    yield None


async def _run_export(recorder, exports, uploads, include_files=True, **input_kwargs):
    with (
        patch.multiple(
            "commands.data_transfer_commands",
            repo_query=recorder,
            EXPORTS_FOLDER=exports,
            UPLOADS_FOLDER=uploads,
        ),
        # resolve_notebook_scope lives in the domain module and queries
        # through ITS namespace's repo_query, not the commands one.
        patch("open_notebook.domain.notebook.repo_query", recorder),
        patch.object(
            dtc.DefaultModels, "get_instance", new=AsyncMock(return_value=_DEFAULTS)
        ),
    ):
        return await export_data_command(
            ExportDataInput(include_files=include_files, **input_kwargs)
        )


async def _run_import(recorder, uploads, package_path, **input_kwargs):
    with (
        patch.multiple(
            "commands.data_transfer_commands",
            repo_query=recorder,
            UPLOADS_FOLDER=uploads,
        ),
        patch.object(
            dtc.DefaultModels, "get_instance", new=AsyncMock(return_value=_DEFAULTS)
        ),
        patch(
            "commands.data_transfer_commands.ensure_default_views",
            new=AsyncMock(return_value=None),
        ),
    ):
        return await import_data_command(
            ImportDataInput(package_path=str(package_path), **input_kwargs)
        )


def _build_package(
    path,
    rows: Dict[str, List[Dict[str, Any]]],
    files: Dict[str, bytes],
    manifest_overrides: Optional[Dict[str, Any]] = None,
    format_version: int = 1,
    member_extra: Optional[Dict[str, bytes]] = None,
):
    with zipfile.ZipFile(path, "w") as zf:
        for table, table_rows in rows.items():
            with zf.open(f"data/{table}.ndjson", "w") as member:
                for row in table_rows:
                    member.write((json.dumps(row, default=str) + "\n").encode("utf-8"))
        for name, content in files.items():
            zf.writestr(name, content)
        for name, content in (member_extra or {}).items():
            zf.writestr(name, content)
        manifest = {
            "format_version": format_version,
            "app_version": "test",
            "exported_at": "2026-09-23T00:00:00+00:00",
            "embedding": {"model_id": "model:emb", "dominant_dimension": 3},
            "counts": {t: len(r) for t, r in rows.items()},
            "files": {
                name: {
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size": len(content),
                }
                for name, content in files.items()
            },
        }
        manifest.update(manifest_overrides or {})
        zf.writestr("manifest.json", json.dumps(manifest))


def _package_rows() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "notebook": [
            {
                "id": NOTEBOOK_ID,
                "name": "Research",
                "created": "2026-09-01T00:00:00+00:00",
            }
        ],
        "transformation": [
            {
                "id": TRANSFORMATION_ID,
                "name": "Sum",
                "title": "Sum",
                "description": "d",
                "prompt": "p",
                "apply_default": False,
                "model_id": "model:m1",
            }
        ],
        "source_view": [{"id": VIEW_ID, "name": "Custom", "view_type": "custom"}],
        "source_group": [{"id": GROUP_ID, "name": "G", "source_view": VIEW_ID}],
        "source": [
            {
                "id": SOURCE_ID,
                "title": "Report",
                "asset": {
                    "file_path": "/source-env/uploads/report.pdf",
                    "url": "https://example.com/report.pdf",
                },
                "embedding_status": "completed",
                "total_chunks": 2,
                "embedded_chunks": 2,
                "created": "2026-09-01T00:00:00+00:00",
            }
        ],
        "source_insight": [
            {
                "id": INSIGHT_ID,
                "source": SOURCE_ID,
                "insight_type": "Summary",
                "content": "insight",
                "embedding": [0.1, 0.2, 0.3],
            }
        ],
        "note": [
            {
                "id": NOTE_ID,
                "title": "N",
                "note_type": "human",
                "content": "note",
                "embedding": [0.4, 0.5, 0.6],
            }
        ],
        "source_annotation": [
            {
                "id": ANNOTATION_ID,
                "source": SOURCE_ID,
                "color": "fern",
                "line_style": "straight",
                "body": None,
                "display_position": None,
                "quote": "quote text",
                "page": 2,
                "start_offset": 10,
            },
        ],
        "reference": [{"in": SOURCE_ID, "out": NOTEBOOK_ID}],
        "artifact": [{"in": NOTE_ID, "out": NOTEBOOK_ID}],
        "source_group_member": [{"in": SOURCE_ID, "out": GROUP_ID}],
        "source_embedding": [
            {
                "id": EMB_IDS[0],
                "source": SOURCE_ID,
                "order": 0,
                "content": "chunk 0",
                "embedding": [0.1, 0.2, 0.3],
            },
            {
                "id": EMB_IDS[1],
                "source": SOURCE_ID,
                "order": 1,
                "content": "chunk 1",
                "embedding": [0.4, 0.5, 0.6],
            },
        ],
    }


def _all_existing() -> Dict[str, Set[str]]:
    rows = _package_rows()
    # .get: _package_rows() is the minimal v1 package, so tables added in
    # later format versions (agent, ...) have no rows here.
    existing = {
        t: {str(r["id"]) for r in rows.get(t, [])}
        for t in dtc.DATA_TABLES + (dtc.EMBEDDING_TABLE,)
    }
    return existing


class TestExport:
    @pytest.mark.asyncio
    async def test_export_zip_contents_and_manifest(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        report = uploads / "report.pdf"
        report.write_bytes(b"fake pdf content")

        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(report))]
        recorder = TransferRecorder(tables=tables)
        exports = str(tmp_path / "exports")

        output = await _run_export(recorder, exports, str(uploads))

        assert output.success is True
        assert output.package_path and output.package_path.startswith(exports)
        assert output.package_size_bytes > 0
        assert output.files_skipped == 0

        with zipfile.ZipFile(output.package_path) as zf:
            names = zf.namelist()
            assert "manifest.json" in names
            assert "data/source.ndjson" in names
            assert "data/reference.ndjson" in names
            assert "files/s1/report.pdf" in names

            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["format_version"] == 6
            assert manifest["package_type"] == "full"
            assert manifest["counts"]["source"] == 1
            assert manifest["counts"]["source_embedding"] == 2
            assert manifest["counts"]["files"] == 1
            assert manifest["embedding"]["dominant_dimension"] == 3
            assert manifest["embedding"]["model_id"] == "model:emb"
            entry = manifest["files"]["files/s1/report.pdf"]
            assert entry["sha256"] == hashlib.sha256(b"fake pdf content").hexdigest()
            assert entry["size"] == len(b"fake pdf content")

            source_lines = [
                json.loads(line)
                for line in zf.read("data/source.ndjson").decode().splitlines()
            ]
            assert len(source_lines) == 1
            row = source_lines[0]
            assert row["id"] == SOURCE_ID
            assert "command" not in row
            assert "embedding_command" not in row
            assert row["embedding_status"] == "completed"

            view_lines = {
                json.loads(line)["id"]
                for line in zf.read("data/source_view.ndjson").decode().splitlines()
            }
            assert view_lines == {VIEW_ID}

            ref = json.loads(zf.read("data/reference.ndjson").decode().splitlines()[0])
            assert ref == {"in": SOURCE_ID, "out": NOTEBOOK_ID}

            emb_lines = zf.read("data/source_embedding.ndjson").decode().splitlines()
            assert len(emb_lines) == 2

            assert "data/content_settings.ndjson" in names
            assert "data/default_prompts.ndjson" in names
            assert manifest["counts"]["content_settings"] == 1
            assert manifest["counts"]["default_prompts"] == 1
            cs_row = json.loads(
                zf.read("data/content_settings.ndjson").decode().splitlines()[0]
            )
            assert cs_row["id"] == "open_notebook:content_settings"
            assert cs_row["chunk_size"] == 800
            assert cs_row["usage_tracking_enabled"] is True
            assert "internal_runtime_state" not in cs_row
            dp_row = json.loads(
                zf.read("data/default_prompts.ndjson").decode().splitlines()[0]
            )
            assert dp_row["id"] == "open_notebook:default_prompts"
            assert dp_row["transformation_instructions"] == "Custom prompt test"

        assert not [p for p in os.listdir(exports) if p.startswith(".export_")]

    @pytest.mark.asyncio
    async def test_export_without_models_never_queries_sensitive_tables(self, tmp_path):
        recorder = TransferRecorder()
        await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        forbidden = [
            "credential",
            "provider_configs",
            "model_usage",
            "chat_session",
            "command",
            "refers_to",
        ]
        for sql, _ in recorder.queries:
            # State writes carry a command_id field, never the command table.
            if sql.startswith("UPSERT $target SET"):
                continue
            # \b: model_essay_mark is a data table, not the model config table
            assert not re.search(r"FROM model\b", sql), sql[:120]
            for word in forbidden:
                assert word not in sql, (
                    f"sensitive table {word!r} in query: {sql[:120]}"
                )

    @pytest.mark.asyncio
    async def test_export_without_models_writes_no_model_members(self, tmp_path):
        recorder = TransferRecorder()
        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        with zipfile.ZipFile(output.package_path) as zf:
            names = zf.namelist()
        for table in dtc.MODEL_CONFIG_TABLES:
            assert f"data/{table}.ndjson" not in names
        assert "credential" not in output.counts
        assert "model" not in output.counts

    @pytest.mark.asyncio
    async def test_export_stage_sequence_monotonic(self, tmp_path):
        recorder = TransferRecorder()
        await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        stages = recorder.state_stages("export")
        order = list(dtc.EXPORT_STAGES) + ["done"]
        indexes = [
            order.index(s) if s in order else order.index("collecting")
            for s in stages
            if s != "starting"
        ]
        assert indexes == sorted(indexes)
        percents = [
            p
            for s, p in zip(
                recorder.state_stages("export"), recorder.state_percents("export")
            )
            if s != "starting"
        ]
        assert percents == sorted(percents)
        assert recorder.state_stages("export")[-1] == "done"

    @pytest.mark.asyncio
    async def test_export_include_files_false_has_no_files_members(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"never exported")

        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(uploads / "report.pdf"))]
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(
            recorder, str(tmp_path / "exports"), str(uploads), include_files=False
        )

        with zipfile.ZipFile(output.package_path) as zf:
            assert not [n for n in zf.namelist() if n.startswith("files/")]
        manifest_counts = output.counts
        assert manifest_counts["files"] == 0

    @pytest.mark.asyncio
    async def test_export_skips_missing_files(self, tmp_path):
        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(tmp_path / "missing.pdf"))]
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        assert output.files_skipped == 1
        assert output.skipped_files == [
            {
                "source_id": SOURCE_ID,
                "file": str(tmp_path / "missing.pdf"),
                "reason": "missing_on_disk",
            }
        ]
        with zipfile.ZipFile(output.package_path) as zf:
            assert not [n for n in zf.namelist() if n.startswith("files/")]

    @pytest.mark.asyncio
    async def test_export_records_invalid_path_skip_details(self, tmp_path):
        tables = _default_rows()
        # A trailing slash yields an empty basename -> invalid_path branch.
        tables["source"] = [_source_row(file_path=str(tmp_path) + "/")]
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        assert output.files_skipped == 1
        assert output.skipped_files[0]["reason"] == "invalid_path"
        assert output.skipped_files[0]["source_id"] == SOURCE_ID

    @pytest.mark.asyncio
    async def test_full_export_has_no_refers_to_member(self, tmp_path):
        # refers_to rows exist in this environment but must not enter the
        # package (retired member table, format v6).
        tables = _default_rows()
        tables["refers_to"] = [{"in": "chat_session:c1", "out": NOTEBOOK_ID}]
        recorder = TransferRecorder(tables=tables)
        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))
        assert output.success is True

        with zipfile.ZipFile(output.package_path) as zf:
            assert "data/refers_to.ndjson" not in zf.namelist()
            assert "refers_to" not in output.counts


class TestNotebookScopeExport:
    """scope='notebooks' topic packages: row filtering, edge inclusion, errors."""

    def test_edge_tables_exclude_refers_to(self):
        # refers_to（对话会话引用边）v6 起退役：对话会话不进包，这些行导入
        # 后必然被跳过；旧包带着它仍可导入（见 RETIRED_MEMBER_TABLES）。
        assert "refers_to" not in dtc.EDGE_TABLES
        assert "refers_to" not in dtc.ALL_TABLES
        assert "refers_to" in dtc.RETIRED_MEMBER_TABLES

    @pytest.mark.asyncio
    async def test_notebook_scope_requires_ids(self, tmp_path):
        recorder = TransferRecorder()
        with pytest.raises(dtc.InvalidInputError):
            await _run_export(
                recorder,
                str(tmp_path / "exports"),
                str(tmp_path),
                scope="notebooks",
                notebook_ids=[],
            )

    @pytest.mark.asyncio
    async def test_notebook_scope_unknown_notebook_fails(self, tmp_path):
        recorder = TransferRecorder()
        with pytest.raises(Exception) as excinfo:
            await _run_export(
                recorder,
                str(tmp_path / "exports"),
                str(tmp_path),
                scope="notebooks",
                notebook_ids=["notebook:does-not-exist"],
            )
        assert "not found" in str(excinfo.value).lower()

    @pytest.mark.asyncio
    async def test_notebook_scope_filters_rows_and_keeps_shared_tables(self, tmp_path):
        tables = _default_rows()
        # A second notebook with its own source/note; the export below picks
        # only n1, so every n2-owned row must be absent from the package.
        tables["notebook"].append(
            {"id": "notebook:n2", "name": "Other", "description": "", "archived": False}
        )
        tables["source"].append(_source_row() | {"id": "source:s2"})
        tables["note"].append(
            {
                "id": "note:note2",
                "title": "N2",
                "note_type": "human",
                "content": "note2",
                "embedding": [0.1, 0.1, 0.1],
            }
        )
        # Second notebook's membership lives on the reference edge (in=source,
        # out=notebook). refers_to rows stay in the fixture but must not reach
        # the package (retired member table).
        tables["reference"].append({"in": "source:s2", "out": "notebook:n2"})
        tables["refers_to"] = [
            {"in": "chat_session:c1", "out": NOTEBOOK_ID},
            {"in": "chat_session:c2", "out": "notebook:n2"},
        ]
        # An annotation on the n2 source must stay out of the topic package.
        tables["source_annotation"].append(
            {"id": "source_annotation:sa2", "source": "source:s2", "color": "gold"}
        )
        tables["artifact"].append(
            {"id": "artifact:a2", "in": "note:note2", "out": "notebook:n2"}
        )
        tables["source_embedding"].append(
            {
                "id": "source_embedding:e3",
                "source": "source:s2",
                "order": 0,
                "content": "s2 chunk",
                "embedding": [0.7, 0.8, 0.9],
            }
        )
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(
            recorder,
            str(tmp_path / "exports"),
            str(tmp_path),
            scope="notebooks",
            notebook_ids=[NOTEBOOK_ID],
        )

        assert output.success is True
        with zipfile.ZipFile(output.package_path) as zf:
            names = zf.namelist()

            def rows(table: str) -> list:
                member = f"data/{table}.ndjson"
                assert member in names
                return [
                    json.loads(line) for line in zf.read(member).decode().splitlines()
                ]

            notebooks = {r["id"] for r in rows("notebook")}
            assert notebooks == {NOTEBOOK_ID}
            sources = {r["id"] for r in rows("source")}
            assert sources == {SOURCE_ID}
            notes = {r["id"] for r in rows("note")}
            assert notes == {NOTE_ID}
            embeddings = {r["source"] for r in rows("source_embedding")}
            assert embeddings == {SOURCE_ID}
            membership = {(r["in"], r["out"]) for r in rows("reference")}
            assert membership == {(SOURCE_ID, NOTEBOOK_ID)}
            assert "data/refers_to.ndjson" not in names
            # Annotations follow their source into (or out of) the package.
            annotations = {r["source"] for r in rows("source_annotation")}
            assert annotations == {SOURCE_ID}
            artifacts = {(r["in"], r["out"]) for r in rows("artifact")}
            assert artifacts == {(NOTE_ID, NOTEBOOK_ID)}
            members = {(r["in"], r["out"]) for r in rows("source_group_member")}
            assert members == {(SOURCE_ID, GROUP_ID)}
            # Shared structures stay whole for idempotent re-imports.
            assert rows("transformation")
            assert rows("source_view")
            manifest = json.loads(zf.read("manifest.json"))
            assert "refers_to" not in manifest["counts"]
            assert manifest["package_type"] == "full"
            assert manifest["counts"]["source"] == 1
            assert manifest["counts"]["notebook"] == 1


class TestRoundTrip:
    @pytest.mark.asyncio
    async def test_export_zip_reimports_and_second_pass_skips_all(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"round trip pdf")
        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(uploads / "report.pdf"))]
        export_recorder = TransferRecorder(tables=tables)
        exports = str(tmp_path / "exports")

        output = await _run_export(export_recorder, exports, str(uploads))
        assert output.success is True

        # A successful import deletes the uploaded package, so keep a copy for
        # the second pass.
        package_copy = tmp_path / "pkg_copy.zip"
        shutil.copy(output.package_path, package_copy)

        import_recorder = TransferRecorder(models=["model:m1"])
        first = await _run_import(
            import_recorder, str(tmp_path / "uploads2"), output.package_path
        )
        assert first.success is True
        assert first.imported["source"] == 1
        assert first.imported["source_embedding"] == 2
        assert first.imported["reference"] == 1
        assert first.imported["source_annotation"] == 1
        assert first.imported["annotation_settings"] == 1
        assert first.warnings == []
        update = [
            p or {}
            for sql, p in import_recorder.writes
            if sql.startswith("UPDATE $id SET asset")
        ][0]
        assert update["asset"]["file_path"].startswith(str(tmp_path / "uploads2"))

        # MVP acceptance 5: the annotation's source field imports as a record
        # link, not a bare string (RECORD_FIELDS registration).
        annotation_create = [
            p or {}
            for sql, p in import_recorder.writes
            if sql.startswith("CREATE source_annotation")
        ][0]
        assert isinstance(annotation_create["p0_source"], RecordID)
        assert str(annotation_create["p0_source"]) == SOURCE_ID

        # Second pass over an environment holding every id: zero writes.
        second_recorder = TransferRecorder(
            existing_ids=_all_existing(),
            existing_pairs={
                "reference": {(SOURCE_ID, NOTEBOOK_ID)},
                "artifact": {(NOTE_ID, NOTEBOOK_ID)},
                "source_group_member": {(SOURCE_ID, GROUP_ID)},
            },
            models=["model:m1"],
        )
        second = await _run_import(
            second_recorder, str(tmp_path / "uploads3"), package_copy
        )
        # Data records skip whole, but config records re-apply via MERGE.
        assert second.imported == {
            "content_settings": 1,
            "default_prompts": 1,
            "annotation_settings": 1,
        }
        assert [sql for sql, _ in second_recorder.writes] == [
            "UPSERT open_notebook:content_settings MERGE $data;",
            "UPSERT open_notebook:default_prompts MERGE $data;",
            "UPSERT open_notebook:annotation_settings MERGE $data;",
        ]


class TestModelRoundTrip:
    @pytest.mark.asyncio
    async def test_full_export_with_models_reimports_into_empty_env(
        self, tmp_path, encryption_key
    ):
        import open_notebook.utils.encryption as enc

        recorder = TransferRecorder()
        output = await _run_export(
            recorder, str(tmp_path / "exports"), str(tmp_path), include_models=True
        )
        assert output.success is True

        import_recorder = TransferRecorder(tables={"credential": [], "model": []})
        result = await _run_import(import_recorder, str(tmp_path), output.package_path)

        assert result.success is True
        assert result.imported["notebook"] == 1
        assert result.imported["credential"] == 1
        assert result.imported["model"] == 1
        assert result.imported["default_models"] == 1
        assert result.warnings == []

        cred_params = _params_of(import_recorder, "CREATE credential:c1 SET")
        assert enc.decrypt_value(cred_params["p0_api_key"]) == "sk-secret-1234"


class TestImport:
    @pytest.mark.asyncio
    async def test_full_import_creates_records_files_and_edges(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        content = b"imported pdf"
        package = tmp_path / "pkg.zip"
        _build_package(
            package,
            _package_rows(),
            {"files/s1/report.pdf": content},
        )
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(uploads), package)

        assert output.success is True
        assert output.imported["notebook"] == 1
        assert output.imported["source"] == 1
        assert output.imported["source_embedding"] == 2
        assert output.imported["reference"] == 1
        assert output.imported["artifact"] == 1
        assert output.imported["source_group_member"] == 1
        assert output.imported["transformation"] == 1
        assert output.warnings == []

        sql_text = "\n".join(sql for sql, _ in recorder.writes)
        assert "CREATE notebook:n1 SET" in sql_text
        assert "CREATE source:s1 SET" in sql_text
        assert "->reference->" in sql_text
        assert f"RELATE {SOURCE_ID}->reference->{NOTEBOOK_ID};" in sql_text

        # The source-env file_path must not be written; asset keeps url only.
        source_params = _params_of(recorder, "CREATE source:s1 SET")
        assert source_params["p0_asset"] == {"url": "https://example.com/report.pdf"}
        assert "p0_full_text" not in source_params  # absent in package row

        # Embeddings restored with the package's vectors.
        emb_params = _params_of(recorder, "CREATE source_embedding:e1 SET")
        assert emb_params["p0_source"].id == "s1"
        assert emb_params["p0_embedding"] == [0.1, 0.2, 0.3]
        insight_params = _params_of(recorder, "CREATE source_insight:si1 SET")
        assert insight_params["p0_embedding"] == [0.1, 0.2, 0.3]
        note_params = _params_of(recorder, "CREATE note:note1 SET")
        assert note_params["p0_embedding"] == [0.4, 0.5, 0.6]

        # File extracted into UPLOADS_FOLDER and asset updated with new path.
        update = [
            p or {}
            for sql, p in recorder.writes
            if sql.startswith("UPDATE $id SET asset")
        ][0]
        new_path = update["asset"]["file_path"]
        assert new_path.startswith(str(uploads))
        assert os.path.isfile(new_path)
        with open(new_path, "rb") as f:
            assert f.read() == content
        assert update["asset"]["url"] == "https://example.com/report.pdf"

        # Uploaded package is cleaned up after a successful import.
        assert not package.exists()

    @pytest.mark.asyncio
    async def test_import_never_submits_embed_commands(self, tmp_path):
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {})
        recorder = TransferRecorder(models=["model:m1"])

        with patch(
            "commands.data_transfer_commands.submit_command",
            create=True,
            new=MagicMock(),
        ) as submit:
            await _run_import(recorder, str(tmp_path / "uploads"), package)

        submit.assert_not_called()

    @pytest.mark.asyncio
    async def test_import_package_with_missing_table_members(self, tmp_path):
        rows = _package_rows()
        # A minimal package: no views/groups/edges/insights at all. The
        # annotation member rides along because its source is present.
        for missing in (
            "source_view",
            "source_group",
            "source_insight",
            "note",
            "reference",
            "artifact",
            "source_group_member",
            "source_embedding",
            "transformation",
        ):
            rows.pop(missing)
        package = tmp_path / "pkg.zip"
        _build_package(package, rows, {})
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.imported == {
            "notebook": 1,
            "source": 1,
            "source_annotation": 1,
        }
        assert output.skipped.get("source") == 0
        assert output.warnings == []

    @pytest.mark.asyncio
    async def test_second_import_of_same_package_writes_nothing(self, tmp_path):
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {"files/s1/report.pdf": b"pdf bytes"})
        recorder = TransferRecorder(
            existing_ids=_all_existing(),
            existing_pairs={
                "reference": {(SOURCE_ID, NOTEBOOK_ID)},
                "artifact": {(NOTE_ID, NOTEBOOK_ID)},
                "source_group_member": {(SOURCE_ID, GROUP_ID)},
            },
            models=["model:m1"],
        )

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.imported == {}
        assert output.skipped["source"] == 1
        assert output.skipped["notebook"] == 1
        assert output.skipped["source_embedding"] == 2
        assert output.skipped["reference"] == 1
        assert recorder.writes == []
        assert not (tmp_path / "uploads" / "report.pdf").exists()
        assert not package.exists()

    @pytest.mark.asyncio
    async def test_import_rewrites_file_path_with_conflict_suffix(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"existing file")
        package = tmp_path / "pkg.zip"
        _build_package(
            package, _package_rows(), {"files/s1/report.pdf": b"imported pdf"}
        )
        recorder = TransferRecorder(models=["model:m1"])

        await _run_import(recorder, str(uploads), package)

        update = [
            p or {}
            for sql, p in recorder.writes
            if sql.startswith("UPDATE $id SET asset")
        ][0]
        new_path = update["asset"]["file_path"]
        assert new_path.endswith("report (1).pdf")
        with open(new_path, "rb") as f:
            assert f.read() == b"imported pdf"
        # The pre-existing file was left untouched.
        assert (uploads / "report.pdf").read_bytes() == b"existing file"

    @pytest.mark.asyncio
    async def test_import_sha_mismatch_deletes_file_and_warns(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "pkg.zip"
        _build_package(
            package,
            _package_rows(),
            {"files/s1/report.pdf": b"tampered"},
            manifest_overrides={
                "files": {"files/s1/report.pdf": {"sha256": "0" * 64, "size": 8}}
            },
        )
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(uploads), package)

        assert output.imported["source"] == 1
        assert any("sha256 mismatch" in w for w in output.warnings)
        assert not list(uploads.iterdir())
        assert not [
            sql for sql, _ in recorder.writes if sql.startswith("UPDATE $id SET asset")
        ]

    @pytest.mark.asyncio
    async def test_import_creates_only_missing_edges(self, tmp_path):
        rows = _package_rows()
        rows["reference"] = [
            {"in": SOURCE_ID, "out": NOTEBOOK_ID},
            {"in": SOURCE_ID, "out": "notebook:n2"},
        ]
        rows["notebook"].append({"id": "notebook:n2", "name": "Two"})
        package = tmp_path / "pkg.zip"
        _build_package(package, rows, {})
        recorder = TransferRecorder(
            existing_pairs={"reference": {(SOURCE_ID, NOTEBOOK_ID)}},
            models=["model:m1"],
        )

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.imported["reference"] == 1
        ref_relates = [
            sql
            for sql, _ in recorder.writes
            if sql.startswith("RELATE") and "->reference->" in sql
        ]
        assert ref_relates == [f"RELATE {SOURCE_ID}->reference->notebook:n2;"]

    @pytest.mark.asyncio
    async def test_import_dangling_edge_counted_skipped_and_warned(self, tmp_path):
        rows = _package_rows()
        rows["source_group_member"] = [
            {"in": SOURCE_ID, "out": GROUP_ID},
            {"in": "source:ghost", "out": GROUP_ID},
        ]
        package = tmp_path / "pkg.zip"
        _build_package(package, rows, {})
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.imported["source_group_member"] == 1
        # The dangling edge must surface in both the count and the warnings,
        # not vanish silently between the precheck estimate and the writes.
        assert output.skipped["source_group_member"] == 1
        assert any("source:ghost" in w for w in output.warnings)
        actual_import = sum(output.imported.values())
        last_state = [
            d for t, d in recorder.states if t.startswith("data_transfer_state:import")
        ][-1]
        assert last_state["progress"]["message"] == (
            f"Import complete: {actual_import} imported, {sum(output.skipped.values())} skipped"
        )

    @pytest.mark.asyncio
    async def test_final_state_written_with_field_wholesale_set(self, tmp_path):
        # Nested result dicts must be assigned via SET (wholesale), not
        # repo_upsert's MERGE, whose deep merge would keep the previous run's
        # counts inside a fresh empty result.
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {})
        recorder = TransferRecorder(
            existing_ids=_all_existing(),
            existing_pairs={
                "reference": {(SOURCE_ID, NOTEBOOK_ID)},
                "artifact": {(NOTE_ID, NOTEBOOK_ID)},
                "source_group_member": {(SOURCE_ID, GROUP_ID)},
            },
            models=["model:m1"],
        )

        await _run_import(recorder, str(tmp_path / "uploads"), package)

        final_sql, final_params = [
            (sql, p)
            for sql, p in recorder.queries
            if sql.startswith("UPSERT $target SET") and p and "result" in p
        ][0]
        assert "result = $result" in final_sql
        assert "MERGE" not in final_sql
        # A zero-write rerun must persist imported as the empty dict itself.
        assert final_params["result"]["imported"] == {}

    @pytest.mark.asyncio
    async def test_import_embedding_model_and_dimension_warnings(self, tmp_path):
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {})
        recorder = TransferRecorder(models=["model:missing"], embedding_lengths=[7, 7])

        other_defaults = SimpleNamespace(default_embedding_model="model:other")
        with (
            patch.multiple(
                "commands.data_transfer_commands",
                repo_query=recorder,
                UPLOADS_FOLDER=str(tmp_path / "uploads"),
            ),
            patch.object(
                dtc.DefaultModels,
                "get_instance",
                new=AsyncMock(return_value=other_defaults),
            ),
            patch(
                "commands.data_transfer_commands.ensure_default_views",
                new=AsyncMock(return_value=None),
            ),
        ):
            output = await import_data_command(
                ImportDataInput(package_path=str(package))
            )

        joined = "\n".join(output.warnings)
        assert "model:emb" in joined and "model:other" in joined
        assert "dimension" in joined
        # model:m1 is the package's transformation model, absent from the env.
        assert "model:m1" in joined

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"member_extra": {"../evil.txt": b"x"}},
            {"format_version": 99},
            {"manifest_overrides": None, "skip_manifest": True},
        ],
    )
    async def test_import_rejects_bad_packages_before_any_write(self, tmp_path, kwargs):
        package = tmp_path / "pkg.zip"
        skip_manifest = kwargs.pop("skip_manifest", False)
        overrides = kwargs.pop("manifest_overrides", None)
        rows = _package_rows()
        with zipfile.ZipFile(package, "w") as zf:
            for table, table_rows in rows.items():
                with zf.open(f"data/{table}.ndjson", "w") as member:
                    for row in table_rows:
                        member.write((json.dumps(row, default=str) + "\n").encode())
            for name, content in kwargs.pop("member_extra", {}).items():
                zf.writestr(name, content)
            if not skip_manifest:
                manifest = {
                    "format_version": kwargs.pop("format_version", 1),
                    "embedding": {"model_id": "model:emb", "dominant_dimension": 3},
                    "counts": {},
                    "files": {},
                }
                manifest.update(overrides or {})
                zf.writestr("manifest.json", json.dumps(manifest))
        assert not kwargs  # test params must all be consumed

        recorder = TransferRecorder(models=["model:m1"])

        with pytest.raises(ValueError):
            await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert recorder.writes == []
        # No precheck reads ran: validation fails before any data query; only
        # the best-effort transfer-state upserts are allowed through.
        assert all(sql.startswith("UPSERT $target SET") for sql, _ in recorder.queries)
        assert recorder.state_stages("import")[-1] == "failed"
        assert not package.exists()

    @pytest.mark.asyncio
    async def test_import_legacy_package_with_refers_to_member_still_imports(
        self, tmp_path
    ):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "v5_with_refers_to.zip"
        # Second line is deliberately corrupt: a retired member file must not
        # even be opened, so it cannot fail the import.
        member = b'{"in": "chat_session:c1", "out": "notebook:n1"}\n{"in": broken\n'
        _build_package(
            package,
            _package_rows(),
            {},
            format_version=5,
            member_extra={"data/refers_to.ndjson": member},
        )

        recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(recorder, str(uploads), package)
        assert result.success is True
        assert result.imported["source"] == 1
        assert "refers_to" not in result.imported
        assert "refers_to" not in result.skipped
        assert result.warnings == []
        assert not [sql for sql, _ in recorder.writes if "refers_to" in sql]
        assert not package.exists()

    @pytest.mark.asyncio
    async def test_import_rejects_unknown_data_table_member(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "unknown_table.zip"
        _build_package(
            package,
            _package_rows(),
            {},
            member_extra={"data/not_a_table.ndjson": b'{"id": "not_a_table:x"}\n'},
        )

        recorder = TransferRecorder(models=["model:m1"])
        with pytest.raises(ValueError, match="Unknown data table"):
            await _run_import(recorder, str(uploads), package)
        assert recorder.writes == []


class TestConfigTables:
    @pytest.mark.asyncio
    async def test_import_merges_config_tables(self, tmp_path):
        rows = _package_rows()
        rows["content_settings"] = [
            {
                "id": "open_notebook:content_settings",
                "default_content_processing_engine_doc": "docling",
                "chunk_size": 800,
                "chunk_overlap": 100,
                "usage_tracking_enabled": True,
                "secret_field": "dropped",
            }
        ]
        rows["default_prompts"] = [
            {
                "id": "open_notebook:default_prompts",
                "transformation_instructions": "Custom prompt test",
            }
        ]
        package = tmp_path / "pkg.zip"
        _build_package(package, rows, {})
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert output.imported["content_settings"] == 1
        assert output.imported["default_prompts"] == 1

        cs_sql, cs_params = [
            (sql, p)
            for sql, p in recorder.writes
            if sql.startswith("UPSERT open_notebook:content_settings MERGE")
        ][0]
        assert cs_sql.endswith("MERGE $data;")
        assert cs_params is not None
        assert cs_params["data"]["chunk_size"] == 800
        assert cs_params["data"]["usage_tracking_enabled"] is True
        assert "secret_field" not in cs_params["data"]
        assert any(
            "secret_field" in w and "content_settings" in w for w in output.warnings
        )
        dp_params = _params_of(recorder, "UPSERT open_notebook:default_prompts MERGE")
        assert dp_params["data"]["transformation_instructions"] == "Custom prompt test"

    @pytest.mark.asyncio
    async def test_import_legacy_package_without_config_members(self, tmp_path):
        # _package_rows() carries no config members: an older package format.
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {})
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert "content_settings" not in output.imported
        assert "default_prompts" not in output.imported
        assert output.warnings == []
        assert not [sql for sql, _ in recorder.writes if "MERGE" in sql]


class TestTransformationTitleDedup:
    @pytest.mark.asyncio
    async def test_same_title_skipped_and_prompt_conflict_warns(self, tmp_path):
        rows = _package_rows()
        rows["transformation"] = [
            {
                "id": TRANSFORMATION_ID,
                "name": "Sum",
                "title": "Sum",
                "description": "d",
                "prompt": "p",
                "apply_default": False,
                "model_id": "model:m1",
            },
            {
                "id": "transformation:t2",
                "name": "SumV2",
                "title": "Sum",
                "description": "d",
                "prompt": "p v2",
                "apply_default": False,
                "model_id": "model:m1",
            },
            {
                "id": "transformation:t3",
                "name": "New",
                "title": "New",
                "description": "d",
                "prompt": "p3",
                "apply_default": False,
                "model_id": "model:m1",
            },
        ]
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "pkg.zip"
        _build_package(package, rows, {})
        # Migration 5 seeds the local defaults; a package carrying the same
        # titles must not duplicate the insight-type dropdown entries.
        recorder = TransferRecorder(
            models=["model:m1"],
            existing_transformation_titles={"Sum": "p"},
        )

        output = await _run_import(recorder, str(uploads), package)

        created = [sql for sql, _ in recorder.writes if "CREATE transformation:" in sql]
        assert len(created) == 1
        assert "CREATE transformation:t3 SET" in created[0]
        assert output.warnings == [
            "Transformation 'Sum' exists with a different prompt; "
            "kept the local version"
        ]
        assert output.imported["transformation"] == 1
        # Both same-title rows (silent + conflicting) count as skipped.
        assert output.skipped["transformation"] == 3


def _params_of(recorder: TransferRecorder, prefix: str) -> Dict[str, Any]:
    for sql, params in recorder.writes:
        if prefix in sql:
            return params or {}
    raise AssertionError(f"No write matching {prefix!r}")


def _model_package_rows() -> Dict[str, List[Dict[str, Any]]]:
    """v2 model-configuration members; api_key is stored in plain text."""
    return {
        "credential": [
            {
                "id": CREDENTIAL_ID,
                "name": "Imported",
                "provider": "vertex",
                "modalities": ["language"],
                "api_key": "sk-package-key-99",
                "config": {"num_ctx": 4096},
            }
        ],
        "model": [
            {
                "id": MODEL_ID,
                "name": "Gemini",
                "provider": "vertex",
                "type": "language",
                "credential": CREDENTIAL_ID,
                "price_input_per_m": 1.25,
                "price_output_per_m": 5.0,
                "price_source": "litellm",
                "price_matched_key": "gemini",
                "price_fetched_at": "2026-09-01T00:00:00+00:00",
            }
        ],
        "default_models": [
            {
                "id": "open_notebook:default_models",
                "default_chat_model": MODEL_ID,
                "default_transformation_model": None,
                "large_context_model": None,
                "default_text_to_speech_model": None,
                "default_speech_to_text_model": None,
                "default_embedding_model": "model:missing",
                "default_tools_model": None,
                "default_qa_model": None,
            }
        ],
    }


def _build_v2_package(path, rows, package_type="models"):
    _build_package(
        path,
        rows,
        {},
        format_version=2,
        manifest_overrides={
            "package_type": package_type,
            "embedding": {"model_id": None, "dominant_dimension": None},
        },
    )


class TestModelExport:
    @pytest.mark.asyncio
    async def test_models_scope_packages_only_model_config(
        self, tmp_path, encryption_key
    ):
        recorder = TransferRecorder()
        exports = str(tmp_path / "exports")

        output = await _run_export(
            recorder, exports, str(tmp_path), include_files=False, scope="models"
        )

        assert output.success is True
        filename = os.path.basename(output.package_path)
        assert filename.startswith("open_notebook_models_")

        with zipfile.ZipFile(output.package_path) as zf:
            names = zf.namelist()
            assert names == [
                "data/credential.ndjson",
                "data/model.ndjson",
                "data/default_models.ndjson",
                "manifest.json",
            ]
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["format_version"] == 6
            assert manifest["package_type"] == "models"
            assert manifest["counts"] == {
                "credential": 1,
                "model": 1,
                "default_models": 1,
            }
            assert "embedding" not in manifest
            assert "files" not in manifest

            cred_row = json.loads(
                zf.read("data/credential.ndjson").decode().splitlines()[0]
            )
            # D1: the package carries the decrypted key.
            assert cred_row["api_key"] == "sk-secret-1234"
            assert cred_row["config"] == {"num_ctx": 8192}
            assert cred_row["modalities"] == ["language", "embedding"]
            assert "decryption_error" not in cred_row

            model_row = json.loads(
                zf.read("data/model.ndjson").decode().splitlines()[0]
            )
            assert model_row["id"] == MODEL_ID
            assert model_row["credential"] == CREDENTIAL_ID

            dm_row = json.loads(
                zf.read("data/default_models.ndjson").decode().splitlines()[0]
            )
            assert dm_row["id"] == "open_notebook:default_models"
            assert dm_row["default_chat_model"] == MODEL_ID

        assert output.counts == {"credential": 1, "model": 1, "default_models": 1}

    @pytest.mark.asyncio
    async def test_full_export_with_models_has_all_members(
        self, tmp_path, encryption_key
    ):
        recorder = TransferRecorder()
        output = await _run_export(
            recorder, str(tmp_path / "exports"), str(tmp_path), include_models=True
        )

        with zipfile.ZipFile(output.package_path) as zf:
            names = zf.namelist()
            manifest = json.loads(zf.read("manifest.json"))
        assert manifest["package_type"] == "full"
        for table in (
            "notebook",
            "source",
            "source_embedding",
            *dtc.MODEL_CONFIG_TABLES,
        ):
            assert f"data/{table}.ndjson" in names
        assert manifest["counts"]["credential"] == 1
        assert manifest["counts"]["model"] == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "export_kwargs",
        [
            {"include_files": False, "scope": "models"},
            {"include_files": True, "include_models": True},
        ],
    )
    async def test_models_export_fails_fast_on_decrypt_error(
        self, tmp_path, encryption_key, export_kwargs
    ):
        recorder = TransferRecorder()
        exports = str(tmp_path / "exports")

        with patch(
            "commands.data_transfer_commands.decrypt_value",
            side_effect=ValueError("decryption failed: wrong key"),
        ):
            with pytest.raises(ValueError):
                await _run_export(recorder, exports, str(tmp_path), **export_kwargs)

        assert recorder.state_stages("export")[-1] == "failed"
        # No package (not even a half-written tmp zip) survives the failure.
        assert os.listdir(exports) == []

    @pytest.mark.asyncio
    async def test_models_export_includes_model_without_credential(
        self, tmp_path, encryption_key
    ):
        tables = _default_rows()
        tables["model"] = tables["model"] + [
            {
                "id": "model:m2",
                "name": "Local Fallback",
                "provider": "ollama",
                "type": "language",
                "credential": None,
                "price_input_per_m": None,
                "price_output_per_m": None,
                "price_source": None,
                "price_matched_key": None,
                "price_fetched_at": None,
            }
        ]
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(
            recorder,
            str(tmp_path / "exports"),
            str(tmp_path),
            include_files=False,
            scope="models",
        )

        assert output.success is True
        with zipfile.ZipFile(output.package_path) as zf:
            model_rows = [
                json.loads(line)
                for line in zf.read("data/model.ndjson").decode().splitlines()
            ]
        assert [r["id"] for r in model_rows] == [MODEL_ID, "model:m2"]
        assert model_rows[1]["credential"] is None


class TestModelImport:
    @pytest.mark.asyncio
    async def test_import_model_package_creates_and_reencrypts(
        self, tmp_path, encryption_key
    ):
        package = tmp_path / "models.zip"
        _build_v2_package(package, _model_package_rows())
        recorder = TransferRecorder(tables={"credential": [], "model": []})

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported == {
            "credential": 1,
            "model": 1,
            "default_models": 1,
        }

        cred_params = _params_of(recorder, "CREATE credential:c1 SET")
        import open_notebook.utils.encryption as enc

        assert enc.decrypt_value(cred_params["p0_api_key"]) == "sk-package-key-99"
        assert cred_params["p0_config"] == {"num_ctx": 4096}
        assert cred_params["p0_name"] == "Imported"

        model_params = _params_of(recorder, f"CREATE {MODEL_ID} SET")
        assert model_params["p0_credential"].id == "c1"
        assert model_params["p0_name"] == "Gemini"

        merge_sql, merge_params = [
            (sql, p)
            for sql, p in recorder.writes
            if "MERGE" in sql and "default_models" in sql
        ][0]
        assert merge_params is not None
        assert merge_sql == "UPSERT open_notebook:default_models MERGE $data;"
        assert str(merge_params["data"]["default_chat_model"]) == MODEL_ID
        # Dangling pointer cleared to an explicit None.
        assert merge_params["data"]["default_embedding_model"] is None
        assert output.warning_codes[0].code == "defaultModelTargetMissing"
        assert output.warning_codes[0].params["model"] == "model:missing"

    @pytest.mark.asyncio
    async def test_import_same_fingerprint_skips_silently(
        self, tmp_path, encryption_key
    ):
        import open_notebook.utils.encryption as enc

        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        local_cred = dict(rows["credential"][0])
        local_cred["api_key"] = enc.encrypt_value("sk-package-key-99")
        recorder = TransferRecorder(
            tables={"credential": [local_cred], "model": [dict(rows["model"][0])]}
        )

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.imported == {"default_models": 1}
        assert output.skipped["credential"] == 1
        assert output.skipped["model"] == 1
        # Only the dangling default-model pointer warns.
        assert output.warnings == [
            "Default model model:missing from the package was not imported; "
            "the default_embedding_model assignment was cleared"
        ]
        assert not [sql for sql, _ in recorder.writes if sql.startswith("CREATE")]

    @pytest.mark.asyncio
    async def test_import_conflict_without_decision_skips(
        self, tmp_path, encryption_key
    ):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        local_cred = {
            "id": CREDENTIAL_ID,
            "name": "Local",
            "provider": "openai",
            "modalities": ["language"],
            "api_key": "different-local-key",
        }
        local_model = {
            "id": MODEL_ID,
            "name": "GPT",
            "provider": "openai",
            "type": "language",
        }
        recorder = TransferRecorder(
            tables={"credential": [local_cred], "model": [local_model]}
        )

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.imported == {"default_models": 1}
        assert output.skipped["credential"] == 1
        assert output.skipped["model"] == 1
        assert not [
            sql for sql, _ in recorder.writes if sql.startswith(("CREATE", "UPDATE"))
        ]

    @pytest.mark.asyncio
    async def test_import_conflict_with_explicit_skip_keeps_local(
        self, tmp_path, encryption_key
    ):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        local_cred = {
            "id": CREDENTIAL_ID,
            "name": "Local",
            "provider": "openai",
            "modalities": ["language"],
            "api_key": "different-local-key",
        }
        local_model = {
            "id": MODEL_ID,
            "name": "GPT",
            "provider": "openai",
            "type": "language",
        }
        recorder = TransferRecorder(
            tables={"credential": [local_cred], "model": [local_model]}
        )

        output = await _run_import(
            recorder,
            str(tmp_path),
            package,
            model_decisions=[
                {"kind": "credential", "id": CREDENTIAL_ID, "action": "skip"},
                {"kind": "model", "id": MODEL_ID, "action": "skip"},
            ],
        )

        assert output.imported == {"default_models": 1}
        assert output.skipped["credential"] == 1
        assert output.skipped["model"] == 1
        assert not [
            sql for sql, _ in recorder.writes if sql.startswith(("CREATE", "UPDATE"))
        ]

    @pytest.mark.asyncio
    async def test_import_overwrite_credential_updates_only_secret_fields(
        self, tmp_path, encryption_key
    ):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        local_cred = {
            "id": CREDENTIAL_ID,
            "name": "Local",
            "provider": "openai",
            "modalities": ["language"],
            "api_key": "different-local-key",
        }
        recorder = TransferRecorder(tables={"credential": [local_cred], "model": []})

        output = await _run_import(
            recorder,
            str(tmp_path),
            package,
            model_decisions=[
                {"kind": "credential", "id": CREDENTIAL_ID, "action": "overwrite"}
            ],
        )

        assert output.imported["credential"] == 1
        update_sql, update_params = [
            (sql, p) for sql, p in recorder.writes if sql.startswith("UPDATE $id SET")
        ][0]
        assert update_params is not None
        assert update_sql == (
            "UPDATE $id SET api_key = $api_key, config = $config, "
            "modalities = $modalities, updated = $updated;"
        )
        import open_notebook.utils.encryption as enc

        assert enc.decrypt_value(update_params["api_key"]) == "sk-package-key-99"
        assert update_params["config"] == {"num_ctx": 4096}
        assert update_params["modalities"] == ["language"]
        # name/provider stay local.
        assert update_params.get("name") is None
        assert update_params.get("provider") is None

    @pytest.mark.asyncio
    async def test_import_overwrite_model_updates_all_business_fields(
        self, tmp_path, encryption_key
    ):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        local_model = {
            "id": MODEL_ID,
            "name": "GPT",
            "provider": "openai",
            "type": "language",
            "credential": None,
            "price_input_per_m": None,
            "price_output_per_m": None,
            "price_source": None,
            "price_matched_key": None,
            "price_fetched_at": None,
        }
        recorder = TransferRecorder(tables={"credential": [], "model": [local_model]})

        output = await _run_import(
            recorder,
            str(tmp_path),
            package,
            model_decisions=[{"kind": "model", "id": MODEL_ID, "action": "overwrite"}],
        )

        assert output.imported["model"] == 1
        update_sql, update_params = [
            (sql, p) for sql, p in recorder.writes if sql.startswith("UPDATE $id SET")
        ][0]
        assert update_params is not None
        for field in dtc.MODEL_OVERWRITE_FIELDS:
            assert f"{field} = ${field}" in update_sql
        assert update_params["name"] == "Gemini"
        assert update_params["provider"] == "vertex"
        assert update_params["credential"].id == "c1"
        assert update_params["price_source"] == "litellm"
        assert "updated = $updated" in update_sql

    @pytest.mark.asyncio
    async def test_import_decision_outside_package_fails_before_writes(
        self, tmp_path, encryption_key
    ):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        recorder = TransferRecorder(tables={"credential": [], "model": []})

        with pytest.raises(ValueError, match="outside the package"):
            await _run_import(
                recorder,
                str(tmp_path),
                package,
                model_decisions=[
                    {"kind": "model", "id": "model:ghost", "action": "skip"}
                ],
            )
        assert recorder.writes == []
        assert recorder.state_stages("import")[-1] == "failed"

    @pytest.mark.asyncio
    async def test_import_duplicate_decision_fails(self, tmp_path, encryption_key):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        recorder = TransferRecorder(tables={"credential": [], "model": []})

        with pytest.raises(ValueError, match="Duplicate model decision"):
            await _run_import(
                recorder,
                str(tmp_path),
                package,
                model_decisions=[
                    {"kind": "model", "id": MODEL_ID, "action": "skip"},
                    {"kind": "model", "id": MODEL_ID, "action": "overwrite"},
                ],
            )
        assert recorder.writes == []

    @pytest.mark.asyncio
    async def test_import_with_keys_requires_encryption_key(
        self, tmp_path, no_encryption_key
    ):
        rows = _model_package_rows()
        package = tmp_path / "models.zip"
        _build_v2_package(package, rows)
        recorder = TransferRecorder(tables={"credential": [], "model": []})

        with pytest.raises(ValueError, match="OPEN_NOTEBOOK_ENCRYPTION_KEY"):
            await _run_import(recorder, str(tmp_path), package)

        assert recorder.writes == []
        assert recorder.state_stages("import")[-1] == "failed"

    @pytest.mark.asyncio
    async def test_import_v1_package_ignores_model_config_stage(self, tmp_path):
        # A v1 data package without model members: the model_config stage is a
        # no-op and behavior stays identical to pre-v2 imports.
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {})
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported["notebook"] == 1
        assert "credential" not in output.imported
        assert not [sql for sql, _ in recorder.writes if "default_models" in sql]


class TestValidatePackageVersions:
    def test_rejects_v1_package_with_model_members(self, tmp_path):
        package = tmp_path / "v1_with_models.zip"
        with zipfile.ZipFile(package, "w") as zf:
            zf.writestr("data/credential.ndjson", '{"id": "credential:c1"}\n')
            zf.writestr(
                "manifest.json",
                json.dumps({"format_version": 1, "counts": {}}),
            )
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError, match="format_version 2"):
                dtc._validate_package(zf)

    def test_rejects_models_package_with_data_tables(self, tmp_path):
        package = tmp_path / "models_mixed.zip"
        with zipfile.ZipFile(package, "w") as zf:
            zf.writestr("data/notebook.ndjson", '{"id": "notebook:n1"}\n')
            zf.writestr("data/credential.ndjson", '{"id": "credential:c1"}\n')
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {"format_version": 2, "package_type": "models", "counts": {}}
                ),
            )
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError, match="non-model tables"):
                dtc._validate_package(zf)


# --- project_env transfer (format v3, ADR-015) ---

ENV_ID = "project_env:e1"
RUN_OLD_ID = "project_env_verification:r_old"
RUN_NEW_ID = "project_env_verification:r_new"


def _project_env_rows(status: str = "needs_review") -> List[Dict[str, Any]]:
    return [
        {
            "id": ENV_ID,
            "name": "电商平台重构",
            "background": "系统采用 Redis 7.0 缓存。",
            "period_start": "2025.01",
            "period_end": "2025.08",
            "source_type": "real",
            "keywords": ["微服务"],
            "tech_background": "Spring Boot 3.2。",
            "tuning_process": None,
            "problems_solutions": None,
            "my_role": "架构师",
            "scale": "团队 20 人",
            "generic_paragraph": "通用段落 ____。",
            "status": status,
            "draft_content": None,
            "verified_snapshot": {"name": "电商平台重构", "background": "快照背景"},
            "pending_claims": [
                {"point_id": "p1", "quote": "系统采用 Redis 9.9 缓存。"}
            ],
            "time_adjusted": None,
            "ai_assisted": None,
            "materials": None,
            "materials_selection": None,
            # runtime/fencing state must never enter a package:
            "verification_token": "tok-local-1",
            "active_job_id": "command:job1",
            "verification_progress": {"stage": "verifying", "percent": 55},
            "created": datetime(2026, 9, 1, tzinfo=timezone.utc),
            "updated": datetime(2026, 9, 2, tzinfo=timezone.utc),
        }
    ]


def _project_env_run_rows() -> List[Dict[str, Any]]:
    """Two completed runs for the same env: only the newer one may export."""
    common = {
        "id": RUN_OLD_ID,
        "project_env": ENV_ID,
        "token": "tok-old-run",
        "mode": "material",
        "status": "completed",
        "degraded": {"single_model": True},
        "llm_calls": 12,
        "summary": {"total": 3, "passed": 2, "failed": 0, "manual": 1},
        "points": [{"point_id": "p1", "quote": "旧", "state": "manual_review"}],
        "time_warnings": [],
        "created": datetime(2026, 9, 1, tzinfo=timezone.utc),
        "updated": datetime(2026, 9, 1, tzinfo=timezone.utc),
    }
    newer = {
        **common,
        "id": RUN_NEW_ID,
        "llm_calls": 20,
        "summary": {"total": 3, "passed": 3, "failed": 0, "manual": 0},
        "created": datetime(2026, 9, 5, tzinfo=timezone.utc),
        "updated": datetime(2026, 9, 5, tzinfo=timezone.utc),
    }
    return [common, newer]


class TestProjectEnvExport:
    @pytest.mark.asyncio
    async def test_full_export_includes_project_env_and_latest_run_only(self, tmp_path):
        tables = _default_rows()
        tables["project_env"] = _project_env_rows()
        tables["project_env_verification"] = _project_env_run_rows()
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        assert output.success is True
        assert output.counts["project_env"] == 1
        assert output.counts["project_env_verification"] == 1

        with zipfile.ZipFile(output.package_path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["format_version"] == 6
            assert manifest["counts"]["project_env"] == 1
            assert manifest["counts"]["project_env_verification"] == 1

            env_lines = [
                json.loads(line)
                for line in zf.read("data/project_env.ndjson").decode().splitlines()
            ]
            assert [row["id"] for row in env_lines] == [ENV_ID]

            run_lines = [
                json.loads(line)
                for line in zf.read("data/project_env_verification.ndjson")
                .decode()
                .splitlines()
            ]
            # only the newest run of the env enters the package
            assert [row["id"] for row in run_lines] == [RUN_NEW_ID]

    @pytest.mark.asyncio
    async def test_exported_project_env_rows_drop_runtime_state(self, tmp_path):
        tables = _default_rows()
        tables["project_env"] = _project_env_rows()
        tables["project_env_verification"] = _project_env_run_rows()
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        with zipfile.ZipFile(output.package_path) as zf:
            env_row = json.loads(
                zf.read("data/project_env.ndjson").decode().splitlines()[0]
            )
            run_row = json.loads(
                zf.read("data/project_env_verification.ndjson").decode().splitlines()[0]
            )

        # fencing/runtime state stays local; the run's token is history too
        for forbidden in (
            "verification_token",
            "active_job_id",
            "verification_progress",
        ):
            assert forbidden not in env_row
        assert "token" not in run_row
        assert env_row["generic_paragraph"] == "通用段落 ____。"
        assert env_row["status"] == "needs_review"
        assert run_row["project_env"] == ENV_ID

    @pytest.mark.asyncio
    async def test_topic_and_models_scope_exports_carry_no_project_env(
        self, tmp_path, encryption_key
    ):
        tables = _default_rows()
        tables["project_env"] = _project_env_rows()
        tables["project_env_verification"] = _project_env_run_rows()

        nb_output = await _run_export(
            TransferRecorder(tables=tables),
            str(tmp_path / "exports_nb"),
            str(tmp_path),
            scope="notebooks",
            notebook_ids=[NOTEBOOK_ID],
        )
        with zipfile.ZipFile(nb_output.package_path) as zf:
            names = zf.namelist()
        assert "data/project_env.ndjson" not in names
        assert "data/project_env_verification.ndjson" not in names

        models_output = await _run_export(
            TransferRecorder(tables=tables),
            str(tmp_path / "exports_models"),
            str(tmp_path),
            scope="models",
        )
        with zipfile.ZipFile(models_output.package_path) as zf:
            names = zf.namelist()
        assert "data/project_env.ndjson" not in names
        assert "data/project_env_verification.ndjson" not in names


class TestProjectEnvImport:
    def _package(
        self,
        path,
        env_rows: List[Dict[str, Any]],
        run_rows: List[Dict[str, Any]],
        format_version: int = 3,
    ) -> None:
        rows: Dict[str, List[Dict[str, Any]]] = {}
        if env_rows:
            rows["project_env"] = env_rows
        if run_rows:
            rows["project_env_verification"] = run_rows
        _build_package(path, rows, {}, format_version=format_version)

    @staticmethod
    def _packaged_env(status: str = "needs_review") -> Dict[str, Any]:
        row = _project_env_rows(status)[0]
        row.pop("verification_token")
        row.pop("active_job_id")
        row.pop("verification_progress")
        row["created"] = "2026-09-01T00:00:00+00:00"
        row["updated"] = "2026-09-02T00:00:00+00:00"
        return row

    @staticmethod
    def _packaged_run(run_id: str, env_ref: str = ENV_ID) -> Dict[str, Any]:
        run = dict(_project_env_run_rows()[0])
        run["id"] = run_id
        run["project_env"] = env_ref
        run["created"] = "2026-09-01T00:00:00+00:00"
        run["updated"] = "2026-09-01T00:00:00+00:00"
        # a real v3 package never carries the fencing token (export whitelists
        # it out); mirror that so the import happy path stays warning-free
        run.pop("token", None)
        return run

    @pytest.mark.asyncio
    async def test_import_creates_env_and_run_without_runtime_state(self, tmp_path):
        package = tmp_path / "pkg.zip"
        self._package(package, [self._packaged_env()], [self._packaged_run(RUN_NEW_ID)])
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported["project_env"] == 1
        assert output.imported["project_env_verification"] == 1
        assert output.warnings == []

        env_params = _params_of(recorder, f"CREATE {ENV_ID} SET")
        assert env_params["p0_status"] == "needs_review"
        assert env_params["p0_generic_paragraph"] == "通用段落 ____。"
        assert env_params["p0_pending_claims"] == [
            {"point_id": "p1", "quote": "系统采用 Redis 9.9 缓存。"}
        ]
        # fencing/runtime fields are not writable on import
        for forbidden in (
            "verification_token",
            "active_job_id",
            "verification_progress",
        ):
            assert not any(k.startswith(f"p0_{forbidden}") for k in env_params)

        run_params = _params_of(recorder, f"CREATE {RUN_NEW_ID} SET")
        assert run_params["p0_project_env"].id == "e1"  # remapped to RecordID

    @pytest.mark.asyncio
    async def test_import_pending_status_remaps_to_failed_with_progress_hint(
        self, tmp_path
    ):
        for status in ("pending", "material_pending"):
            package = tmp_path / f"pkg_{status}.zip"
            self._package(
                package,
                [self._packaged_env(status)],
                [self._packaged_run(RUN_NEW_ID)],
            )
            recorder = TransferRecorder(models=["model:m1"])

            output = await _run_import(recorder, str(tmp_path), package)

            assert output.success is True
            env_params = _params_of(recorder, f"CREATE {ENV_ID} SET")
            assert env_params["p0_status"] == "failed"
            progress = env_params["p0_verification_progress"]
            assert progress["stage"] == "done"
            assert progress["percent"] == 100
            assert progress["error"] == "导入时验证未完成，请重新验证"

    @pytest.mark.asyncio
    async def test_import_duplicate_env_name_warns_but_imports(self, tmp_path):
        package = tmp_path / "pkg.zip"
        self._package(package, [self._packaged_env()], [self._packaged_run(RUN_NEW_ID)])
        local_rows = _project_env_rows()
        local_rows[0]["id"] = "project_env:local1"  # same name, different id
        recorder = TransferRecorder(
            tables={"project_env": local_rows}, models=["model:m1"]
        )

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported["project_env"] == 1
        codes = [w.code for w in output.warning_codes]
        assert "projectEnvNameDuplicate" in codes
        assert any("already exists under a different id" in w for w in output.warnings)
        assert _params_of(recorder, f"CREATE {ENV_ID} SET")  # imported anyway

    @pytest.mark.asyncio
    async def test_import_orphan_run_skips_with_warning(self, tmp_path):
        package = tmp_path / "pkg.zip"
        self._package(
            package,
            [self._packaged_env()],
            [self._packaged_run(RUN_NEW_ID, env_ref="project_env:gone")],
        )
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported.get("project_env_verification", 0) == 0
        assert output.skipped["project_env_verification"] == 1
        codes = [w.code for w in output.warning_codes]
        assert "projectEnvRunOrphan" in codes
        assert not [sql for sql, _ in recorder.writes if RUN_NEW_ID in sql]

    @pytest.mark.asyncio
    async def test_import_project_env_reentry_skips_everything(self, tmp_path):
        package = tmp_path / "pkg.zip"
        self._package(package, [self._packaged_env()], [self._packaged_run(RUN_NEW_ID)])
        recorder = TransferRecorder(
            existing_ids={
                "project_env": {ENV_ID},
                "project_env_verification": {RUN_NEW_ID},
            },
            models=["model:m1"],
        )

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported == {}
        assert output.skipped["project_env"] == 1
        assert output.skipped["project_env_verification"] == 1
        assert output.warnings == []
        assert not [
            sql for sql, _ in recorder.writes if sql.startswith("CREATE project_env")
        ]

    def test_rejects_v2_package_with_project_env_members(self, tmp_path):
        package = tmp_path / "v2_with_env.zip"
        with zipfile.ZipFile(package, "w") as zf:
            zf.writestr(
                "data/project_env.ndjson",
                json.dumps(self._packaged_env(), default=str) + "\n",
            )
            zf.writestr(
                "manifest.json",
                json.dumps({"format_version": 2, "counts": {}}),
            )
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError, match="format_version 3"):
                dtc._validate_package(zf)


class TestProjectEnvCreationTransfer:
    """创造模式字段（tech_cards / creation_draft / prd_*，迁移 43/44 配套）。"""

    @staticmethod
    def _creation_env_row(status: str = "verified") -> Dict[str, Any]:
        row = TestProjectEnvImport._packaged_env(status)
        row["tech_cards"] = {
            "items": [
                {
                    "name": "Redis",
                    "version": "7.0",
                    "kind": "cache",
                    "description": "缓存。",
                    "selected": True,
                    "round": 0,
                }
            ],
            "generated_at": "2026-10-01T00:00:00+00:00",
        }
        row["creation_draft"] = {
            "boxes": {"background": {"text": "背景。", "confirmed_at": "t1"}},
            "my_role": "架构师",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 1,
        }
        row["prd_content"] = "PRD 原文内容。"
        row["prd_filename"] = "prd.docx"
        return row

    @pytest.mark.asyncio
    async def test_export_includes_creation_fields(self, tmp_path):
        tables = _default_rows()
        tables["project_env"] = [
            {
                **self._creation_env_row(),
                "id": ENV_ID,
                "created": datetime(2026, 9, 1, tzinfo=timezone.utc),
                "updated": datetime(2026, 9, 2, tzinfo=timezone.utc),
            }
        ]
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        assert output.success is True
        with zipfile.ZipFile(output.package_path) as zf:
            env_row = json.loads(
                zf.read("data/project_env.ndjson").decode().splitlines()[0]
            )
        assert env_row["tech_cards"] == self._creation_env_row()["tech_cards"]
        assert env_row["creation_draft"] == self._creation_env_row()["creation_draft"]
        assert env_row["prd_content"] == "PRD 原文内容。"
        assert env_row["prd_filename"] == "prd.docx"

    @pytest.mark.asyncio
    async def test_import_round_trips_creation_fields_field_by_field(self, tmp_path):
        package = tmp_path / "pkg.zip"
        row = self._creation_env_row()
        _build_package(package, {"project_env": [row]}, {}, format_version=3)
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported["project_env"] == 1
        params = _params_of(recorder, f"CREATE {ENV_ID} SET")
        assert params["p0_tech_cards"] == row["tech_cards"]
        assert params["p0_creation_draft"] == row["creation_draft"]
        assert params["p0_prd_content"] == "PRD 原文内容。"
        assert params["p0_prd_filename"] == "prd.docx"

    @pytest.mark.asyncio
    async def test_import_creation_pending_keeps_status_for_resumption(self, tmp_path):
        """creation_pending 不转 failed：creation_draft 随包迁移，可断点续作。"""
        package = tmp_path / "pkg.zip"
        _build_package(
            package,
            {"project_env": [self._creation_env_row("creation_pending")]},
            {},
            format_version=3,
        )
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        params = _params_of(recorder, f"CREATE {ENV_ID} SET")
        assert params["p0_status"] == "creation_pending"
        assert params["p0_creation_draft"]["regen_rounds"] == 1
        # 未收口的素材流没有失败进度可写
        assert not any(k.startswith("p0_verification_progress") for k in params)

    @pytest.mark.asyncio
    async def test_import_legacy_row_without_creation_fields(self, tmp_path):
        """旧包（迁移 43/44 前导出，无新字段）照常导入。"""
        package = tmp_path / "pkg.zip"
        _build_package(
            package,
            {"project_env": [TestProjectEnvImport._packaged_env()]},
            {},
            format_version=3,
        )
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path), package)

        assert output.success is True
        assert output.imported["project_env"] == 1
        assert output.warnings == []
        params = _params_of(recorder, f"CREATE {ENV_ID} SET")
        assert not any(
            k.startswith(("p0_tech_cards", "p0_creation_draft")) for k in params
        )


# --- agent transfer (format v4) ---

AGENT_ID = "agent:ag1"
AGENT_ID_2 = "agent:ag2"


def _agent_rows() -> List[Dict[str, Any]]:
    """Rows as SELECT * returns them (model as RecordID, like a live DB)."""
    return [
        {
            "id": AGENT_ID,
            "name": "Essay Coach",
            "system_prompt": "You are an essay coach.",
            "description": "coaching persona",
            "model": RecordID("model", "m1"),
            "temperature": 0.7,
            "max_tokens": 2048,
            "enabled": True,
            "sort_order": 0,
            "created": datetime(2026, 10, 1, tzinfo=timezone.utc),
            "updated": datetime(2026, 10, 2, tzinfo=timezone.utc),
            # not in TABLE_FIELDS: must never enter a package
            "internal_runtime_state": "must not be exported",
        },
        {
            "id": AGENT_ID_2,
            "name": "Bare",
            "system_prompt": "You are helpful.",
            "description": None,
            "model": None,
            "temperature": None,
            "max_tokens": None,
            "enabled": False,
            "sort_order": 1,
        },
    ]


def _packaged_agent(
    agent_id: str = AGENT_ID, model_ref: Optional[str] = MODEL_ID
) -> Dict[str, Any]:
    """Package-side agent row (string fields, json-ready)."""
    return {
        "id": agent_id,
        "name": "Essay Coach",
        "system_prompt": "You are an essay coach.",
        "description": None,
        "model": model_ref,
        "temperature": 0.7,
        "max_tokens": 2048,
        "enabled": True,
        "sort_order": 0,
        "created": "2026-10-01T00:00:00+00:00",
        "updated": "2026-10-02T00:00:00+00:00",
    }


class TestAgentExport:
    @pytest.mark.asyncio
    async def test_full_export_includes_agent_members(self, tmp_path):
        tables = _default_rows()
        tables["agent"] = _agent_rows()
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))

        assert output.success is True
        assert output.counts["agent"] == 2

        with zipfile.ZipFile(output.package_path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["format_version"] == 6
            assert manifest["counts"]["agent"] == 2

            rows = [
                json.loads(line)
                for line in zf.read("data/agent.ndjson").decode().splitlines()
            ]
            assert [row["id"] for row in rows] == [AGENT_ID, AGENT_ID_2]
            first = rows[0]
            # RecordID serializes as its string form via json default=str
            assert first["model"] == "model:m1"
            assert first["system_prompt"] == "You are an essay coach."
            assert first["enabled"] is True
            assert "internal_runtime_state" not in first  # whitelist drops it
            assert rows[1]["model"] is None

    @pytest.mark.asyncio
    async def test_models_scope_export_carries_no_agent(self, tmp_path, encryption_key):
        tables = _default_rows()
        tables["agent"] = _agent_rows()
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(
            recorder, str(tmp_path / "exports"), str(tmp_path), scope="models"
        )

        with zipfile.ZipFile(output.package_path) as zf:
            assert "data/agent.ndjson" not in zf.namelist()

    @pytest.mark.asyncio
    async def test_notebooks_scope_export_carries_all_agent_members(self, tmp_path):
        # Personas are notebook-independent, so like transformation they stay
        # whole in a topic package: no notebook-scope filter applies.
        tables = _default_rows()
        tables["agent"] = _agent_rows()
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(
            recorder,
            str(tmp_path / "exports"),
            str(tmp_path),
            scope="notebooks",
            notebook_ids=[NOTEBOOK_ID],
        )

        assert output.success is True
        with zipfile.ZipFile(output.package_path) as zf:
            rows = [
                json.loads(line)
                for line in zf.read("data/agent.ndjson").decode().splitlines()
            ]
            assert [row["id"] for row in rows] == [AGENT_ID, AGENT_ID_2]


class TestAgentImport:
    @pytest.mark.asyncio
    async def test_import_creates_new_agent_and_skips_existing_id(self, tmp_path):
        package = tmp_path / "pkg.zip"
        rows = {"agent": [_packaged_agent(AGENT_ID), _packaged_agent(AGENT_ID_2, None)]}
        _build_package(package, rows, {}, format_version=4)
        recorder = TransferRecorder(
            existing_ids={"agent": {AGENT_ID_2}}, models=["model:m1"]
        )

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert output.imported["agent"] == 1
        assert output.skipped["agent"] == 1
        assert output.warnings == []

        agent_params = _params_of(recorder, f"CREATE {AGENT_ID} SET")
        assert agent_params["p0_name"] == "Essay Coach"
        assert agent_params["p0_system_prompt"] == "You are an essay coach."
        # model restored as a record link, not a bare string (RECORD_FIELDS)
        assert agent_params["p0_model"].id == "m1"
        assert not [sql for sql, _ in recorder.writes if AGENT_ID_2 in sql]

    @pytest.mark.asyncio
    async def test_import_tolerates_dangling_model_reference(self, tmp_path):
        # agent.model may point at a model this environment lacks; execution
        # falls back to the default model, so the import must not fail.
        package = tmp_path / "pkg.zip"
        rows = {"agent": [_packaged_agent(AGENT_ID, model_ref="model:gone")]}
        _build_package(package, rows, {}, format_version=4)
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert output.imported["agent"] == 1
        agent_params = _params_of(recorder, f"CREATE {AGENT_ID} SET")
        assert agent_params["p0_model"].id == "gone"

    def test_rejects_v3_package_with_agent_members(self, tmp_path):
        package = tmp_path / "v3_with_agent.zip"
        with zipfile.ZipFile(package, "w") as zf:
            zf.writestr(
                "data/agent.ndjson",
                json.dumps(_packaged_agent()) + "\n",
            )
            zf.writestr(
                "manifest.json",
                json.dumps({"format_version": 3, "counts": {}}),
            )
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError, match="format_version 4"):
                dtc._validate_package(zf)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("format_version", [1, 2, 3])
    async def test_import_legacy_package_without_agent_members_unaffected(
        self, tmp_path, format_version
    ):
        # Raising FORMAT_VERSION to 4 must not change imports of packages
        # exported before agent members existed.
        package = tmp_path / "pkg.zip"
        _build_package(package, _package_rows(), {}, format_version=format_version)
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert "agent" not in output.imported
        assert not [sql for sql, _ in recorder.writes if "CREATE agent" in sql]

    @pytest.mark.asyncio
    async def test_import_preserves_false_and_zero_values(self, tmp_path):
        # _prepare_import_row skips only None: enabled=False / sort_order=0
        # are stored values, not "unset", and must reach the CREATE.
        package = tmp_path / "pkg.zip"
        row = _packaged_agent(AGENT_ID)
        row["enabled"] = False
        row["sort_order"] = 0
        _build_package(package, {"agent": [row]}, {}, format_version=4)
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert output.imported["agent"] == 1
        agent_params = _params_of(recorder, f"CREATE {AGENT_ID} SET")
        assert agent_params["p0_enabled"] is False
        assert agent_params["p0_sort_order"] == 0

    @pytest.mark.asyncio
    async def test_import_missing_enabled_and_sort_order_leaves_schema_defaults(
        self, tmp_path
    ):
        # _export_row copies only fields present on the row, so a package row
        # may lack enabled/sort_order; the CREATE omits them and the schema
        # defaults (enabled=true, sort_order=0) apply.
        package = tmp_path / "pkg.zip"
        row = _packaged_agent(AGENT_ID, model_ref=None)
        row.pop("enabled")
        row.pop("sort_order")
        _build_package(package, {"agent": [row]}, {}, format_version=4)
        recorder = TransferRecorder(models=["model:m1"])

        output = await _run_import(recorder, str(tmp_path / "uploads"), package)

        assert output.success is True
        assert output.imported["agent"] == 1
        agent_params = _params_of(recorder, f"CREATE {AGENT_ID} SET")
        assert "p0_enabled" not in agent_params
        assert "p0_sort_order" not in agent_params

    @pytest.mark.asyncio
    async def test_agent_round_trip_reimports_row_with_none_optional_fields(
        self, tmp_path
    ):
        # The Bare persona (description/model/temperature/max_tokens all None,
        # enabled=False) must survive a full export→import round trip.
        tables = _default_rows()
        tables["agent"] = _agent_rows()
        export_recorder = TransferRecorder(tables=tables)

        output = await _run_export(
            export_recorder, str(tmp_path / "exports"), str(tmp_path)
        )
        assert output.counts["agent"] == 2

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads"), output.package_path
        )

        assert result.success is True
        assert result.imported["agent"] == 2
        assert result.warnings == []
        # Both personas land in one CREATE batch (p0_/p1_ prefixes share the
        # params dict), so read ag2's values off its own statement.
        sql, batch_params = [
            (s, p) for s, p in import_recorder.writes if f"CREATE {AGENT_ID_2} SET" in s
        ][0]
        assert batch_params is not None
        ag2_stmt = next(
            stmt for stmt in sql.split(";") if f"CREATE {AGENT_ID_2} SET" in stmt
        )

        def ag2(field: str) -> Any:
            match = re.search(rf"\b{field} = \$(\w+)", ag2_stmt)
            return batch_params[match.group(1)] if match else None

        assert ag2("enabled") is False
        assert ag2("sort_order") == 1
        # None optionals never reach the CREATE (SCHEMAFULL rejects NONE).
        for field in ("description", "model", "temperature", "max_tokens"):
            assert ag2(field) is None


# --- essay marks & structure transfer (format v5, ADR-017/021) ---

ESSAY_MARK_SOURCE_ID = "model_essay_mark:ms1"
ESSAY_MARK_GROUP_ID = "model_essay_mark:mg1"
STRUCTURE_ID = "ruankao_essay_structure:st1"


def _essay_tables_rows() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "model_essay_mark": [
            {
                "id": ESSAY_MARK_SOURCE_ID,
                "target_type": "source",
                "source": SOURCE_ID,
                "source_group": None,
                "created": "2026-10-01T00:00:00+00:00",
                "updated": "2026-10-01T00:00:00+00:00",
            },
            {
                "id": ESSAY_MARK_GROUP_ID,
                "target_type": "source_group",
                "source": None,
                "source_group": GROUP_ID,
                "created": "2026-10-01T00:00:00+00:00",
                "updated": "2026-10-01T00:00:00+00:00",
            },
        ],
        "ruankao_essay_structure": [
            {
                "id": STRUCTURE_ID,
                "source": SOURCE_ID,
                "sections": [
                    {
                        "type": "abstract",
                        "start_offset": 0,
                        "end_offset": 243,
                        "char_count": 243,
                        "confidence": 1.0,
                    }
                ],
                "confidence": 0.86,
                "created": "2026-10-01T00:00:00+00:00",
                "updated": "2026-10-01T00:00:00+00:00",
            }
        ],
    }


def _read_ndjson(package_path, table: str) -> List[Dict[str, Any]]:
    with zipfile.ZipFile(package_path) as zf:
        raw = zf.read(f"data/{table}.ndjson").decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line]


class TestEssayTablesExport:
    @pytest.mark.asyncio
    async def test_full_export_counts_and_whitelist(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"essay pdf")

        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(uploads / "report.pdf"))]
        tables.update(_essay_tables_rows())
        recorder = TransferRecorder(tables=tables)

        output = await _run_export(recorder, str(tmp_path / "exports"), str(uploads))
        assert output.success is True

        with zipfile.ZipFile(output.package_path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format_version"] == 6
        assert manifest["counts"]["model_essay_mark"] == 2
        assert manifest["counts"]["ruankao_essay_structure"] == 1

        marks = _read_ndjson(output.package_path, "model_essay_mark")
        assert len(marks) == 2
        assert set(marks[0]) == {
            "id",
            "target_type",
            "source",
            "source_group",
            "created",
            "updated",
        }
        structures = _read_ndjson(output.package_path, "ruankao_essay_structure")
        assert structures[0]["sections"][0]["type"] == "abstract"
        assert structures[0]["confidence"] == 0.86

    @pytest.mark.asyncio
    async def test_round_trip_restores_rows_and_record_links(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"round trip pdf")

        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(uploads / "report.pdf"))]
        tables.update(_essay_tables_rows())
        export_recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            export_recorder, str(tmp_path / "exports"), str(uploads)
        )
        assert output.success is True

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads2"), output.package_path
        )
        assert result.success is True
        assert result.imported["model_essay_mark"] == 2
        assert result.imported["ruankao_essay_structure"] == 1
        assert result.warnings == []

        # 批量 CREATE：一个 repo_query 调用拼接多条语句（WRITE_BATCH）
        mark_writes = [
            (sql, p or {})
            for sql, p in import_recorder.writes
            if "CREATE model_essay_mark" in sql
        ]
        assert sum(sql.count("CREATE model_essay_mark") for sql, _ in mark_writes) == 2
        mark_params: Dict[str, Any] = {}
        for _, params in mark_writes:
            mark_params.update(params)
        record_refs = [
            v
            for k, v in mark_params.items()
            if k.startswith("p") and isinstance(v, RecordID)
        ]
        assert {str(v) for v in record_refs} == {SOURCE_ID, GROUP_ID}, (
            "essay mark refs must import as record links"
        )
        structure_create = [
            p or {}
            for sql, p in import_recorder.writes
            if "CREATE ruankao_essay_structure" in sql
        ][0]
        structure_refs = [
            v for k, v in structure_create.items() if isinstance(v, RecordID)
        ]
        assert {str(v) for v in structure_refs} == {SOURCE_ID}

    @pytest.mark.asyncio
    async def test_notebook_scope_carries_selected_and_group_marks(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"topic pdf")

        tables = _default_rows()
        tables["source"] = [_source_row(file_path=str(uploads / "report.pdf"))]
        # 另一个未选中笔记本的来源：其来源级标记不应进包
        tables["notebook"].append(
            {"id": "notebook:n2", "name": "Other", "description": "", "archived": False}
        )
        tables["source"].append(_source_row() | {"id": "source:s2"})
        tables["reference"].append({"in": "source:s2", "out": "notebook:n2"})
        tables.update(_essay_tables_rows())
        tables["model_essay_mark"].append(
            {
                "id": "model_essay_mark:other",
                "target_type": "source",
                "source": "source:s2",
                "source_group": None,
                "created": "2026-10-01T00:00:00+00:00",
                "updated": "2026-10-01T00:00:00+00:00",
            }
        )
        tables["ruankao_essay_structure"].append(
            {
                "id": "ruankao_essay_structure:other",
                "source": "source:s2",
                "sections": [],
                "confidence": 0.5,
                "created": "2026-10-01T00:00:00+00:00",
                "updated": "2026-10-01T00:00:00+00:00",
            }
        )
        recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            recorder,
            str(tmp_path / "exports"),
            str(uploads),
            scope="notebooks",
            notebook_ids=[NOTEBOOK_ID],
        )
        assert output.success is True

        with zipfile.ZipFile(output.package_path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
        # 选中来源的标记 + 文件夹级标记；未选中来源的标记被过滤
        assert manifest["counts"]["model_essay_mark"] == 2
        assert manifest["counts"]["ruankao_essay_structure"] == 1
        mark_ids = {
            r["id"] for r in _read_ndjson(output.package_path, "model_essay_mark")
        }
        assert mark_ids == {ESSAY_MARK_SOURCE_ID, ESSAY_MARK_GROUP_ID}

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads2"), output.package_path
        )
        assert result.success is True
        assert result.imported["model_essay_mark"] == 2
        assert result.imported["ruankao_essay_structure"] == 1


class TestEssayTablesValidation:
    @pytest.mark.asyncio
    async def test_v4_package_without_new_members_imports(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "v4.zip"
        _build_package(package, _package_rows(), {}, format_version=4)

        recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(recorder, str(uploads), package)
        assert result.success is True
        assert result.imported["source"] == 1
        assert "model_essay_mark" not in result.imported

    def test_v4_package_with_new_members_rejected(self, tmp_path):
        package = tmp_path / "v4_with_marks.zip"
        _build_package(
            package,
            _package_rows()
            | {"model_essay_mark": _essay_tables_rows()["model_essay_mark"]},
            {},
            format_version=4,
        )
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError, match="format_version 5"):
                dtc._validate_package(zf)

    def test_v5_manifest_version_accepted_in_supported_list(self):
        assert dtc.FORMAT_VERSION == 6
        assert dtc.SUPPORTED_FORMAT_VERSIONS == (1, 2, 3, 4, 5, 6)


class TestNotebookLastViewed:
    @pytest.mark.asyncio
    async def test_last_viewed_at_round_trips(self, tmp_path):
        tables = _default_rows()
        viewed_n1 = datetime(2026, 9, 3, tzinfo=timezone.utc)
        viewed_n2 = datetime(2026, 9, 4, 12, 30, tzinfo=timezone.utc)
        tables["notebook"] = [
            _default_rows()["notebook"][0] | {"last_viewed_at": viewed_n1},
            {
                "id": "notebook:n2",
                "name": "Other",
                "description": "",
                "archived": False,
            }
            | {"last_viewed_at": viewed_n2},
        ]
        export_recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            export_recorder, str(tmp_path / "exports"), str(tmp_path)
        )
        assert output.success is True

        rows = _read_ndjson(output.package_path, "notebook")
        assert {r["id"]: r["last_viewed_at"] for r in rows} == {
            "notebook:n1": "2026-09-03 00:00:00+00:00",
            "notebook:n2": "2026-09-04 12:30:00+00:00",
        }

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads"), output.package_path
        )
        assert result.success is True
        assert result.warnings == []
        imported_viewed = {}
        for sql, params in import_recorder.writes:
            if not sql.startswith("CREATE notebook") or params is None:
                continue
            for statement in sql.split(";"):
                rid = re.match(r"\s*CREATE (notebook:\S+) SET", statement)
                param = re.search(r"last_viewed_at = \$(\w+)", statement)
                if rid and param:
                    imported_viewed[rid.group(1)] = params[param.group(1)]
        assert imported_viewed == {
            NOTEBOOK_ID: viewed_n1,
            "notebook:n2": viewed_n2,
        }

    @pytest.mark.asyncio
    async def test_legacy_package_without_last_viewed_at_leaves_field_unset(
        self, tmp_path
    ):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "legacy.zip"
        _build_package(package, _package_rows(), {}, format_version=5)

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(import_recorder, str(uploads), package)
        assert result.success is True
        assert result.warnings == []
        sql, params = [
            (s, p) for s, p in import_recorder.writes if "CREATE notebook:n1 SET" in s
        ][0]
        assert "last_viewed_at" not in sql
        assert "p0_last_viewed_at" not in (params or {})


class TestSourceAssetFilename:
    @pytest.mark.asyncio
    async def test_text_source_filename_round_trips(self, tmp_path):
        tables = _default_rows()
        tables["source"] = [_source_row() | {"asset": {"filename": "笔记.txt"}}]
        export_recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            export_recorder, str(tmp_path / "exports"), str(tmp_path)
        )
        assert output.success is True
        assert _read_ndjson(output.package_path, "source")[0]["asset"] == {
            "filename": "笔记.txt"
        }

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads"), output.package_path
        )
        assert result.success is True
        assert result.warnings == []
        assert not [
            sql for sql, _ in import_recorder.writes if "UPDATE $id SET asset" in sql
        ]
        _, params = [
            (sql, p)
            for sql, p in import_recorder.writes
            if "CREATE source:s1 SET" in sql
        ][0]
        assert params is not None
        assert params["p0_asset"] == {"filename": "笔记.txt"}

    @pytest.mark.asyncio
    async def test_text_source_without_file_keeps_filename(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "paste.zip"
        rows = _package_rows()
        rows["source"] = [rows["source"][0] | {"asset": {"filename": "笔记.txt"}}]
        _build_package(package, rows, {})

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(import_recorder, str(uploads), package)
        assert result.success is True
        assert result.warnings == []
        assert not [
            sql for sql, _ in import_recorder.writes if "UPDATE $id SET asset" in sql
        ]
        _, params = [
            (sql, p)
            for sql, p in import_recorder.writes
            if "CREATE source:s1 SET" in sql
        ][0]
        assert params is not None
        assert params["p0_asset"] == {"filename": "笔记.txt"}

    @pytest.mark.asyncio
    async def test_filename_survives_file_restore(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "report.pdf").write_bytes(b"asset pdf")

        tables = _default_rows()
        tables["source"] = [
            _source_row(file_path=str(uploads / "report.pdf"))
            | {
                "asset": {
                    "file_path": str(uploads / "report.pdf"),
                    "url": "https://example.com/report.pdf",
                    "filename": "report.pdf",
                }
            }
        ]
        export_recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            export_recorder, str(tmp_path / "exports"), str(uploads)
        )
        assert output.success is True

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads2"), output.package_path
        )
        assert result.success is True
        _, create_params = [
            (sql, p)
            for sql, p in import_recorder.writes
            if "CREATE source:s1 SET" in sql
        ][0]
        assert create_params is not None
        # 来源环境的 file_path 不进包；url/filename 先落库，文件还原后补 file_path
        assert set(create_params["p0_asset"]) == {"url", "filename"}
        _, update_params = [
            (sql, p)
            for sql, p in import_recorder.writes
            if "UPDATE $id SET asset" in sql
        ][0]
        assert update_params is not None
        assert set(update_params["asset"]) == {"file_path", "url", "filename"}
        assert update_params["asset"]["file_path"] == str(
            tmp_path / "uploads2" / "report.pdf"
        )
        assert update_params["asset"]["filename"] == "report.pdf"

    @pytest.mark.asyncio
    async def test_every_packaged_filename_survives_import(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        rows = _package_rows()
        # 三种都带 filename 的来源：仅 filename（粘贴文本）、url+filename、
        # file_path+url+filename 且包里带附件
        rows["source"] = [
            {
                "id": SOURCE_ID,
                "title": "Pasted",
                "asset": {"filename": "粘贴笔记.txt"},
                "embedding_status": "completed",
                "total_chunks": 1,
                "embedded_chunks": 1,
                "created": "2026-09-01T00:00:00+00:00",
            },
            {
                "id": "source:s2",
                "title": "Link",
                "asset": {"url": "https://example.com/b.md", "filename": "b.md"},
                "embedding_status": "completed",
                "total_chunks": 1,
                "embedded_chunks": 1,
                "created": "2026-09-01T00:00:00+00:00",
            },
            {
                "id": "source:s3",
                "title": "With file",
                "asset": {
                    "file_path": "/source-env/uploads/a.pdf",
                    "url": "https://example.com/a.pdf",
                    "filename": "a.pdf",
                },
                "embedding_status": "completed",
                "total_chunks": 1,
                "embedded_chunks": 1,
                "created": "2026-09-01T00:00:00+00:00",
            },
        ]
        package = tmp_path / "multi.zip"
        _build_package(package, rows, {"files/s3/a.pdf": b"asset a"})

        recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(recorder, str(uploads), package)
        assert result.success is True
        assert result.warnings == []
        assert result.imported["source"] == 3

        imported_names = {}
        for sql, params in recorder.writes:
            if not sql.startswith("CREATE source") or params is None:
                continue
            for statement in sql.split(";"):
                rid = re.match(r"\s*CREATE (source:\S+) SET", statement)
                param = re.search(r"asset = \$(\w+)", statement)
                if not (rid and param):
                    continue
                asset = params[param.group(1)]
                assert isinstance(asset, dict) and asset.get("filename"), statement
                imported_names[rid.group(1)] = asset["filename"]
        # 包里每个带 filename 的来源行，导入后 filename 都还在（数量相等）
        assert imported_names == {
            r["id"]: r["asset"]["filename"] for r in rows["source"]
        }

        # 带附件的来源：文件还原后的 asset 三项齐全，filename 也没丢
        restores = [
            p for sql, p in recorder.writes if sql.startswith("UPDATE $id SET asset")
        ]
        assert len(restores) == 1
        assert restores[0] is not None
        assert restores[0]["asset"] == {
            "file_path": str(uploads / "a.pdf"),
            "url": "https://example.com/a.pdf",
            "filename": "a.pdf",
        }


# --- chat context preferences transfer (format v6) ---

PREF_UNGROUPED_ID = "chat_context_pref:p1"
PREF_ALL_VIEW_ID = "chat_context_pref:p2"
PREF_GHOST_SOURCE_ID = "chat_context_pref:p3"


def _chat_context_pref_rows() -> List[Dict[str, Any]]:
    """Three prefs on the fixture notebook: the ungrouped bucket (folder None),
    the whole-notebook view (folder source_group:__all__), and one whose
    source no longer exists (imports anyway, no reference checks)."""
    ts = "2026-11-01T00:00:00+00:00"
    return [
        {
            "id": PREF_UNGROUPED_ID,
            "notebook": NOTEBOOK_ID,
            "source": SOURCE_ID,
            "folder": None,
            "mode": "off",
            "created": ts,
            "updated": ts,
        },
        {
            "id": PREF_ALL_VIEW_ID,
            "notebook": NOTEBOOK_ID,
            "source": SOURCE_ID,
            "folder": "source_group:__all__",
            "mode": "insights",
            "created": ts,
            "updated": ts,
        },
        {
            "id": PREF_GHOST_SOURCE_ID,
            "notebook": NOTEBOOK_ID,
            "source": "source:ghost",
            "folder": GROUP_ID,
            "mode": "full",
            "created": ts,
            "updated": ts,
        },
    ]


class TestChatContextPrefExport:
    @pytest.mark.asyncio
    async def test_full_export_counts_and_whitelist(self, tmp_path):
        tables = _default_rows()
        tables["chat_context_pref"] = [
            row | {"internal_runtime_state": "never exported"}
            for row in _chat_context_pref_rows()
        ]
        recorder = TransferRecorder(tables=tables)
        output = await _run_export(recorder, str(tmp_path / "exports"), str(tmp_path))
        assert output.success is True
        assert output.counts["chat_context_pref"] == 3

        rows = _read_ndjson(output.package_path, "chat_context_pref")
        assert len(rows) == 3
        assert set(rows[0]) == {
            "id",
            "notebook",
            "source",
            "folder",
            "mode",
            "created",
            "updated",
        }
        assert all("internal_runtime_state" not in r for r in rows)

    @pytest.mark.asyncio
    async def test_round_trip_restores_rows_and_record_links(self, tmp_path):
        tables = _default_rows()
        tables["chat_context_pref"] = _chat_context_pref_rows()
        export_recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            export_recorder, str(tmp_path / "exports"), str(tmp_path)
        )
        assert output.success is True

        import_recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(
            import_recorder, str(tmp_path / "uploads"), output.package_path
        )
        assert result.success is True
        assert result.imported["chat_context_pref"] == 3
        assert result.warnings == []

        _, params = [
            (sql, p)
            for sql, p in import_recorder.writes
            if "CREATE chat_context_pref" in sql
        ][0]
        assert params is not None
        # notebook/source/folder are record links, not bare strings
        assert isinstance(params["p0_notebook"], RecordID)
        assert isinstance(params["p0_source"], RecordID)
        assert str(params["p0_notebook"]) == NOTEBOOK_ID
        # the ungrouped row's folder is unset: no p*_folder param at all
        assert "p0_folder" not in params
        assert str(params["p1_folder"]) == "source_group:__all__"
        # the ghost-source row and its group folder import as-is
        assert str(params["p2_source"]) == "source:ghost"
        assert str(params["p2_folder"]) == GROUP_ID

    @pytest.mark.asyncio
    async def test_notebook_scope_carries_only_selected_notebook_rows(self, tmp_path):
        tables = _default_rows()
        tables["notebook"].append(
            {"id": "notebook:n2", "name": "Other", "description": "", "archived": False}
        )
        tables["chat_context_pref"] = _chat_context_pref_rows() + [
            {
                "id": "chat_context_pref:p4",
                "notebook": "notebook:n2",
                "source": SOURCE_ID,
                "folder": None,
                "mode": "off",
                "created": "2026-11-01T00:00:00+00:00",
                "updated": "2026-11-01T00:00:00+00:00",
            }
        ]
        recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            recorder,
            str(tmp_path / "exports"),
            str(tmp_path),
            scope="notebooks",
            notebook_ids=[NOTEBOOK_ID],
        )
        assert output.success is True
        assert output.counts["chat_context_pref"] == 3

        pref_ids = {
            r["id"] for r in _read_ndjson(output.package_path, "chat_context_pref")
        }
        assert pref_ids == {PREF_UNGROUPED_ID, PREF_ALL_VIEW_ID, PREF_GHOST_SOURCE_ID}

    @pytest.mark.asyncio
    async def test_models_scope_carries_none(self, tmp_path, encryption_key):
        tables = _default_rows()
        tables["chat_context_pref"] = _chat_context_pref_rows()
        recorder = TransferRecorder(tables=tables)
        output = await _run_export(
            recorder, str(tmp_path / "exports"), str(tmp_path), scope="models"
        )
        assert output.success is True
        assert "chat_context_pref" not in output.counts
        with zipfile.ZipFile(output.package_path) as zf:
            assert "data/chat_context_pref.ndjson" not in zf.namelist()


class TestChatContextPrefImport:
    @pytest.mark.asyncio
    async def test_second_import_skips_existing_ids(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "prefs.zip"
        _build_package(
            package,
            {"chat_context_pref": _chat_context_pref_rows()},
            {},
            format_version=6,
        )

        recorder = TransferRecorder(
            models=["model:m1"],
            existing_ids={
                "chat_context_pref": {
                    PREF_UNGROUPED_ID,
                    PREF_ALL_VIEW_ID,
                    PREF_GHOST_SOURCE_ID,
                }
            },
        )
        result = await _run_import(recorder, str(uploads), package)
        assert result.success is True
        assert not [
            sql for sql, _ in recorder.writes if "CREATE chat_context_pref" in sql
        ]
        assert result.skipped["chat_context_pref"] == 3
        assert not package.exists()


class TestChatContextPrefValidation:
    def test_v5_package_with_member_rejected(self, tmp_path):
        package = tmp_path / "v5_with_prefs.zip"
        _build_package(
            package,
            {"chat_context_pref": _chat_context_pref_rows()},
            {},
            format_version=5,
        )
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError, match="format_version 6"):
                dtc._validate_package(zf)

    @pytest.mark.asyncio
    async def test_v5_package_without_member_imports(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        package = tmp_path / "v5.zip"
        _build_package(package, _package_rows(), {}, format_version=5)

        recorder = TransferRecorder(models=["model:m1"])
        result = await _run_import(recorder, str(uploads), package)
        assert result.success is True
        assert result.imported["source"] == 1
        assert "chat_context_pref" not in result.imported


class TestSetTransferStateReset:
    @pytest.mark.asyncio
    async def test_reset_clears_previous_command_and_result(self):
        recorder = TransferRecorder()
        with patch.multiple("commands.data_transfer_commands", repo_query=recorder):
            await dtc.set_transfer_state(
                "export", "queued", 0, "Export queued", reset=True
            )
        sql, _ = recorder.queries[-1]
        assert "command_id = NONE" in sql
        assert "result = NONE" in sql

    @pytest.mark.asyncio
    async def test_default_write_does_not_clear(self):
        # 不带 reset 的进度写入保持原行为：语句里不出现 NONE 赋值
        recorder = TransferRecorder()
        with patch.multiple("commands.data_transfer_commands", repo_query=recorder):
            await dtc.set_transfer_state(
                "export",
                "exporting_tables",
                20,
                "Exporting",
                command_id="command:abc",
            )
        sql, params = recorder.queries[-1]
        assert params is not None
        assert "NONE" not in sql
        assert "command_id = $command_id" in sql
        assert params["command_id"] == "command:abc"
