"""Tests for /api/data-transfer/* endpoints (api/routers/data_transfer.py).

Service seams (repo_query, state writes, command submission) are patched with
AsyncMocks, so no database or worker is touched. The 413 oversized-upload path
is covered by tests/test_max_body_size_middleware.py and is not retested here.
"""

import io
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from surreal_commands.core.client import CommandStatus

import api.data_transfer_service as svc


@pytest.fixture
def client():
    from api.main import app

    return TestClient(app)


def _state_row(
    kind: str,
    stage: str = "done",
    percent: int = 100,
    command_id: str = "command:abc",
    result=None,
    error=None,
):
    return [
        {
            "id": f"data_transfer_state:{kind}",
            "kind": kind,
            "command_id": command_id,
            "progress": {
                "stage": stage,
                "percent": percent,
                "message": "msg",
                "error": error,
            },
            "result": result,
        }
    ]


class TestStartExport:
    @pytest.mark.asyncio
    async def test_start_export_returns_command_id(self, client):
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=[])),
            patch.object(svc, "set_transfer_state", new=AsyncMock()),
            patch.object(
                svc.CommandService,
                "submit_command_job",
                new=AsyncMock(return_value="command:abc"),
            ),
        ):
            response = client.post("/api/data-transfer/export")

        assert response.status_code == 200
        body = response.json()
        assert body["command_id"] == "command:abc"
        assert "message" in body

    @pytest.mark.asyncio
    async def test_start_export_rejects_concurrent_job(self, client):
        with patch.object(
            svc,
            "repo_query",
            new=AsyncMock(return_value=[{"id": "command:running"}]),
        ):
            response = client.post("/api/data-transfer/export")

        assert response.status_code == 400
        assert "already" in response.json()["detail"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("scope", "include_models", "expected_args"),
        [
            (
                "models",
                False,
                {
                    "include_files": False,
                    "include_models": False,
                    "scope": "models",
                    "notebook_ids": [],
                },
            ),
            (
                "full",
                True,
                {
                    "include_files": True,
                    "include_models": True,
                    "scope": "full",
                    "notebook_ids": [],
                },
            ),
            (
                "full",
                False,
                {
                    "include_files": True,
                    "include_models": False,
                    "scope": "full",
                    "notebook_ids": [],
                },
            ),
        ],
    )
    async def test_start_export_submits_scope_args(
        self, scope, include_models, expected_args
    ):
        submit = AsyncMock(return_value="command:e1")
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=[])),
            patch.object(svc, "set_transfer_state", new=AsyncMock()),
            patch.object(svc.CommandService, "submit_command_job", new=submit),
        ):
            await svc.start_export(scope, include_models)

        assert submit.call_args.args[2] == expected_args

    @pytest.mark.asyncio
    async def test_start_export_writes_failed_state_on_submit_error(self, client):
        states = []
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=[])),
            patch.object(
                svc,
                "set_transfer_state",
                new=AsyncMock(side_effect=lambda *a, **k: states.append((a, k))),
            ),
            patch.object(
                svc.CommandService,
                "submit_command_job",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            with pytest.raises(RuntimeError):
                await svc.start_export()

        assert states[-1][0][1] == "failed"

    @pytest.mark.asyncio
    async def test_start_export_passes_notebook_ids(self):
        submit = AsyncMock(return_value="command:e2")
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=[])),
            patch.object(svc, "set_transfer_state", new=AsyncMock()),
            patch.object(svc.CommandService, "submit_command_job", new=submit),
        ):
            await svc.start_export(
                "notebooks", include_models=False, notebook_ids=["notebook:n1"]
            )

        assert submit.call_args.args[2] == {
            "include_files": True,
            "include_models": False,
            "scope": "notebooks",
            "notebook_ids": ["notebook:n1"],
        }


class TestExportEstimate:
    """GET /api/data-transfer/export/estimate — preview without the worker."""

    @staticmethod
    def _query_router(sql, params=None):
        """Canned answers for every query shape estimate_export emits."""
        if "SELECT VALUE in FROM reference" in sql:
            return ["source:s1"]  # SELECT VALUE yields bare values
        if "SELECT VALUE in FROM artifact" in sql:
            return ["note:n1"]
        if "SELECT VALUE count()" in sql:
            table = sql.split("FROM ")[1].split()[0]
            return [{"count": {"notebook": 2, "source": 5, "note": 4}.get(table, 0)}]
        if sql.startswith("SELECT asset FROM source"):
            return [
                {"asset": {"file_path": __file__}}  # real file: stat-able
            ]
        if "string::len(full_text)" in sql:
            return [{"l": 100}] * 25  # mean 100 chars
        if sql.startswith("SELECT * FROM source_embedding"):
            return [
                {
                    "id": "source_embedding:e1",
                    "source": "source:s1",
                    "embedding": [0.1] * 8,
                }
            ] * 3
        raise AssertionError(f"unexpected estimate query: {sql[:160]!r}")

    @pytest.mark.asyncio
    async def test_estimate_full_scope_counts_and_samples(self, client):
        with patch.object(
            svc, "repo_query", new=AsyncMock(side_effect=self._query_router)
        ):
            response = client.get("/api/data-transfer/export/estimate")

        assert response.status_code == 200
        body = response.json()
        assert body["scope"] == "full"
        assert body["notebooks"] == 2
        assert body["sources"] == 5
        assert body["notes"] == 4
        assert body["insights"] == 0
        assert body["embeddings"] == 0
        assert body["asset_files"] == 1
        assert body["asset_bytes"] > 0
        # text_chars = mean(100) * source_count(5); embedding rows absent → 0
        assert body["text_chars"] == 500
        assert body["estimated_package_bytes"] == body["asset_bytes"] + int(500 * 0.45)

    @pytest.mark.asyncio
    async def test_estimate_notebooks_scope_applies_filters(self, client):
        seen = []

        async def routed(sql, params=None):
            seen.append(sql)
            return self._query_router(sql, params)

        with (
            patch.object(
                svc,
                "_resolve_notebook_scope_ids",
                new=AsyncMock(return_value=["notebook:n1"]),
            ),
            patch.object(svc, "repo_query", new=AsyncMock(side_effect=routed)),
        ):
            response = client.get(
                "/api/data-transfer/export/estimate",
                params={"scope": "notebooks", "notebook_ids": ["notebook:n1"]},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["scope"] == "notebooks"
        assert body["notebook_ids"] == ["notebook:n1"]
        # The membership edges must be consulted to scope counts/bytes.
        assert any("FROM reference WHERE out IN" in s for s in seen)
        assert any("FROM artifact WHERE out IN" in s for s in seen)
        assert any("FROM notebook WHERE id IN" in s for s in seen)
        assert any("FROM source WHERE id IN" in s for s in seen)

    @pytest.mark.asyncio
    async def test_estimate_notebooks_without_ids_is_rejected(self, client):
        with patch.object(
            svc,
            "_resolve_notebook_scope_ids",
            new=AsyncMock(return_value=[]),
        ):
            response = client.get(
                "/api/data-transfer/export/estimate", params={"scope": "notebooks"}
            )

        assert response.status_code == 400
        assert "at least one notebook" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_estimate_rejects_unknown_scope_pattern(self, client):
        response = client.get(
            "/api/data-transfer/export/estimate", params={"scope": "models"}
        )

        assert response.status_code == 422


class TestChunkedImport:
    """Chunk-session lifecycle: create → PUT parts → complete → scan."""

    CHUNK = 256

    def _package(self, tmp_path) -> str:
        import zipfile

        path = str(tmp_path / "pkg.zip")
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format_version": 2,
                        "app_version": "0.0.0",
                        "package_type": "models",
                        "counts": {},
                    }
                ),
            )
            zf.writestr("data/credential.ndjson", "")
            zf.writestr("data/model.ndjson", "")
        return path

    def _create(self, client, payload):
        return client.post("/api/data-transfer/import/chunk-session", json=payload)

    @pytest.fixture
    def folders(self, tmp_path, monkeypatch):
        imports = tmp_path / "imports"
        imports.mkdir()
        monkeypatch.setattr(svc, "IMPORTS_FOLDER", str(imports))
        monkeypatch.setattr(
            svc, "CHUNK_SESSIONS_FOLDER", str(imports / "chunk_sessions")
        )
        # Tiny chunks so a minimal package still spans multiple parts.
        monkeypatch.setattr(svc, "MIN_CHUNK_SIZE", 64)
        return imports

    @pytest.mark.asyncio
    async def test_create_validates_package_contract(self, client, folders):
        for payload in (
            {
                "filename": "x.tar",
                "total_size": 10,
                "chunk_size": self.CHUNK,
                "total_chunks": 1,
            },
            {
                "filename": "x.zip",
                "total_size": 0,
                "chunk_size": self.CHUNK,
                "total_chunks": 0,
            },
            {
                "filename": "x.zip",
                "total_size": self.CHUNK + 1,
                "chunk_size": self.CHUNK,
                "total_chunks": 1,
            },
            {
                "filename": "x.zip",
                "total_size": self.CHUNK,
                "chunk_size": 32,
                "total_chunks": self.CHUNK // 32,
            },
        ):
            response = self._create(client, payload)
            assert response.status_code == 400, payload

    @pytest.mark.asyncio
    async def test_chunk_roundtrip_resume_and_complete(self, client, folders, tmp_path):
        import hashlib

        package = Path(self._package(tmp_path)).read_bytes()
        total = len(package)
        chunks = (total + self.CHUNK - 1) // self.CHUNK
        created = self._create(
            client,
            {
                "filename": "pkg.zip",
                "total_size": total,
                "chunk_size": self.CHUNK,
                "total_chunks": chunks,
                "client_key": "pkg.zip:123:456",
            },
        )
        assert created.status_code == 200
        session = created.json()
        assert session["uploaded_chunks"] == []

        # Part 0 up (sha256 verified), part 1 rejected on a bad digest.
        digest = hashlib.sha256(package[: self.CHUNK]).hexdigest()
        ok = client.put(
            f"/api/data-transfer/import/chunk-session/{session['upload_id']}/chunks/0",
            content=package[: self.CHUNK],
            headers={
                "X-Chunk-Sha256": digest,
                "Content-Type": "application/octet-stream",
            },
        )
        assert ok.status_code == 200
        bad = client.put(
            f"/api/data-transfer/import/chunk-session/{session['upload_id']}/chunks/1",
            content=package[self.CHUNK : 2 * self.CHUNK] or package[self.CHUNK :],
            headers={
                "X-Chunk-Sha256": "0" * 64,
                "Content-Type": "application/octet-stream",
            },
        )
        assert bad.status_code == 400

        # Complete refuses with a missing part.
        early = client.post(
            f"/api/data-transfer/import/chunk-session/{session['upload_id']}/complete",
            json={},
        )
        assert early.status_code == 400
        assert "missing" in early.json()["detail"]

        # GET reports the landed part; a same-key create resumes the session.
        status = client.get(
            f"/api/data-transfer/import/chunk-session/{session['upload_id']}"
        )
        assert status.json()["uploaded_chunks"] == [0]
        resumed = self._create(
            client,
            {
                "filename": "pkg.zip",
                "total_size": total,
                "chunk_size": self.CHUNK,
                "total_chunks": chunks,
                "client_key": "pkg.zip:123:456",
            },
        )
        assert resumed.json()["upload_id"] == session["upload_id"]
        assert resumed.json()["uploaded_chunks"] == [0]

        # Remaining parts up, then complete returns the scan and installs the
        # pending zip.
        for index in range(1, chunks):
            blob = package[index * self.CHUNK : (index + 1) * self.CHUNK]
            response = client.put(
                f"/api/data-transfer/import/chunk-session/{session['upload_id']}/chunks/{index}",
                content=blob,
                headers={"Content-Type": "application/octet-stream"},
            )
            assert response.status_code == 200, index
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=[])),
            patch.object(svc, "record_fingerprint", new=AsyncMock()),
        ):
            completed = client.post(
                f"/api/data-transfer/import/chunk-session/{session['upload_id']}/complete",
                json={"sha256": hashlib.sha256(package).hexdigest()},
            )
        assert completed.status_code == 200
        body = completed.json()
        assert body["package_type"] == "models"
        assert (folders / "pending_scan.zip").read_bytes() == package
        # Session folder is dropped after a successful merge.
        assert not (folders / "chunk_sessions" / session["upload_id"]).exists()

    @pytest.mark.asyncio
    async def test_complete_rejects_wrong_package_hash(self, client, folders, tmp_path):
        package = Path(self._package(tmp_path)).read_bytes()
        chunks = (len(package) + self.CHUNK - 1) // self.CHUNK
        created = self._create(
            client,
            {
                "filename": "pkg.zip",
                "total_size": len(package),
                "chunk_size": self.CHUNK,
                "total_chunks": chunks,
            },
        )
        upload_id = created.json()["upload_id"]
        for index in range(chunks):
            client.put(
                f"/api/data-transfer/import/chunk-session/{upload_id}/chunks/{index}",
                content=package[index * self.CHUNK : (index + 1) * self.CHUNK],
                headers={"Content-Type": "application/octet-stream"},
            )
        completed = client.post(
            f"/api/data-transfer/import/chunk-session/{upload_id}/complete",
            json={"sha256": "f" * 64},
        )
        assert completed.status_code == 400
        assert "integrity" in completed.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_unknown_session_is_404_and_delete_cleans(self, client, folders):
        missing = client.get("/api/data-transfer/import/chunk-session/deadbeef")
        assert missing.status_code == 404

        created = self._create(
            client,
            {
                "filename": "x.zip",
                "total_size": self.CHUNK,
                "chunk_size": self.CHUNK,
                "total_chunks": 1,
            },
        )
        upload_id = created.json()["upload_id"]
        gone = client.delete(f"/api/data-transfer/import/chunk-session/{upload_id}")
        assert gone.json()["deleted"] is True
        after = client.get(f"/api/data-transfer/import/chunk-session/{upload_id}")
        assert after.status_code == 404


class TestExportStatus:
    @pytest.mark.asyncio
    async def test_status_none_without_state(self, client):
        with patch.object(svc, "repo_query", new=AsyncMock(return_value=[])):
            response = client.get("/api/data-transfer/export/status")

        assert response.status_code == 200
        assert response.json()["status"] == "none"

    @pytest.mark.asyncio
    async def test_status_merges_state_and_command(self, client):
        state = _state_row(
            "export",
            stage="exporting_tables",
            percent=20,
            command_id="command:abc",
            result=None,
        )
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": "running"}),
            ),
        ):
            response = client.get("/api/data-transfer/export/status")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "running"
        assert body["command_id"] == "command:abc"
        assert body["progress"]["stage"] == "exporting_tables"
        assert body["progress"]["percent"] == 20

    @pytest.mark.asyncio
    async def test_status_queued_when_command_is_new(self, client):
        state = _state_row("export", stage="queued", percent=0)
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": "new"}),
            ),
        ):
            response = client.get("/api/data-transfer/export/status")

        assert response.json()["status"] == "queued"

    @pytest.mark.asyncio
    async def test_status_unwraps_command_status_enum(self, client):
        # get_command_status returns surreal_commands' str-Enum; str() on it
        # is "CommandStatus.COMPLETED", not the wire value.
        state = _state_row("import", stage="done", result={"imported": {}})
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": CommandStatus.COMPLETED}),
            ),
        ):
            response = client.get("/api/data-transfer/import/status")

        assert response.status_code == 200
        assert response.json()["status"] == "completed"

    @pytest.mark.asyncio
    async def test_status_maps_canceled_command_to_failed(self, client):
        state = _state_row("export", stage="done")
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": CommandStatus.CANCELED}),
            ),
        ):
            response = client.get("/api/data-transfer/export/status")

        assert response.json()["status"] == "failed"

    @pytest.mark.asyncio
    async def test_status_unknown_command_falls_back_to_stage(self, client):
        # A vanished command record yields status="unknown"; the state record's
        # stage must drive the response instead of leaking it.
        state = _state_row("export", stage="done", command_id="command:gone")
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": "unknown"}),
            ),
        ):
            response = client.get("/api/data-transfer/export/status")

        assert response.json()["status"] == "completed"


class TestExportDownload:
    @pytest.mark.asyncio
    async def test_download_returns_zip_with_filename(self, client, tmp_path):
        package = tmp_path / "open_notebook_export_1.zip"
        package.write_bytes(b"PK\x03\x04zip")
        state = _state_row(
            "export",
            result={
                "package_path": str(package),
                "package_filename": package.name,
            },
        )
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": "completed"}),
            ),
        ):
            response = client.get("/api/data-transfer/export/download")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/zip")
        assert package.name in response.headers["content-disposition"]
        assert response.content == b"PK\x03\x04zip"

    @pytest.mark.asyncio
    async def test_download_404_without_package(self, client):
        with patch.object(svc, "repo_query", new=AsyncMock(return_value=[])):
            response = client.get("/api/data-transfer/export/download")

        assert response.status_code == 404


class TestImport:
    @pytest.mark.asyncio
    async def test_upload_import_returns_scan(self, client):
        from api.models import ImportScanResponse

        with (
            patch.object(
                svc,
                "save_import_upload",
                new=AsyncMock(return_value="/tmp/data/imports/pending_scan.zip"),
            ),
            patch.object(
                svc,
                "scan_import_package",
                new=AsyncMock(
                    return_value=ImportScanResponse(
                        scan_id="scan-1",
                        package_type="full",
                        format_version=2,
                        counts={},
                        conflicts=[],
                    )
                ),
            ),
        ):
            response = client.post(
                "/api/data-transfer/import",
                files={"file": ("pkg.zip", b"PK\x03\x04fake", "application/zip")},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["scan_id"] == "scan-1"
        assert body["package_type"] == "full"

    @pytest.mark.asyncio
    async def test_upload_import_rejects_concurrent_job(self, client):
        with (
            patch.object(
                svc,
                "save_import_upload",
                new=AsyncMock(return_value="/tmp/data/imports/pending_scan.zip"),
            ),
            patch.object(
                svc,
                "scan_import_package",
                new=AsyncMock(
                    side_effect=svc.InvalidInputError(
                        "A data import job is already queued or running"
                    )
                ),
            ),
        ):
            response = client.post(
                "/api/data-transfer/import",
                files={"file": ("pkg.zip", b"PK\x03\x04fake", "application/zip")},
            )

        assert response.status_code == 400
        assert "already" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_import_status_returns_summary(self, client):
        state = _state_row(
            "import",
            stage="done",
            result={
                "imported": {"source": 2},
                "skipped": {"note": 1},
                "warnings": ["w"],
            },
        )
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(
                svc.CommandService,
                "get_command_status",
                new=AsyncMock(return_value={"status": "completed"}),
            ),
        ):
            response = client.get("/api/data-transfer/import/status")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert body["summary"]["imported"] == {"source": 2}
        assert body["summary"]["warnings"] == ["w"]


class TestQueuedStateReset:
    """start/execute 的 queued 写入必须清掉上一个任务的 command_id/result，
    否则任务进程接手前状态接口会拿旧任务答 completed 并附上旧汇总。"""

    @staticmethod
    def _reset_state_row(kind: str, message: str) -> list:
        # UPSERT 落库后的行：重置让 command_id/result 为空
        return [
            {
                "id": f"data_transfer_state:{kind}",
                "kind": kind,
                "command_id": None,
                "progress": {
                    "stage": "queued",
                    "percent": 0,
                    "message": message,
                    "error": None,
                },
                "result": None,
            }
        ]

    @staticmethod
    def _assert_upsert_resets(commands_repo) -> None:
        upsert_sqls = [str(c.args[0]) for c in commands_repo.call_args_list]
        assert upsert_sqls
        assert all(
            "command_id = NONE" in sql and "result = NONE" in sql for sql in upsert_sqls
        )

    @pytest.mark.asyncio
    async def test_start_export_clears_previous_command_and_result(self, client):
        commands_repo = AsyncMock(return_value=[])
        with (
            patch.object(
                svc,
                "repo_query",
                new=AsyncMock(
                    side_effect=[
                        [],  # _reject_concurrent
                        self._reset_state_row("export", "Export queued"),
                    ]
                ),
            ),
            patch("commands.data_transfer_commands.repo_query", commands_repo),
            patch.object(
                svc.CommandService,
                "submit_command_job",
                new=AsyncMock(return_value="command:new"),
            ),
        ):
            response = client.post("/api/data-transfer/export")
            status = client.get("/api/data-transfer/export/status")

        assert response.status_code == 200
        self._assert_upsert_resets(commands_repo)
        assert status.status_code == 200
        body = status.json()
        assert body["status"] == "queued"
        # 响应模型总带这两个键；重置后必须是 None（不带旧任务的汇总）
        assert body["summary"] is None
        assert body["command_id"] is None

    @pytest.mark.asyncio
    async def test_execute_import_clears_previous_command_and_result(
        self, client, tmp_path
    ):
        zip_path = tmp_path / svc.PENDING_SCAN_ZIP_NAME
        zip_path.write_bytes(b"PK\x03\x04fake")
        sidecar = {
            "scan_id": "scan-1",
            "package_sha256": svc._file_sha256(str(zip_path)),
        }
        (tmp_path / svc.PENDING_SCAN_SIDECAR_NAME).write_text(json.dumps(sidecar))

        commands_repo = AsyncMock(return_value=[])
        with (
            patch.object(svc, "IMPORTS_FOLDER", new=str(tmp_path)),
            patch.object(
                svc,
                "repo_query",
                new=AsyncMock(
                    side_effect=[
                        [],  # _reject_concurrent
                        self._reset_state_row("import", "Import queued"),
                    ]
                ),
            ),
            patch("commands.data_transfer_commands.repo_query", commands_repo),
            patch.object(
                svc.CommandService,
                "submit_command_job",
                new=AsyncMock(return_value="command:new"),
            ),
        ):
            response = client.post(
                "/api/data-transfer/import/execute", json={"scan_id": "scan-1"}
            )
            status = client.get("/api/data-transfer/import/status")

        assert response.status_code == 200
        self._assert_upsert_resets(commands_repo)
        assert status.status_code == 200
        body = status.json()
        assert body["status"] == "queued"
        assert body["summary"] is None
        assert body["command_id"] is None


class TestSaveImportUpload:
    @pytest.mark.asyncio
    async def test_streams_upload_to_imports_folder(self, tmp_path):
        payload = b"PK\x03\x04" + b"x" * 100
        upload = UploadFile(
            file=io.BytesIO(payload), filename="pkg.zip", size=len(payload)
        )
        with patch.object(svc, "IMPORTS_FOLDER", new=str(tmp_path)):
            path = await svc.save_import_upload(upload)

        assert path.startswith(str(tmp_path))
        assert path.endswith(".zip")
        with open(path, "rb") as f:
            assert f.read() == payload

    @pytest.mark.asyncio
    async def test_rejects_non_zip_and_empty(self, tmp_path):
        bad = UploadFile(file=io.BytesIO(b"x"), filename="pkg.tar", size=1)
        empty = UploadFile(file=io.BytesIO(b""), filename="pkg.zip", size=0)
        with patch.object(svc, "IMPORTS_FOLDER", new=str(tmp_path)):
            with pytest.raises(svc.InvalidInputError):
                await svc.save_import_upload(bad)
            with pytest.raises(svc.InvalidInputError):
                await svc.save_import_upload(empty)
        assert list(tmp_path.iterdir()) == []


class TestDeleteExportPackage:
    @pytest.mark.asyncio
    async def test_deletes_package_and_resets_state(self, tmp_path):
        exports = tmp_path / "exports"
        exports.mkdir()
        package = exports / "pkg.zip"
        package.write_bytes(b"zip")
        state = _state_row(
            "export",
            result={"package_path": str(package), "package_filename": "pkg.zip"},
        )
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(svc, "EXPORTS_FOLDER", new=str(exports)),
            patch.object(svc, "repo_upsert", new=AsyncMock()),
        ):
            deleted = await svc.delete_export_package()

        assert deleted is True
        assert not package.exists()

    @pytest.mark.asyncio
    async def test_refuses_paths_outside_exports_folder(self, tmp_path):
        outside = tmp_path / "outside.zip"
        outside.write_bytes(b"zip")
        state = _state_row(
            "export",
            result={"package_path": str(outside), "package_filename": "outside.zip"},
        )
        with (
            patch.object(svc, "repo_query", new=AsyncMock(return_value=state)),
            patch.object(svc, "EXPORTS_FOLDER", new=str(tmp_path / "exports")),
            patch.object(svc, "repo_upsert", new=AsyncMock()),
        ):
            deleted = await svc.delete_export_package()

        assert deleted is False
        assert outside.exists()

    @pytest.mark.asyncio
    async def test_delete_endpoint_returns_bool(self, client, tmp_path):
        with patch.object(
            svc, "delete_export_package", new=AsyncMock(return_value=True)
        ):
            response = client.delete("/api/data-transfer/export/package")

        assert response.status_code == 200
        assert response.json() == {"deleted": True}
