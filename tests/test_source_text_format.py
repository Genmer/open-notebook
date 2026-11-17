"""Text-paste source save-format (txt/md) coverage.

Covers the three touch points of the format selector:
- `_build_content_state` forwards text_format into the processing state
- `save_source` derives a clean `asset.filename` from title + format
- the download endpoints synthesize a file response for text sources
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.models import SourceCreate
from api.routers.sources import _build_content_state, _is_source_file_available
from open_notebook.domain.notebook import Source
from open_notebook.graphs.source import _text_filename


@pytest.mark.asyncio
async def test_build_content_state_forwards_text_format():
    data = SourceCreate(type="text", content="hello", text_format="md")
    state = await _build_content_state(data, None)
    assert state["content"] == "hello"
    assert state["text_format"] == "md"


@pytest.mark.asyncio
async def test_build_content_state_text_format_optional():
    data = SourceCreate(type="text", content="hello")
    state = await _build_content_state(data, None)
    assert "text_format" not in state


@pytest.mark.asyncio
async def test_build_content_state_rejects_bad_format():
    with pytest.raises(Exception):
        # pydantic Literal validation must reject anything beyond txt/md
        SourceCreate(type="text", content="hello", text_format="exe")


def test_text_filename_sanitizes_title():
    cs = {"content": "x", "text_format": "md"}
    assert _text_filename(cs, "我的 项目/计划:版") == "我的 项目_计划_版.md"
    assert _text_filename({"content": "x"}, "T") == "T.txt"
    assert _text_filename({"content": "x", "text_format": "md"}, None) == "text.md"
    # upload/link flows (no raw content key) must not get a filename
    assert _text_filename({"file_path": "/tmp/a.pdf"}, "T") is None


def test_text_filename_caps_length():
    cs = {"content": "x", "text_format": "md"}
    name = _text_filename(cs, "长" * 100)
    assert name is not None
    assert name.endswith(".md")
    assert len(name) == 60 + len(".md")


def _text_source(filename="doc.md", full_text="# hi"):
    asset = SimpleNamespace(file_path=None, url=None, filename=filename)
    return SimpleNamespace(asset=asset, full_text=full_text)


@pytest.fixture
def client():
    return TestClient(app)


def test_download_synthesizes_text_file(client):
    source = _text_source("doc.md", "# hi")
    with patch("api.routers.sources.Source.get", new=AsyncMock(return_value=source)):
        resp = client.get("/api/sources/source:1/download")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    assert "doc.md" in resp.headers["content-disposition"]
    assert resp.text == "# hi"


def test_head_download_ok_for_text_source(client):
    source = _text_source("doc.txt", "plain")
    with patch("api.routers.sources.Source.get", new=AsyncMock(return_value=source)):
        resp = client.head("/api/sources/source:1/download")
    assert resp.status_code == 200


def test_download_still_404_for_fileless_legacy_text_source(client):
    # Old text sources (created before the selector) have no asset.filename:
    # they must keep 404ing instead of serving an empty synthesized file.
    source = _text_source(filename=None, full_text="legacy")
    with patch("api.routers.sources.Source.get", new=AsyncMock(return_value=source)):
        resp = client.get("/api/sources/source:1/download")
    assert resp.status_code == 404


def test_file_available_flag_for_text_sources():
    assert _is_source_file_available(_text_source("a.md", "x")) is True
    assert _is_source_file_available(_text_source(None, "x")) is None
    assert _is_source_file_available(_text_source("a.md", "")) is None
    assert _is_source_file_available(MagicMock(asset=None)) is None


@pytest.mark.asyncio
@patch("api.routers.sources.CommandService.submit_command_job", new_callable=AsyncMock)
@patch("api.routers.sources.Source.add_to_notebook", new_callable=AsyncMock)
@patch("api.routers.sources.Notebook.get", new_callable=AsyncMock)
async def test_multipart_form_parses_text_format(
    mock_nb_get, mock_add_nb, mock_submit, client
):
    """The multipart whitelist in parse_source_form_data must forward
    text_format; a regression here silently saves every text source as .txt."""
    mock_nb_get.return_value = MagicMock()
    mock_submit.return_value = "command:123"

    saved = {}

    async def capture_save(self_source):
        saved["source"] = self_source
        self_source.id = "source:fake"
        self_source.command = None

    # async path: capture the content_state handed to the processing command
    submitted = {}

    async def fake_submit(*args, **kwargs):
        submitted["payload"] = args[2] if len(args) > 2 else kwargs
        return "command:123"

    mock_submit.side_effect = fake_submit

    with patch.object(Source, "save", autospec=True, side_effect=capture_save):
        resp = client.post(
            "/api/sources",
            data={
                "type": "text",
                "content": "hello",
                "title": "Doc",
                "text_format": "md",
                "notebooks": "[]",
                "async_processing": "true",
            },
        )

    assert resp.status_code == 200
    payload = submitted["payload"]
    content_state = payload["content_state"]
    assert content_state["text_format"] == "md"
