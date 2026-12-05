"""Tests for /api/updates/check (api/routers/desktop_updates.py + api/desktop_update_service.py).

GitHub access is stubbed at svc.fetch_latest_release (or via MockTransport for the
low-level mapping tests); no network, no database. The updates folder is pinned
to tmp_path via OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR so the real
~/Library/Application Support/OpenNotebook/ is never touched.
"""

import sys
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

import api.desktop_update_service as svc
from open_notebook.exceptions import InvalidInputError

UNSUPPORTED_BODY = {
    "supported": False,
    "current_version": None,
    "latest_version": None,
    "has_update": False,
    "release_url": None,
    "asset": None,
    "error": None,
    "checked_at": None,
}


@pytest.fixture(autouse=True)
def _reset_state():
    svc.reset_state()
    yield
    svc.reset_state()


@pytest.fixture
def client(_reset_state, monkeypatch):
    # Real app (real exception handlers, auth middleware disabled by conftest)
    # with the DB-touching lifespan hooks stubbed out.
    from api import main as api_main
    from api.command_service import CommandService

    monkeypatch.setattr(api_main, "_run_database_migrations", AsyncMock())
    monkeypatch.setattr(
        CommandService, "recover_stale_commands", AsyncMock(return_value=0)
    )
    with TestClient(api_main.app) as test_client:
        yield test_client


@pytest.fixture
def desktop_env(monkeypatch, tmp_path):
    monkeypatch.setenv("OPEN_NOTEBOOK_DESKTOP", "1")
    monkeypatch.setenv("OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR", str(tmp_path / "updates"))
    monkeypatch.setattr(svc, "get_app_version", lambda: "1.15.0")
    monkeypatch.setattr(svc, "macos_arch", lambda: "x86_64")


def _release(version="1.15.1", assets=None):
    if assets is None:
        assets = (
            svc.ReleaseAsset(
                name=f"OpenNotebook-{version}-macos-x86_64.dmg",
                size=266338304,
                url=(
                    "https://github.com/Genmer/open-notebook/releases/download/"
                    f"v{version}/OpenNotebook-{version}-macos-x86_64.dmg"
                ),
                sha256="a" * 64,
            ),
        )
    return svc.ReleaseInfo(
        version=version,
        url=f"https://github.com/Genmer/open-notebook/releases/tag/v{version}",
        assets=assets,
    )


class TestUnsupported:
    def test_non_desktop_mode_reports_unsupported(self, client, monkeypatch, tmp_path):
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        # 钉住更新目录：即使实现出了岔子也不许碰真实的应用数据目录
        pinned = tmp_path / "updates"
        monkeypatch.setenv("OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR", str(pinned))
        fetch = AsyncMock()
        monkeypatch.setattr(svc, "fetch_latest_release", fetch)
        response = client.get("/api/updates/check")

        assert response.status_code == 200
        assert response.json() == UNSUPPORTED_BODY
        fetch.assert_not_called()
        assert not pinned.exists()


class TestPickAsset:
    """附件落盘路径由 版本+架构 推导（installer_filename），危险名字绝不能被选中。"""

    @pytest.mark.parametrize(
        "name",
        [
            "../../evil.dmg",
            "sub/OpenNotebook-1.15.1-macos-x86_64.dmg",
            "/abs/OpenNotebook-1.15.1-macos-x86_64.dmg",
            "./OpenNotebook-1.15.1-macos-x86_64.dmg",
            "OpenNotebook-1.15.1-macos-x86_64.dmg ",
            "..\\OpenNotebook-1.15.1-macos-x86_64.dmg",
        ],
    )
    def test_name_with_path_segments_is_never_selected(self, name):
        asset = svc.ReleaseAsset(
            name=name, size=1, url="https://github.com/x", sha256=None
        )
        assert svc.pick_asset((asset,), "1.15.1", "x86_64") is None

    def test_exact_match_is_selected(self):
        asset = svc.ReleaseAsset(
            name="OpenNotebook-1.15.1-macos-x86_64.dmg",
            size=1,
            url="https://github.com/x",
            sha256=None,
        )
        assert svc.pick_asset((asset,), "1.15.1", "x86_64") is asset


class TestUpdateAvailable:
    def test_newer_release_reports_update(self, client, desktop_env, monkeypatch):
        monkeypatch.setattr(
            svc, "fetch_latest_release", AsyncMock(return_value=_release("1.15.1"))
        )
        response = client.get("/api/updates/check")

        assert response.status_code == 200
        body = response.json()
        assert body["supported"] is True
        assert body["current_version"] == "1.15.0"
        assert body["latest_version"] == "1.15.1"
        assert body["has_update"] is True
        assert body["asset"] == {
            "name": "OpenNotebook-1.15.1-macos-x86_64.dmg",
            "size": 266338304,
        }
        assert body["release_url"] == (
            "https://github.com/Genmer/open-notebook/releases/tag/v1.15.1"
        )
        assert body["error"] is None
        assert body["checked_at"] is not None

    @pytest.mark.parametrize("current", ["1.15.1", "1.16.0"])
    def test_current_or_newer_reports_no_update(
        self, client, desktop_env, monkeypatch, current
    ):
        monkeypatch.setattr(svc, "get_app_version", lambda: current)
        monkeypatch.setattr(
            svc, "fetch_latest_release", AsyncMock(return_value=_release("1.15.1"))
        )
        body = client.get("/api/updates/check").json()

        assert body["has_update"] is False
        assert body["latest_version"] == "1.15.1"
        assert body["asset"] is None
        assert body["error"] is None

    def test_release_without_mac_asset_reports_no_asset(
        self, client, desktop_env, monkeypatch
    ):
        assets = (
            svc.ReleaseAsset(
                name="OpenNotebook-1.15.1-linux.tar.gz",
                size=1024,
                url="https://github.com/Genmer/open-notebook/releases/download/v1.15.1/x.tar.gz",
                sha256=None,
            ),
        )
        monkeypatch.setattr(
            svc,
            "fetch_latest_release",
            AsyncMock(return_value=_release("1.15.1", assets=assets)),
        )
        body = client.get("/api/updates/check").json()

        assert body["has_update"] is True
        assert body["latest_version"] == "1.15.1"
        assert body["asset"] is None
        assert body["error"] == "noAsset"


class TestNoRelease:
    def test_missing_release_reports_no_release(self, client, desktop_env, monkeypatch):
        # GitHub answers 404 for a repository without releases.
        monkeypatch.setattr(svc, "fetch_latest_release", AsyncMock(return_value=None))
        response = client.get("/api/updates/check")

        assert response.status_code == 200
        body = response.json()
        assert body["has_update"] is False
        assert body["latest_version"] is None
        assert body["error"] == "noRelease"

    def test_unparseable_tag_reports_no_release(self, client, desktop_env, monkeypatch):
        monkeypatch.setattr(
            svc,
            "fetch_latest_release",
            AsyncMock(side_effect=svc.UpdateCheckError("noRelease")),
        )
        body = client.get("/api/updates/check").json()

        assert body["has_update"] is False
        assert body["latest_version"] is None
        assert body["error"] == "noRelease"


class TestTransportFailures:
    @pytest.mark.parametrize("reason", ["network", "rateLimited"])
    def test_failures_return_200_with_reason(
        self, client, desktop_env, monkeypatch, reason
    ):
        monkeypatch.setattr(
            svc,
            "fetch_latest_release",
            AsyncMock(side_effect=svc.UpdateCheckError(reason)),
        )
        response = client.get("/api/updates/check")

        assert response.status_code == 200
        assert response.status_code < 500
        assert response.json()["error"] == reason


class TestCheckCaching:
    def test_second_check_uses_cache(self, client, desktop_env, monkeypatch):
        fetch = AsyncMock(return_value=_release("1.15.1"))
        monkeypatch.setattr(svc, "fetch_latest_release", fetch)
        assert client.get("/api/updates/check").json()["has_update"] is True
        assert client.get("/api/updates/check").json()["has_update"] is True

        assert fetch.await_count == 1

    def test_refresh_forces_second_fetch(self, client, desktop_env, monkeypatch):
        fetch = AsyncMock(return_value=_release("1.15.1"))
        monkeypatch.setattr(svc, "fetch_latest_release", fetch)
        client.get("/api/updates/check")
        client.get("/api/updates/check", params={"refresh": "true"})

        assert fetch.await_count == 2


class TestRepositoryConfig:
    def test_invalid_repository_env_returns_400_without_transport(
        self, client, desktop_env, monkeypatch
    ):
        monkeypatch.setenv(
            "OPEN_NOTEBOOK_DESKTOP_UPDATE_REPOSITORY", "https://example.com/owner/repo"
        )
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = client.get("/api/updates/check")

        assert response.status_code == 400
        assert "detail" in response.json()
        client_factory.assert_not_called()

    def test_invalid_repository_error_propagates_uncached(
        self, client, desktop_env, monkeypatch
    ):
        def bad_repository():
            raise InvalidInputError("invalid update repository")

        monkeypatch.setattr(svc, "update_repository", bad_repository)
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = client.get("/api/updates/check")

        assert response.status_code == 400
        client_factory.assert_not_called()


class TestFetchLatestRelease:
    """Direct mapping tests of the GitHub call using MockTransport (no network)."""

    @staticmethod
    def _mock_client(monkeypatch, handler):
        monkeypatch.setattr(
            svc,
            "new_http_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    @staticmethod
    def _payload():
        return {
            "tag_name": "v1.15.1",
            "html_url": "https://github.com/Genmer/open-notebook/releases/tag/v1.15.1",
            "assets": [
                {
                    "name": "OpenNotebook-1.15.1-macos-x86_64.dmg",
                    "size": 266338304,
                    "browser_download_url": (
                        "https://github.com/Genmer/open-notebook/releases/download/"
                        "v1.15.1/OpenNotebook-1.15.1-macos-x86_64.dmg"
                    ),
                    "digest": "sha256:" + "c" * 64,
                }
            ],
        }

    @pytest.mark.asyncio
    async def test_maps_404_to_none(self, monkeypatch):
        self._mock_client(
            monkeypatch,
            lambda request: httpx.Response(404, json={"message": "Not Found"}),
        )
        assert await svc.fetch_latest_release("Genmer/open-notebook") is None

    @pytest.mark.asyncio
    async def test_maps_403_to_rate_limited(self, monkeypatch):
        self._mock_client(monkeypatch, lambda request: httpx.Response(403, json={}))

        with pytest.raises(svc.UpdateCheckError) as excinfo:
            await svc.fetch_latest_release("Genmer/open-notebook")
        assert excinfo.value.reason == "rateLimited"

    @pytest.mark.asyncio
    async def test_maps_429_to_rate_limited(self, monkeypatch):
        self._mock_client(monkeypatch, lambda request: httpx.Response(429, json={}))

        with pytest.raises(svc.UpdateCheckError) as excinfo:
            await svc.fetch_latest_release("Genmer/open-notebook")
        assert excinfo.value.reason == "rateLimited"

    @pytest.mark.asyncio
    async def test_maps_timeout_to_network(self, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=request)

        self._mock_client(monkeypatch, handler)

        with pytest.raises(svc.UpdateCheckError) as excinfo:
            await svc.fetch_latest_release("Genmer/open-notebook")
        assert excinfo.value.reason == "network"

    @pytest.mark.asyncio
    async def test_maps_5xx_to_network(self, monkeypatch):
        self._mock_client(monkeypatch, lambda request: httpx.Response(502))

        with pytest.raises(svc.UpdateCheckError) as excinfo:
            await svc.fetch_latest_release("Genmer/open-notebook")
        assert excinfo.value.reason == "network"

    @pytest.mark.asyncio
    async def test_maps_nightly_tag_to_no_release(self, monkeypatch):
        payload = self._payload()
        payload["tag_name"] = "nightly"
        self._mock_client(
            monkeypatch, lambda request: httpx.Response(200, json=payload)
        )

        with pytest.raises(svc.UpdateCheckError) as excinfo:
            await svc.fetch_latest_release("Genmer/open-notebook")
        assert excinfo.value.reason == "noRelease"

    @pytest.mark.asyncio
    async def test_parses_release_and_sends_expected_headers(self, monkeypatch):
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["headers"] = dict(request.headers)
            seen["url"] = str(request.url)
            return httpx.Response(200, json=self._payload())

        self._mock_client(monkeypatch, handler)
        release = await svc.fetch_latest_release("Genmer/open-notebook")

        assert release is not None
        assert release.version == "1.15.1"
        assert release.url == self._payload()["html_url"]
        assert release.assets[0].sha256 == "c" * 64
        assert release.assets[0].size == 266338304
        assert (
            seen["url"]
            == svc.GITHUB_API_BASE + "/repos/Genmer/open-notebook/releases/latest"
        )
        assert seen["headers"]["user-agent"] == svc.USER_AGENT
        assert seen["headers"]["x-github-api-version"] == "2022-11-28"
        assert "authorization" not in seen["headers"]

    @pytest.mark.asyncio
    async def test_sends_bearer_token_when_configured(self, monkeypatch):
        monkeypatch.setenv("OPEN_NOTEBOOK_GITHUB_TOKEN", "token-for-tests")
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers.get("authorization")
            return httpx.Response(200, json=self._payload())

        self._mock_client(monkeypatch, handler)
        await svc.fetch_latest_release("Genmer/open-notebook")

        assert seen["authorization"] == "Bearer token-for-tests"
