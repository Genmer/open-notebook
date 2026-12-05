"""Desktop self-update service.

Checks GitHub Releases for a newer version, downloads and sha256-verifies the
macOS installer into the desktop updates folder, and hands the verified file
to the OS. Desktop mode only (open_notebook.desktop.updates_supported); all
state lives in this process's memory, nothing touches the database.

Module import has no side effects; the module-level functions listed in
reset_state()'s docstring are the seams tests replace.
"""

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from loguru import logger
from packaging.version import InvalidVersion

from open_notebook.desktop import (
    GITHUB_TOKEN_ENV_VAR,
    installer_filename,
    macos_arch,
    parse_version_triplet,
    update_repository,
    updates_dir,
    updates_supported,
)
from open_notebook.exceptions import (
    ConfigurationError,
    ConflictError,
    InvalidInputError,
)
from open_notebook.utils.version_utils import compare_versions, get_app_version

GITHUB_API_BASE = "https://api.github.com"
DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)
MAX_INSTALLER_BYTES = 2 * 1024**3  # 2 GiB
MIN_FREE_BYTES = 200 * 1024**2  # headroom for the disk-space preflight
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
CHECK_SUCCESS_TTL_SECONDS = 24 * 60 * 60
CHECK_FAILURE_TTL_SECONDS = 60 * 60
CHECK_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# 60s bounds the wait between stream chunks, not the download as a whole.
DOWNLOAD_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
USER_AGENT = "open-notebook-desktop"
CANCEL_WAIT_SECONDS = 2.0
PART_RE = re.compile(r"^OpenNotebook-\d+\.\d+\.\d+-macos-(?:x86_64|arm64)\.dmg\.part$")
INSTALLER_RE = re.compile(r"^OpenNotebook-(\d+\.\d+\.\d+)-macos-(?:x86_64|arm64)\.dmg$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    size: int
    url: str
    sha256: Optional[str]  # lowercase hex; None when GitHub omits a usable digest


@dataclass(frozen=True)
class ReleaseInfo:
    version: str  # without the leading v
    url: str  # html_url
    assets: "tuple[ReleaseAsset, ...]"


class UpdateCheckError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class _DownloadProgress:
    state: str = "idle"
    version: Optional[str] = None
    loaded: int = 0
    total: int = 0
    error: Optional[str] = None


# In-memory state; only touched from the event loop thread.
_check_lock = asyncio.Lock()
_start_lock = asyncio.Lock()
_check_cache: Optional[dict] = None
_check_cache_at: Optional[datetime] = None
_check_cache_success: bool = False
_cached_release: Optional[ReleaseInfo] = None
_download_state = _DownloadProgress()
_download_task: Optional["asyncio.Task[None]"] = None
_installer_digest: Optional[str] = None
_cleanup_done: bool = False


def new_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient()


async def _reject_unsafe_hop(request: httpx.Request) -> None:
    validate_download_url(str(request.url))


async def stream_remote_file(
    url: str, client: httpx.AsyncClient
) -> AsyncIterator[bytes]:
    # httpx only supports event hooks at client level; the hook runs before
    # every request including each redirect hop, so a redirected hop to a
    # non-allowlisted host never reaches the network.
    client.event_hooks = {"request": [_reject_unsafe_hop]}
    async with client.stream(
        "GET", url, follow_redirects=True, timeout=DOWNLOAD_TIMEOUT
    ) as response:
        if response.status_code != 200:
            raise UpdateCheckError("network")
        async for chunk in response.aiter_bytes(DOWNLOAD_CHUNK_BYTES):
            yield chunk


def open_installer(path: Path) -> None:
    # Fire and forget: Finder shows the dmg and the user drags it to /Applications.
    subprocess.Popen(
        ["open", str(path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def reset_state() -> None:
    """Clear all in-memory state, caches and locks. For tests only."""
    global _check_lock, _start_lock, _check_cache, _check_cache_at
    global _check_cache_success, _cached_release, _download_state
    global _download_task, _installer_digest, _cleanup_done
    _check_lock = asyncio.Lock()
    _start_lock = asyncio.Lock()
    _check_cache = None
    _check_cache_at = None
    _check_cache_success = False
    _cached_release = None
    _download_state = _DownloadProgress()
    _download_task = None
    _installer_digest = None
    _cleanup_done = False


# --- check for updates ------------------------------------------------------


def _unsupported_check_result() -> dict:
    return {
        "supported": False,
        "current_version": None,
        "latest_version": None,
        "has_update": False,
        "release_url": None,
        "asset": None,
        "error": None,
        "checked_at": None,
    }


def _check_result(
    current: Optional[str],
    latest: Optional[str],
    has_update: bool,
    release_url: Optional[str],
    asset: Optional[dict],
    error: Optional[str],
    checked_at: Optional[str],
) -> dict:
    return {
        "supported": True,
        "current_version": current,
        "latest_version": latest,
        "has_update": has_update,
        "release_url": release_url,
        "asset": asset,
        "error": error,
        "checked_at": checked_at,
    }


def _cached_check_result(force_refresh: bool) -> Optional[dict]:
    if _check_cache is None or force_refresh:
        return None
    assert _check_cache_at is not None
    ttl = timedelta(
        seconds=CHECK_SUCCESS_TTL_SECONDS
        if _check_cache_success
        else CHECK_FAILURE_TTL_SECONDS
    )
    if datetime.now(timezone.utc) - _check_cache_at >= ttl:
        return None
    return _check_cache


def _store_check_cache(result: dict, release: Optional[ReleaseInfo]) -> None:
    global _check_cache, _check_cache_at, _check_cache_success, _cached_release
    _check_cache = result
    _check_cache_at = datetime.now(timezone.utc)
    _check_cache_success = result["error"] is None
    if release is not None:
        _cached_release = release


async def check_for_update(force_refresh: bool = False) -> dict:
    if not updates_supported():
        return _unsupported_check_result()
    await ensure_started()
    async with _check_lock:
        cached = _cached_check_result(force_refresh)
        if cached is not None:
            return cached
        result, release = await _perform_check()
        _store_check_cache(result, release)
        logger.info(
            f"Update check: latest={result['latest_version']} "
            f"has_update={result['has_update']} error={result['error']}"
        )
        return result


async def _perform_check() -> "tuple[dict, Optional[ReleaseInfo]]":
    checked_at = datetime.now(timezone.utc).isoformat()
    # Invalid repository config propagates as InvalidInputError (HTTP 400) and stays uncached.
    repository = update_repository()
    current = get_app_version()
    try:
        release = await fetch_latest_release(repository)
    except UpdateCheckError as exc:
        return _check_result(
            current, None, False, None, None, exc.reason, checked_at
        ), None
    if release is None:
        return _check_result(
            current, None, False, None, None, "noRelease", checked_at
        ), None
    try:
        has_update = compare_versions(current, release.version) < 0
    except InvalidVersion:
        # Current version unreadable (e.g. "unknown"): report as no release info.
        return _check_result(
            current, None, False, None, None, "noRelease", checked_at
        ), None
    if not has_update:
        return (
            _check_result(
                current, release.version, False, None, None, None, checked_at
            ),
            release,
        )
    asset = pick_asset(release.assets, release.version, macos_arch())
    if asset is None:
        return (
            _check_result(
                current, release.version, True, release.url, None, "noAsset", checked_at
            ),
            release,
        )
    return (
        _check_result(
            current,
            release.version,
            True,
            release.url,
            {"name": asset.name, "size": asset.size},
            None,
            checked_at,
        ),
        release,
    )


async def fetch_latest_release(repository: str) -> Optional[ReleaseInfo]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.getenv(GITHUB_TOKEN_ENV_VAR)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{GITHUB_API_BASE}/repos/{repository}/releases/latest"
    try:
        async with new_http_client() as client:
            response = await client.get(url, headers=headers, timeout=CHECK_TIMEOUT)
    except httpx.HTTPError as exc:
        logger.warning(f"Update check request failed: {type(exc).__name__}")
        raise UpdateCheckError("network") from exc
    if response.status_code == 404:
        return None
    if response.status_code in (403, 429):
        raise UpdateCheckError("rateLimited")
    if response.status_code != 200:
        logger.warning(f"Update check got HTTP {response.status_code}")
        raise UpdateCheckError("network")
    try:
        payload = response.json()
    except ValueError as exc:
        raise UpdateCheckError("network") from exc
    if not isinstance(payload, dict):
        raise UpdateCheckError("network")
    try:
        version = parse_version_triplet(payload.get("tag_name") or "")
    except InvalidInputError as exc:
        raise UpdateCheckError("noRelease") from exc
    assets = []
    for raw in payload.get("assets") or []:
        parsed = _parse_asset(raw)
        if parsed is not None:
            assets.append(parsed)
    return ReleaseInfo(
        version=version,
        url=payload.get("html_url") or "",
        assets=tuple(assets),
    )


def _parse_asset(raw: dict) -> Optional[ReleaseAsset]:
    name = raw.get("name")
    url = raw.get("browser_download_url")
    size = raw.get("size")
    if (
        not isinstance(name, str)
        or not isinstance(url, str)
        or not isinstance(size, int)
    ):
        return None
    sha256: Optional[str] = None
    digest = raw.get("digest")
    if isinstance(digest, str) and digest.startswith("sha256:"):
        candidate = digest.split(":", 1)[1].strip().lower()
        if DIGEST_RE.fullmatch(candidate):
            sha256 = candidate
    return ReleaseAsset(name=name, size=size, url=url, sha256=sha256)


def pick_asset(
    assets: "tuple[ReleaseAsset, ...]", version: str, arch: str
) -> Optional[ReleaseAsset]:
    expected = installer_filename(version, arch)
    for asset in assets:
        if asset.name == expected:
            return asset
    return None


# --- startup cleanup --------------------------------------------------------


async def ensure_started() -> None:
    global _cleanup_done
    if _cleanup_done or not updates_supported():
        return
    async with _start_lock:
        if _cleanup_done:
            return
        try:
            await asyncio.to_thread(
                cleanup_update_dir, updates_dir(), get_app_version()
            )
        except Exception as exc:
            logger.warning(f"Update directory cleanup failed: {exc}")
        _cleanup_done = True


def cleanup_update_dir(directory: Path, current_version: str) -> list[str]:
    """Remove stale .part files and installers for versions already installed."""
    directory.mkdir(parents=True, exist_ok=True)
    removed: list[str] = []
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        name = entry.name
        if PART_RE.match(name):
            _remove_file(entry)
            removed.append(name)
            continue
        match = INSTALLER_RE.match(name)
        if match:
            try:
                # Unparseable current version keeps every installer.
                installed = compare_versions(match.group(1), current_version) <= 0
            except InvalidVersion:
                continue
            if installed:
                _remove_file(entry)
                removed.append(name)
    return removed


def _remove_file(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink()
    except OSError as exc:
        logger.warning(f"Could not remove {path.name}: {exc}")


# --- download ---------------------------------------------------------------


def _set_state(**changes: Any) -> None:
    for key, value in changes.items():
        setattr(_download_state, key, value)


def _status_snapshot() -> dict:
    return {
        "supported": True,
        "state": _download_state.state,
        "version": _download_state.version,
        "loaded": _download_state.loaded,
        "total": _download_state.total,
        "error": _download_state.error,
    }


def _unsupported_status() -> dict:
    return {
        "supported": False,
        "state": "idle",
        "version": None,
        "loaded": 0,
        "total": 0,
        "error": None,
    }


async def download_status() -> dict:
    if not updates_supported():
        return _unsupported_status()
    await ensure_started()
    return _status_snapshot()


async def start_download() -> dict:
    if not updates_supported():
        raise ConfigurationError("Updates are only supported in desktop mode on macOS")
    await ensure_started()
    global _download_task
    async with _start_lock:
        if _download_task is not None and not _download_task.done():
            raise ConflictError("An update download is already running")
        release = _cached_release
        if release is None:
            raise ConfigurationError(
                "No release information available; check for updates first"
            )
        version = release.version
        asset = pick_asset(release.assets, version, macos_arch())
        if asset is None:
            raise ConfigurationError(
                "The latest release has no installer for this architecture"
            )
        if not asset.sha256:
            _set_state(
                state="failed",
                version=version,
                loaded=0,
                total=asset.size,
                error="checksumMismatch",
            )
            logger.warning("Release asset has no sha256 digest; download refused")
            return _status_snapshot()
        if asset.size > MAX_INSTALLER_BYTES:
            _set_state(
                state="failed",
                version=version,
                loaded=0,
                total=asset.size,
                error="unexpectedDownload",
            )
            logger.warning("Declared installer size exceeds the cap; download refused")
            return _status_snapshot()
        directory = updates_dir()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning(f"Could not create update directory: {exc}")
            _set_state(
                state="failed",
                version=version,
                loaded=0,
                total=asset.size,
                error="writeFailed",
            )
            return _status_snapshot()
        _set_state(
            state="downloading", version=version, loaded=0, total=asset.size, error=None
        )
        global _installer_digest
        _installer_digest = None
        # Keep the reference: an unreferenced task can be garbage-collected mid-run.
        task = asyncio.create_task(_run_download(asset, version))
        _download_task = task
    return _status_snapshot()


async def cancel_download() -> dict:
    if not updates_supported():
        raise ConfigurationError("Updates are only supported in desktop mode on macOS")
    task = _download_task
    if task is not None and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=CANCEL_WAIT_SECONDS)
        except (TimeoutError, asyncio.CancelledError):
            pass
    return _status_snapshot()


def _fail_download(reason: str) -> None:
    logger.warning(f"Update download failed: {reason}")
    _set_state(state="failed", error=reason)


def _flush_and_sync(handle: Any) -> None:
    handle.flush()
    os.fsync(handle.fileno())


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(DOWNLOAD_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_download_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise UpdateCheckError("unexpectedDownload")
    if parsed.hostname not in DOWNLOAD_HOSTS:
        raise UpdateCheckError("unexpectedDownload")
    if parsed.username or parsed.password:
        raise UpdateCheckError("unexpectedDownload")
    if parsed.port is not None and parsed.port != 443:
        raise UpdateCheckError("unexpectedDownload")


async def _run_download(asset: ReleaseAsset, version: str) -> None:
    directory = updates_dir()
    final = directory / installer_filename(version, macos_arch())
    tmp = directory / f"{final.name}.part"
    try:
        free = shutil.disk_usage(directory).free
        if free < asset.size + MIN_FREE_BYTES:
            raise UpdateCheckError("diskSpace")
        await asyncio.to_thread(_remove_quietly, tmp)
        digest = hashlib.sha256()
        written = 0
        client = new_http_client()
        async with client:
            validate_download_url(asset.url)
            handle = await asyncio.to_thread(open, tmp, "wb")
            try:
                async for chunk in stream_remote_file(asset.url, client):
                    written += len(chunk)
                    if written > MAX_INSTALLER_BYTES or written > asset.size:
                        raise UpdateCheckError("unexpectedDownload")
                    digest.update(chunk)
                    await asyncio.to_thread(handle.write, chunk)
                    _set_state(loaded=written)
                await asyncio.to_thread(_flush_and_sync, handle)
            finally:
                await asyncio.to_thread(handle.close)
        _set_state(state="verifying")
        if asset.sha256 and digest.hexdigest() != asset.sha256:
            raise UpdateCheckError("checksumMismatch")
        await asyncio.to_thread(os.replace, tmp, final)
        global _installer_digest
        _installer_digest = digest.hexdigest()
        _set_state(state="ready")
        logger.info(
            f"Installer for {version} downloaded and verified ({asset.size} bytes)"
        )
    except asyncio.CancelledError:
        await asyncio.to_thread(_remove_quietly, tmp)
        _set_state(state="cancelled")
        raise
    except UpdateCheckError as exc:
        await asyncio.to_thread(_remove_quietly, tmp)
        _fail_download(exc.reason)
    except httpx.HTTPError as exc:
        # Exception text can carry the signed release-assets URL; keep it out of logs.
        logger.warning(f"Update download network error: {type(exc).__name__}")
        await asyncio.to_thread(_remove_quietly, tmp)
        _fail_download("network")
    except OSError as exc:
        logger.warning(f"Update download disk error: {exc}")
        await asyncio.to_thread(_remove_quietly, tmp)
        _fail_download("writeFailed")
    except Exception as exc:
        logger.exception(f"Unexpected update download error: {exc}")
        await asyncio.to_thread(_remove_quietly, tmp)
        _fail_download("writeFailed")


# --- open the installer -----------------------------------------------------


async def open_downloaded_installer() -> dict:
    if not updates_supported():
        raise ConfigurationError("Updates are only supported in desktop mode on macOS")
    if _download_state.state != "ready" or not _download_state.version:
        raise ConflictError("The installer has not been downloaded yet")
    # The path is always derived from the verified download; never from the request.
    path = updates_dir() / installer_filename(_download_state.version, macos_arch())
    if not await asyncio.to_thread(path.is_file):
        _set_state(state="failed", error="fileMissing")
        raise ConflictError("The downloaded installer is no longer on disk")
    digest = await asyncio.to_thread(_sha256_of, path)
    if _installer_digest is not None and digest != _installer_digest:
        await asyncio.to_thread(_remove_quietly, path)
        _set_state(state="failed", error="checksumMismatch")
        raise ConflictError(
            "The installer on disk no longer matches the verified download"
        )
    open_installer(path)
    logger.info(f"Opened installer {path.name} for manual installation")
    return {"opened": True}
