"""Tests for the is_essay flag on the sources list/detail endpoints.

The rule engine itself is covered by test_ruankao_essay_structure.py; here we
verify the wiring: the list endpoint's length-band prefilter + in-memory
detection, and the detail endpoint computing directly from full_text.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from api.main import app
from open_notebook.domain.ruankao_essay_structure import PREFILTER_LEN_WINDOW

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


def _list_row(sid: str) -> dict:
    return {
        "id": sid,
        "title": f"src {sid}",
        "topics": [],
        "asset": None,
        "created": datetime(2026, 10, 1, tzinfo=timezone.utc),
        "updated": datetime(2026, 10, 1, tzinfo=timezone.utc),
        "command": None,
        "embedded": False,
        "insights_count": 0,
        "embedding_status": None,
    }


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


class TestListIsEssay:
    @pytest.mark.asyncio
    @patch("api.routers.sources.repo_query", new_callable=AsyncMock)
    async def test_essay_source_flagged_true(self, mock_query, client):
        essay = build_essay_text()

        async def fake_query(sql, params=None):
            if "string::len(full_text)" in sql:
                assert params["lo"] == PREFILTER_LEN_WINDOW[0]
                assert params["hi"] == PREFILTER_LEN_WINDOW[1]
                return [{"id": "source:essay", "full_text": essay}]
            return [_list_row("source:essay"), _list_row("source:plain")]

        mock_query.side_effect = fake_query
        resp = client.get("/api/sources")
        assert resp.status_code == 200, resp.text
        rows = resp.json()
        by_id = {r["id"]: r for r in rows}
        assert by_id["source:essay"]["is_essay"] is True
        assert by_id["source:plain"]["is_essay"] is False

    @pytest.mark.asyncio
    @patch("api.routers.sources.repo_query", new_callable=AsyncMock)
    async def test_plain_text_flagged_false(self, mock_query, client):
        async def fake_query(sql, params=None):
            if "string::len(full_text)" in sql:
                # 长度带内但内容不是论文：仍应为 False
                return [{"id": "source:plain", "full_text": _para(2400)}]
            return [_list_row("source:plain")]

        mock_query.side_effect = fake_query
        resp = client.get("/api/sources")
        assert resp.status_code == 200
        assert resp.json()[0]["is_essay"] is False

    @pytest.mark.asyncio
    @patch("api.routers.sources.repo_query", new_callable=AsyncMock)
    async def test_no_full_text_flagged_false(self, mock_query, client):
        async def fake_query(sql, params=None):
            if "string::len(full_text)" in sql:
                return []  # SQL 预筛已把无全文/超长带的行排除
            return [_list_row("source:nofulltext")]

        mock_query.side_effect = fake_query
        resp = client.get("/api/sources")
        assert resp.status_code == 200
        assert resp.json()[0]["is_essay"] is False

    @pytest.mark.asyncio
    @patch("api.routers.sources.repo_query", new_callable=AsyncMock)
    async def test_prefilter_failure_degrades_to_false(self, mock_query, client):
        async def fake_query(sql, params=None):
            if "string::len(full_text)" in sql:
                raise RuntimeError("prefilter exploded")
            return [_list_row("source:essay")]

        mock_query.side_effect = fake_query
        resp = client.get("/api/sources")
        assert resp.status_code == 200
        assert resp.json()[0]["is_essay"] is False


class TestDetailIsEssay:
    def _source(self, full_text):
        return SimpleNamespace(
            id="source:essay",
            title="真题",
            topics=[],
            asset=None,
            full_text=full_text,
            created=datetime(2026, 10, 1, tzinfo=timezone.utc),
            updated=datetime(2026, 10, 1, tzinfo=timezone.utc),
            command=None,
        )

    def _get(self, client, full_text):
        with (
            patch(
                "api.routers.sources.Source.get",
                new_callable=AsyncMock,
                return_value=self._source(full_text),
            ),
            patch("api.routers.sources._stamp_source_view", new_callable=AsyncMock),
            patch(
                "api.routers.sources._resolve_embedded_chunks",
                new_callable=AsyncMock,
                return_value=0,
            ),
            patch(
                "api.routers.sources._build_embedding_status",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "api.routers.sources.repo_query",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            return client.get("/api/sources/source:essay")

    def test_detail_essay_true(self, client):
        resp = self._get(client, build_essay_text())
        assert resp.status_code == 200, resp.text
        assert resp.json()["is_essay"] is True

    def test_detail_plain_false(self, client):
        resp = self._get(client, _para(2400))
        assert resp.status_code == 200
        assert resp.json()["is_essay"] is False

    def test_detail_no_full_text_false(self, client):
        resp = self._get(client, None)
        assert resp.status_code == 200
        assert resp.json()["is_essay"] is False
