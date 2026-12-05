"""Tests for /api/updates download, cancel and open endpoints.

All downloads run against httpx.MockTransport (no network) and the opening of
the installer is replaced by a recording stub (the real `open` is never
called). The updates folder is pinned to tmp_path via
OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR.

Download tests must use `with TestClient(app) as client:` so the background
download task keeps running on the portal's event loop between requests.
"""

import asyncio
import hashlib
import sys
import time
from collections import namedtuple
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

import api.desktop_update_service as svc

PAYLOAD = bytes(range(256)) * 4096  # 1 MiB
CHUNK = 128 * 1024
FINAL_NAME = "OpenNotebook-1.15.1-macos-x86_64.dmg"
USE_DIGEST = object()  # sentinel: compute the real payload digest

_disk_usage = namedtuple("_disk_usage", ["total", "used", "free"])


@pytest.fixture(autouse=True)
def _reset_state():
    svc.reset_state()
    yield
    svc.reset_state()


@pytest.fixture
def client(_reset_state, monkeypatch):
    from api import main as api_main
    from api.command_service import CommandService

    monkeypatch.setattr(api_main, "_run_database_migrations", AsyncMock())
    monkeypatch.setattr(
        CommandService, "recover_stale_commands", AsyncMock(return_value=0)
    )
    with TestClient(api_main.app) as test_client:
        yield test_client


@pytest.fixture
def desktop_env(monkeypatch):
    monkeypatch.setenv("OPEN_NOTEBOOK_DESKTOP", "1")
    monkeypatch.setattr(svc, "get_app_version", lambda: "1.15.0")
    monkeypatch.setattr(svc, "macos_arch", lambda: "x86_64")
    # Small read chunks so several progress updates land while downloading.
    monkeypatch.setattr(svc, "DOWNLOAD_CHUNK_BYTES", CHUNK)


@pytest.fixture
def updates_dir(tmp_path, monkeypatch):
    path = tmp_path / "updates"
    monkeypatch.setenv("OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR", str(path))
    return path


def _asset(version="1.15.1", arch="x86_64", size=None, url=None, sha256=USE_DIGEST):
    if sha256 is USE_DIGEST:
        sha256 = hashlib.sha256(PAYLOAD).hexdigest()
    if size is None:
        size = len(PAYLOAD)
    if url is None:
        url = (
            "https://github.com/Genmer/open-notebook/releases/download/"
            f"v{version}/OpenNotebook-{version}-macos-{arch}.dmg"
        )
    return svc.ReleaseAsset(
        name=f"OpenNotebook-{version}-macos-{arch}.dmg",
        size=size,
        url=url,
        sha256=sha256,
    )


def _release(version="1.15.1", assets=None):
    if assets is None:
        assets = (_asset(version=version),)
    return svc.ReleaseInfo(
        version=version,
        url=f"https://github.com/Genmer/open-notebook/releases/tag/v{version}",
        assets=assets,
    )


def _mock_transport(monkeypatch, handler):
    monkeypatch.setattr(
        svc,
        "new_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _payload_handler(requests_seen, chunk_delay=0.0, payload=PAYLOAD):
    async def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))

        async def stream():
            for i in range(0, len(payload), CHUNK):
                await asyncio.sleep(chunk_delay)
                yield payload[i : i + CHUNK]

        return httpx.Response(200, content=stream())

    return handler


def _await_state(client, *states, timeout=10.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get("/api/updates/download").json()
        if last["state"] in states:
            return last
        time.sleep(0.02)
    raise AssertionError(f"download never reached {states}; last={last}")


def _check_and_start(client, monkeypatch, assets=None):
    monkeypatch.setattr(
        svc, "fetch_latest_release", AsyncMock(return_value=_release(assets=assets))
    )
    check = client.get("/api/updates/check")
    assert check.json()["has_update"] is True
    return client.post("/api/updates/download")


class TestDownloadSuccess:
    def test_download_completes_and_lands_on_disk(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        requests_seen: list[str] = []
        _mock_transport(monkeypatch, _payload_handler(requests_seen, chunk_delay=0.01))
        started = _check_and_start(client, monkeypatch)

        assert started.status_code == 202
        seen_loaded = [started.json()["loaded"]]
        status = started.json()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = client.get("/api/updates/download").json()
            seen_loaded.append(status["loaded"])
            if status["state"] in ("ready", "failed"):
                break
            time.sleep(0.02)

        assert status["state"] == "ready"
        assert status["version"] == "1.15.1"
        assert status["loaded"] == len(PAYLOAD)
        assert status["total"] == len(PAYLOAD)
        assert status["error"] is None
        # Progress never goes backwards.
        assert seen_loaded == sorted(seen_loaded)
        final = updates_dir / FINAL_NAME
        assert final.read_bytes() == PAYLOAD
        assert not list(updates_dir.glob("*.part"))
        assert requests_seen == [_asset().url]
        # 落盘的只有下载目录里的安装包本体，没有任何旁路文件
        assert [p.name for p in sorted(updates_dir.iterdir())] == [FINAL_NAME]

    def test_concurrent_start_conflicts_and_fetches_once(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        requests_seen: list[str] = []
        _mock_transport(monkeypatch, _payload_handler(requests_seen, chunk_delay=0.05))
        started = _check_and_start(client, monkeypatch)
        assert started.status_code == 202

        second = client.post("/api/updates/download")
        assert second.status_code == 409
        assert len(requests_seen) == 1

        _await_state(client, "ready")

    def test_cancel_running_download(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        requests_seen: list[str] = []
        _mock_transport(monkeypatch, _payload_handler(requests_seen, chunk_delay=0.05))
        started = _check_and_start(client, monkeypatch)
        assert started.status_code == 202

        cancelled = client.post("/api/updates/download/cancel")
        assert cancelled.status_code == 200
        body = cancelled.json()
        assert body["state"] == "cancelled"
        assert not (updates_dir / f"{FINAL_NAME}.part").exists()
        assert not (updates_dir / FINAL_NAME).exists()

    def test_read_error_mid_transfer_fails_as_network(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        requests_seen: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            requests_seen.append(str(request.url))

            async def stream():
                yield PAYLOAD[:CHUNK]
                await asyncio.sleep(0.05)
                raise httpx.ReadError("connection dropped", request=request)

            return httpx.Response(200, content=stream())

        _mock_transport(monkeypatch, handler)
        started = _check_and_start(client, monkeypatch)
        assert started.status_code == 202

        body = _await_state(client, "failed")
        assert body["error"] == "network"
        assert not (updates_dir / f"{FINAL_NAME}.part").exists()
        assert not (updates_dir / FINAL_NAME).exists()

    def test_checksum_mismatch_fails_and_cleans_directory(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        _mock_transport(monkeypatch, _payload_handler([]))
        started = _check_and_start(
            client, monkeypatch, assets=(_asset(sha256="b" * 64),)
        )
        assert started.status_code == 202

        body = _await_state(client, "failed")
        assert body["error"] == "checksumMismatch"
        assert list(updates_dir.iterdir()) == []


class TestPreflights:
    def test_insufficient_disk_space_fails_without_network(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        monkeypatch.setattr(svc.shutil, "disk_usage", lambda path: _disk_usage(0, 0, 0))
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        started = _check_and_start(client, monkeypatch)
        assert started.status_code == 202

        body = _await_state(client, "failed")
        assert body["error"] == "diskSpace"
        client_factory.assert_not_called()
        assert not (updates_dir / f"{FINAL_NAME}.part").exists()

    def test_asset_without_digest_fails_without_network(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = _check_and_start(client, monkeypatch, assets=(_asset(sha256=None),))

        assert response.status_code == 202
        body = response.json()
        assert body["state"] == "failed"
        assert body["error"] == "checksumMismatch"
        client_factory.assert_not_called()

    def test_oversized_declared_size_is_refused(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = _check_and_start(
            client, monkeypatch, assets=(_asset(size=svc.MAX_INSTALLER_BYTES + 1),)
        )

        assert response.status_code == 202
        body = response.json()
        assert body["state"] == "failed"
        assert body["error"] == "unexpectedDownload"
        client_factory.assert_not_called()

    def test_download_without_applicable_asset_is_422(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = _check_and_start(client, monkeypatch, assets=(_asset(arch="arm64"),))

        assert response.status_code == 422
        client_factory.assert_not_called()

    def test_download_without_any_check_is_422(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = client.post("/api/updates/download")

        assert response.status_code == 422
        client_factory.assert_not_called()

    def test_asset_name_with_path_segments_is_never_selected(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        evil = svc.ReleaseAsset(
            name="../../evil.dmg",
            size=1024,
            url="https://github.com/Genmer/open-notebook/releases/download/v1.15.1/evil.dmg",
            sha256="a" * 64,
        )
        monkeypatch.setattr(
            svc,
            "fetch_latest_release",
            AsyncMock(return_value=_release(assets=(evil,))),
        )
        check = client.get("/api/updates/check")
        assert check.json()["asset"] is None
        assert check.json()["error"] == "noAsset"

        response = client.post("/api/updates/download")

        assert response.status_code == 422
        client_factory.assert_not_called()
        assert list(updates_dir.iterdir()) == []


class TestUrlValidation:
    def test_non_https_start_url_is_rejected(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        requests_seen: list[str] = []
        _mock_transport(monkeypatch, _payload_handler(requests_seen))
        insecure = _asset(url=_asset().url.replace("https://", "http://"))
        started = _check_and_start(client, monkeypatch, assets=(insecure,))
        assert started.status_code == 202

        body = _await_state(client, "failed")
        assert body["error"] == "unexpectedDownload"
        assert requests_seen == []
        assert not (updates_dir / f"{FINAL_NAME}.part").exists()

    def test_redirect_off_allowlist_is_rejected(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        requests_seen: list[str] = []
        evil_url = "https://evil.example.com/OpenNotebook-1.15.1-macos-x86_64.dmg"

        async def handler(request: httpx.Request) -> httpx.Response:
            requests_seen.append(str(request.url))
            return httpx.Response(302, headers={"location": evil_url})

        _mock_transport(monkeypatch, handler)
        started = _check_and_start(client, monkeypatch)
        assert started.status_code == 202

        body = _await_state(client, "failed")
        assert body["error"] == "unexpectedDownload"
        assert requests_seen == [_asset().url]
        assert evil_url not in requests_seen  # 坏地址一跳都没发出去
        assert not (updates_dir / f"{FINAL_NAME}.part").exists()

    def test_url_with_credentials_or_port_is_rejected(self, desktop_env):
        with pytest.raises(svc.UpdateCheckError) as excinfo:
            svc.validate_download_url("https://user:pass@github.com/x.dmg")
        assert excinfo.value.reason == "unexpectedDownload"
        with pytest.raises(svc.UpdateCheckError) as excinfo:
            svc.validate_download_url("https://github.com:8443/x.dmg")
        assert excinfo.value.reason == "unexpectedDownload"
        with pytest.raises(svc.UpdateCheckError) as excinfo:
            svc.validate_download_url("https://evil.example.com/x.dmg")
        assert excinfo.value.reason == "unexpectedDownload"
        svc.validate_download_url("https://release-assets.githubusercontent.com/x.dmg")
        svc.validate_download_url("https://github.com:443/x.dmg")


class TestUnsupported:
    def test_download_in_non_desktop_mode_is_422(
        self, client, monkeypatch, updates_dir
    ):
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        client_factory = Mock()
        monkeypatch.setattr(svc, "new_http_client", client_factory)
        response = client.post("/api/updates/download")

        assert response.status_code == 422
        client_factory.assert_not_called()
        assert not updates_dir.exists()

    def test_status_in_non_desktop_mode_is_idle(self, client, monkeypatch, updates_dir):
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        body = client.get("/api/updates/download").json()

        assert body == {
            "supported": False,
            "state": "idle",
            "version": None,
            "loaded": 0,
            "total": 0,
            "error": None,
        }
        assert not updates_dir.exists()

    def test_cancel_in_non_desktop_mode_is_422(self, client, monkeypatch, updates_dir):
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        response = client.post("/api/updates/download/cancel")

        assert response.status_code == 422
        assert not updates_dir.exists()


class TestStartupCleanup:
    def test_cleanup_removes_part_files_and_old_installers(self, tmp_path):
        stale_part = tmp_path / "OpenNotebook-1.2.3-macos-x86_64.dmg.part"
        old_installer = tmp_path / "OpenNotebook-1.2.3-macos-x86_64.dmg"
        newer_installer = tmp_path / "OpenNotebook-2.0.0-macos-arm64.dmg"
        notes = tmp_path / "notes.part"
        for path in (stale_part, old_installer, newer_installer, notes):
            path.write_bytes(b"x")

        removed = svc.cleanup_update_dir(tmp_path, "1.15.0")

        assert not stale_part.exists()
        assert not old_installer.exists()
        assert "OpenNotebook-1.2.3-macos-x86_64.dmg.part" in removed
        assert "OpenNotebook-1.2.3-macos-x86_64.dmg" in removed
        assert newer_installer.exists()
        assert notes.exists()


class TestOpenInstaller:
    def _download_to_ready(self, client, desktop_env, updates_dir, monkeypatch):
        _mock_transport(monkeypatch, _payload_handler([]))
        started = _check_and_start(client, monkeypatch)
        assert started.status_code == 202
        body = _await_state(client, "ready")
        assert (updates_dir / FINAL_NAME).read_bytes() == PAYLOAD
        return body

    def test_open_before_download_conflicts(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        opener = Mock()
        monkeypatch.setattr(svc, "open_installer", opener)
        response = client.post("/api/updates/open")

        assert response.status_code == 409
        opener.assert_not_called()

    def test_open_after_download_calls_opener_with_absolute_path(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        self._download_to_ready(client, desktop_env, updates_dir, monkeypatch)
        opener = Mock()
        monkeypatch.setattr(svc, "open_installer", opener)
        response = client.post("/api/updates/open")

        assert response.status_code == 200
        assert response.json() == {"opened": True}
        opener.assert_called_once_with(updates_dir / FINAL_NAME)
        assert opener.call_args.args[0].is_absolute()

    def test_open_missing_file_marks_file_missing(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        self._download_to_ready(client, desktop_env, updates_dir, monkeypatch)
        (updates_dir / FINAL_NAME).unlink()
        opener = Mock()
        monkeypatch.setattr(svc, "open_installer", opener)
        response = client.post("/api/updates/open")

        assert response.status_code == 409
        opener.assert_not_called()
        status = client.get("/api/updates/download").json()
        assert status["state"] == "failed"
        assert status["error"] == "fileMissing"

    def test_open_tampered_file_fails_checksum_check(
        self, client, desktop_env, updates_dir, monkeypatch
    ):
        self._download_to_ready(client, desktop_env, updates_dir, monkeypatch)
        (updates_dir / FINAL_NAME).write_bytes(b"tampered")
        opener = Mock()
        monkeypatch.setattr(svc, "open_installer", opener)
        response = client.post("/api/updates/open")

        assert response.status_code == 409
        opener.assert_not_called()
        assert not (updates_dir / FINAL_NAME).exists()
        status = client.get("/api/updates/download").json()
        assert status["state"] == "failed"
        assert status["error"] == "checksumMismatch"

    def test_open_in_non_desktop_mode_is_rejected(
        self, client, monkeypatch, updates_dir
    ):
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        opener = Mock()
        monkeypatch.setattr(svc, "open_installer", opener)
        response = client.post("/api/updates/open")

        assert response.status_code == 422
        opener.assert_not_called()
        assert not updates_dir.exists()

    def test_open_on_non_macos_is_rejected(self, client, desktop_env, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        opener = Mock()
        monkeypatch.setattr(svc, "open_installer", opener)
        response = client.post("/api/updates/open")

        assert response.status_code == 422
        opener.assert_not_called()


class TestCancelWithoutTask:
    def test_cancel_with_no_task_returns_current_status(
        self, client, desktop_env, updates_dir
    ):
        response = client.post("/api/updates/download/cancel")

        assert response.status_code == 200
        assert response.json()["state"] == "idle"
