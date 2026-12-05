"""Tests for the desktop-mode /api/config contract and get_app_version().

Desktop mode must answer /api/config without touching the network (the
startup path used to block up to 10s on a GitHub version check). Zero
network, zero database, zero GUI: repo_query and get_latest_version_cached
are stubbed.
"""

import sys
import tomllib
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from open_notebook.desktop import DESKTOP_ENV_VAR
from open_notebook.utils.version_utils import get_app_version

REPO_ROOT = Path(__file__).resolve().parents[1]


def _pyproject_version() -> str:
    with open(REPO_ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


@pytest.fixture
def client():
    from api.main import app

    return TestClient(app)


@pytest.fixture
def healthy_db():
    with patch(
        "api.routers.config.repo_query",
        new=AsyncMock(return_value=[{"result": 1}]),
    ):
        yield


class TestDesktopModeConfig:
    def test_no_network_call_and_neutral_update_fields(
        self, monkeypatch, client, healthy_db
    ):
        monkeypatch.setenv(DESKTOP_ENV_VAR, "1")
        cached = AsyncMock()
        with patch("api.routers.config.get_latest_version_cached", new=cached):
            response = client.get("/api/config")

        assert response.status_code == 200
        body = response.json()
        assert set(body.keys()) == {"version", "latestVersion", "hasUpdate", "dbStatus"}
        assert body["latestVersion"] is None
        assert body["hasUpdate"] is False
        assert body["dbStatus"] == "online"
        assert body["version"] == _pyproject_version()
        cached.assert_not_awaited()

    def test_still_unauthenticated(self, monkeypatch, client, healthy_db):
        monkeypatch.setenv(DESKTOP_ENV_VAR, "1")
        assert client.get("/api/config").status_code == 200


class TestNonDesktopConfig:
    def test_version_check_still_runs(self, monkeypatch, client, healthy_db):
        monkeypatch.delenv(DESKTOP_ENV_VAR, raising=False)
        cached = AsyncMock(return_value=("9.9.9", True))
        with patch("api.routers.config.get_latest_version_cached", new=cached):
            response = client.get("/api/config")

        assert response.status_code == 200
        body = response.json()
        assert body["latestVersion"] == "9.9.9"
        assert body["hasUpdate"] is True
        cached.assert_awaited_once()

    def test_version_check_crash_does_not_break_endpoint(
        self, monkeypatch, client, healthy_db
    ):
        # 「版本检查绝不弄挂接口」的安全网：缓存层抛任何异常都只吞掉
        monkeypatch.delenv(DESKTOP_ENV_VAR, raising=False)
        cached = AsyncMock(side_effect=RuntimeError("boom"))
        with patch("api.routers.config.get_latest_version_cached", new=cached):
            response = client.get("/api/config")

        assert response.status_code == 200
        body = response.json()
        assert body["latestVersion"] is None
        assert body["hasUpdate"] is False
        assert body["dbStatus"] == "online"


class TestGetAppVersion:
    def test_source_run_reads_repo_pyproject(self):
        assert get_app_version() == _pyproject_version()

    def test_frozen_bundle_takes_priority(self, monkeypatch, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "open-notebook"\nversion = "9.9.9"\n', encoding="utf-8"
        )
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert get_app_version() == "9.9.9"

    def test_missing_files_returns_unknown(self, monkeypatch, tmp_path):
        # 两个候选路径都指向没有 pyproject.toml 的临时目录
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)
        fake_file = tmp_path / "a" / "b" / "version_utils.py"
        monkeypatch.setattr(
            "open_notebook.utils.version_utils.__file__", str(fake_file), raising=False
        )
        assert get_app_version() == "unknown"

    def test_meipass_without_pyproject_falls_back_to_repo(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert get_app_version() == _pyproject_version()

    def test_get_version_uses_app_version(self):
        from api.routers.config import get_version

        assert get_version() == _pyproject_version()
