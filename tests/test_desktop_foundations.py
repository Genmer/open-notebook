"""Tests for open_notebook/desktop.py — the desktop-mode foundations shared by
the API routes, the update service and the packaging scripts.

Pure functions only: no network, no database, no filesystem writes
(updates_dir() computes paths without creating anything).
"""

import sys

import pytest

from open_notebook.desktop import (
    DEFAULT_UPDATE_REPOSITORY,
    DESKTOP_ENV_VAR,
    DESKTOP_HOME_ENV_VAR,
    MACOS_ARCHITECTURES,
    UPDATE_REPOSITORY_ENV_VAR,
    UPDATES_DIR_ENV_VAR,
    installer_filename,
    is_desktop_mode,
    macos_arch,
    parse_version_triplet,
    update_repository,
    updates_dir,
    updates_supported,
)
from open_notebook.exceptions import InvalidInputError


class TestIsDesktopMode:
    def test_unset_is_false(self, monkeypatch):
        monkeypatch.delenv(DESKTOP_ENV_VAR, raising=False)
        assert is_desktop_mode() is False

    def test_one_is_true(self, monkeypatch):
        monkeypatch.setenv(DESKTOP_ENV_VAR, "1")
        assert is_desktop_mode() is True

    def test_padded_one_is_true(self, monkeypatch):
        monkeypatch.setenv(DESKTOP_ENV_VAR, " 1 ")
        assert is_desktop_mode() is True

    def test_other_values_are_false(self, monkeypatch):
        for value in ("0", "true", "yes", "2"):
            monkeypatch.setenv(DESKTOP_ENV_VAR, value)
            assert is_desktop_mode() is False, value


class TestUpdatesSupported:
    def test_desktop_darwin_true(self, monkeypatch):
        monkeypatch.setenv(DESKTOP_ENV_VAR, "1")
        monkeypatch.setattr(sys, "platform", "darwin")
        assert updates_supported() is True

    def test_desktop_other_platform_false(self, monkeypatch):
        monkeypatch.setenv(DESKTOP_ENV_VAR, "1")
        monkeypatch.setattr(sys, "platform", "win32")
        assert updates_supported() is False

    def test_nondesktop_darwin_false(self, monkeypatch):
        monkeypatch.delenv(DESKTOP_ENV_VAR, raising=False)
        monkeypatch.setattr(sys, "platform", "darwin")
        assert updates_supported() is False


class TestParseVersionTriplet:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1.15.1", "1.15.1"),
            ("v1.15.1", "1.15.1"),
            (" 1.2.3 ", "1.2.3"),
            ("v0.0.1", "0.0.1"),
        ],
    )
    def test_valid(self, raw, expected):
        assert parse_version_triplet(raw) == expected

    @pytest.mark.parametrize(
        "raw", ["1.15", "1.15.1-rc1", "nightly", "", "v1.2", "1.2.3.4", "x1.2.3"]
    )
    def test_invalid_raises(self, raw):
        with pytest.raises(InvalidInputError):
            parse_version_triplet(raw)


class TestInstallerFilename:
    def test_known_name(self):
        assert (
            installer_filename("1.15.1", "x86_64")
            == "OpenNotebook-1.15.1-macos-x86_64.dmg"
        )

    def test_v_prefix_and_arm64(self):
        assert (
            installer_filename("v1.15.1", "arm64")
            == "OpenNotebook-1.15.1-macos-arm64.dmg"
        )

    def test_all_architectures_accepted(self):
        for arch in MACOS_ARCHITECTURES:
            assert installer_filename("1.0.0", arch).endswith(f"-macos-{arch}.dmg")

    def test_invalid_version_raises(self):
        with pytest.raises(InvalidInputError):
            installer_filename("1.15", "x86_64")

    def test_invalid_arch_raises(self):
        with pytest.raises(InvalidInputError):
            installer_filename("1.15.1", "universal2")


class TestMacosArch:
    def test_x86_64(self):
        assert macos_arch("x86_64") == "x86_64"

    def test_arm64(self):
        assert macos_arch("arm64") == "arm64"

    def test_aarch64_maps_to_arm64(self):
        assert macos_arch("aarch64") == "arm64"

    def test_unknown_raises(self):
        with pytest.raises(InvalidInputError):
            macos_arch("sparc")

    def test_none_uses_platform_machine(self, monkeypatch):
        monkeypatch.setattr("platform.machine", lambda: "arm64")
        assert macos_arch() == "arm64"


class TestUpdateRepository:
    def test_default_when_unset(self, monkeypatch):
        monkeypatch.delenv(UPDATE_REPOSITORY_ENV_VAR, raising=False)
        assert update_repository() == DEFAULT_UPDATE_REPOSITORY

    def test_empty_env_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv(UPDATE_REPOSITORY_ENV_VAR, "   ")
        assert update_repository() == DEFAULT_UPDATE_REPOSITORY

    def test_override(self, monkeypatch):
        monkeypatch.setenv(UPDATE_REPOSITORY_ENV_VAR, "some-user/some.repo_1")
        assert update_repository() == "some-user/some.repo_1"

    def test_url_instead_of_slug_raises(self, monkeypatch):
        monkeypatch.setenv(UPDATE_REPOSITORY_ENV_VAR, "https://github.com/owner/repo")
        with pytest.raises(InvalidInputError):
            update_repository()

    def test_illegal_characters_raise(self, monkeypatch):
        monkeypatch.setenv(UPDATE_REPOSITORY_ENV_VAR, "owner/repo!")
        with pytest.raises(InvalidInputError):
            update_repository()

    def test_owner_with_trailing_hyphen_raises(self, monkeypatch):
        monkeypatch.setenv(UPDATE_REPOSITORY_ENV_VAR, "owner-/repo")
        with pytest.raises(InvalidInputError):
            update_repository()


class TestUpdatesDir:
    def test_explicit_override_wins(self, monkeypatch, tmp_path):
        target = tmp_path / "dl"
        monkeypatch.setenv(UPDATES_DIR_ENV_VAR, str(target))
        monkeypatch.setenv(DESKTOP_HOME_ENV_VAR, str(tmp_path / "home"))
        assert updates_dir() == target
        assert not target.exists()  # 只算路径，不创建目录

    def test_desktop_home_appends_updates(self, monkeypatch, tmp_path):
        monkeypatch.delenv(UPDATES_DIR_ENV_VAR, raising=False)
        monkeypatch.setenv(DESKTOP_HOME_ENV_VAR, str(tmp_path / "home"))
        assert updates_dir() == tmp_path / "home" / "updates"
        assert not (tmp_path / "home" / "updates").exists()

    def test_default_under_app_support(self, monkeypatch, tmp_path):
        monkeypatch.delenv(UPDATES_DIR_ENV_VAR, raising=False)
        monkeypatch.delenv(DESKTOP_HOME_ENV_VAR, raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        assert (
            updates_dir()
            == tmp_path / "Library" / "Application Support" / "OpenNotebook" / "updates"
        )

    def test_relative_override_raises(self, monkeypatch):
        monkeypatch.setenv(UPDATES_DIR_ENV_VAR, "relative/updates")
        with pytest.raises(InvalidInputError):
            updates_dir()
