"""Tests for the ruankao essay structure API (识别存储 + 重新识别).

Fake store pattern follows tests/test_source_annotations_api.py: the SQL
surface (repo_query) runs in-memory so pydantic validation, the service
branching and router mapping all execute for real.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from surrealdb import RecordID

from api.main import app

SOURCE_ID = "source:essay1"
SOURCE_RECORD = RecordID("source", "essay1")

_FILLER = (
    "本文围绕系统项目管理与实践展开论述，覆盖立项计划执行监控收尾过程组的关键要点。"
)


def _para(target_len: int, prefix: str = "") -> str:
    body = prefix + _FILLER
    while len(body) < target_len:
        body += _FILLER
    return body[:target_len]


def build_essay_text() -> str:
    return "\n".join(
        [
            ("【摘要】" + _para(230) + "关键词：进度；成本")[:250],
            _para(420, prefix="针对第一问，"),
            _para(200, prefix="关于第二问的实践，"),
            _para(450, prefix="首先，"),
            _para(450, prefix="其次，"),
            _para(450, prefix="最后，"),
            _para(380, prefix="综上所述，"),
        ]
    )


def build_plain_text() -> str:
    return "\n".join(_para(400) for _ in range(6))


class FakeStructureStore:
    # fixture 里按用例覆写的 Source.get 替身（声明给 mypy）
    source_stub: AsyncMock

    def __init__(self):
        self.rows: dict = {}
        self.source_stub = AsyncMock()

    async def query(self, sql, params=None):
        params = params or {}
        if sql.startswith("SELECT * FROM ruankao_essay_structure WHERE source"):
            rows = [
                dict(r)
                for r in self.rows.values()
                if str(r["source"]) == str(params["source_id"])
            ]
            return rows
        if sql.startswith("SELECT id FROM ruankao_essay_structure WHERE source"):
            rows = [
                {"id": r["id"]}
                for r in self.rows.values()
                if str(r["source"]) == str(params["source_id"])
            ]
            return rows
        if sql.startswith("UPDATE $id SET sections"):
            rid = str(params["id"])
            row = self.rows[rid]
            row["sections"] = params["sections"]
            row["confidence"] = params["confidence"]
            row["updated"] = datetime.now(timezone.utc)
            return []
        if sql.startswith("CREATE ruankao_essay_structure SET"):
            rid = f"ruankao_essay_structure:{uuid4().hex[:10]}"
            now = datetime.now(timezone.utc)
            self.rows[rid] = {
                "id": rid,
                "source": params["source_id"],
                "sections": params["sections"],
                "confidence": params["confidence"],
                "created": now,
                "updated": now,
            }
            return []
        if sql.startswith("DELETE ruankao_essay_structure WHERE source"):
            for rid in [
                r["id"]
                for r in self.rows.values()
                if str(r["source"]) == str(params["source_id"])
            ]:
                self.rows.pop(rid, None)
            return []
        raise AssertionError(f"Unexpected query: {sql[:160]!r}")

    def structure_rows(self):
        return list(self.rows.values())


@pytest.fixture
def store(monkeypatch):
    fake = FakeStructureStore()
    monkeypatch.setattr(
        "open_notebook.domain.ruankao_essay_structure_record.repo_query", fake.query
    )
    source = SimpleNamespace(id=SOURCE_ID, full_text=build_essay_text())
    fake.source_stub = AsyncMock(return_value=source)
    monkeypatch.setattr(
        "api.ruankao_essay_structure_service.Source",
        SimpleNamespace(get=fake.source_stub),
    )
    return fake


@pytest.fixture
def client(store):
    return TestClient(app, raise_server_exceptions=False)


class TestGet:
    def test_get_unanalyzed_source(self, client):
        resp = client.get(f"/api/ruankao/essay-structure?source_id={SOURCE_ID}")
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "source_id": SOURCE_ID,
            "analyzed": False,
            "is_essay": False,
            "overall_confidence": None,
            "sections": [],
            "created": None,
            "updated": None,
        }

    def test_get_analyzed_source(self, client, store):
        client.post(
            "/api/ruankao/essay-structure/analyze", json={"source_id": SOURCE_ID}
        )
        resp = client.get(f"/api/ruankao/essay-structure?source_id={SOURCE_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["analyzed"] is True
        assert body["is_essay"] is True
        assert body["overall_confidence"] > 0.5
        assert len(body["sections"]) == 7
        assert body["created"] and body["updated"]

    def test_get_rejects_bad_source_id(self, client):
        assert (
            client.get(
                "/api/ruankao/essay-structure?source_id=not-a-record"
            ).status_code
            == 400
        )
        assert (
            client.get("/api/ruankao/essay-structure?source_id=note:x").status_code
            == 400
        )


class TestAnalyze:
    def test_post_essay_stores_sections_with_code_point_offsets(self, client, store):
        text = build_essay_text()
        resp = client.post(
            "/api/ruankao/essay-structure/analyze", json={"source_id": SOURCE_ID}
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["analyzed"] is True
        assert body["is_essay"] is True
        # offset 口径：切片重切回原文且缝隙只含空白
        prev_end = 0
        for sec in body["sections"]:
            assert text[sec["start_offset"] : sec["end_offset"]].strip()
            assert sec["char_count"] == sec["end_offset"] - sec["start_offset"]
            gap = text[prev_end : sec["start_offset"]]
            assert gap == "" or gap.isspace()
            prev_end = sec["end_offset"]
        assert len(store.structure_rows()) == 1

    def test_post_is_idempotent_single_row(self, client, store):
        for _ in range(2):
            resp = client.post(
                "/api/ruankao/essay-structure/analyze", json={"source_id": SOURCE_ID}
            )
            assert resp.status_code == 200
        assert len(store.structure_rows()) == 1

    def test_post_non_essay_stores_nothing_and_deletes_stale_row(self, client, store):
        # 先识别为论文，再把全文换成普通文本重复识别
        client.post(
            "/api/ruankao/essay-structure/analyze", json={"source_id": SOURCE_ID}
        )
        assert len(store.structure_rows()) == 1
        store.source_stub.return_value = SimpleNamespace(
            id=SOURCE_ID, full_text=build_plain_text()
        )
        resp = client.post(
            "/api/ruankao/essay-structure/analyze", json={"source_id": SOURCE_ID}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["analyzed"] is False
        assert body["is_essay"] is False
        assert body["sections"] == []
        assert store.structure_rows() == []

    def test_post_missing_source_404(self, client, store):
        from open_notebook.exceptions import NotFoundError

        store.source_stub.side_effect = NotFoundError("no such source")
        resp = client.post(
            "/api/ruankao/essay-structure/analyze",
            json={"source_id": "source:missing"},
        )
        assert resp.status_code == 404

    def test_post_invalid_source_id_400(self, client):
        assert (
            client.post(
                "/api/ruankao/essay-structure/analyze", json={"source_id": "junk"}
            ).status_code
            == 400
        )

    def test_post_source_without_full_text_is_non_essay(self, client, store):
        store.source_stub.return_value = SimpleNamespace(id=SOURCE_ID, full_text=None)
        resp = client.post(
            "/api/ruankao/essay-structure/analyze", json={"source_id": SOURCE_ID}
        )
        assert resp.status_code == 200
        assert resp.json()["is_essay"] is False
        assert store.structure_rows() == []
