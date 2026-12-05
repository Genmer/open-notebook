"""桌面模式（由启动器启动、带 OPEN_NOTEBOOK_DESKTOP=1 的运行方式）的公共规则。

集中放环境变量名、版本/安装包文件名解析、更新目录计算，供 API 路由、更新服务
和打包脚本共用。放在 open_notebook/ 顶层而不是 open_notebook/utils/：utils 的
__init__ 会一路导入 open_notebook/config.py，后者导入时就在当前目录建 data/，
而本模块只依赖标准库 + open_notebook.exceptions（open_notebook/__init__.py 是空的），
导入无副作用。
"""

from __future__ import annotations

import os
import platform
import re
import sys
from pathlib import Path

from open_notebook.exceptions import InvalidInputError

DESKTOP_ENV_VAR = "OPEN_NOTEBOOK_DESKTOP"
DESKTOP_HOME_ENV_VAR = "OPEN_NOTEBOOK_DESKTOP_HOME"
UPDATES_DIR_ENV_VAR = "OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR"
UPDATE_REPOSITORY_ENV_VAR = "OPEN_NOTEBOOK_DESKTOP_UPDATE_REPOSITORY"
GITHUB_TOKEN_ENV_VAR = "OPEN_NOTEBOOK_GITHUB_TOKEN"
DEFAULT_UPDATE_REPOSITORY = "Genmer/open-notebook"
MACOS_ARCHITECTURES = ("x86_64", "arm64")

# owner/repo：owner 按 GitHub 用户名规则（1-39 位，中段可带连字符），repo 放宽到常见字符
_REPOSITORY_PATTERN = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}$"
)
_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")


def is_desktop_mode() -> bool:
    """环境变量去空格后等于 "1" 即桌面模式。"""
    return os.environ.get(DESKTOP_ENV_VAR, "").strip() == "1"


def updates_supported() -> bool:
    """更新功能只在桌面版且 macOS 上开放。"""
    return is_desktop_mode() and sys.platform == "darwin"


def parse_version_triplet(raw: str) -> str:
    """ "v1.15.1" / "1.15.1" -> "1.15.1"；其余格式（"1.15"、"1.15.1-rc1"）不接受。"""
    candidate = raw.strip()
    if candidate.startswith("v"):
        candidate = candidate[1:]
    if not _VERSION_PATTERN.fullmatch(candidate):
        raise InvalidInputError(f"Not a x.y.z version: {raw!r}")
    return candidate


def installer_filename(version: str, arch: str) -> str:
    """安装包文件名：OpenNotebook-{版本}-macos-{架构}.dmg。"""
    triplet = parse_version_triplet(version)
    if arch not in MACOS_ARCHITECTURES:
        raise InvalidInputError(
            f"Unsupported arch {arch!r}, expected one of {MACOS_ARCHITECTURES}"
        )
    return f"OpenNotebook-{triplet}-macos-{arch}.dmg"


def macos_arch(machine: str | None = None) -> str:
    """platform.machine() 转安装包架构名；未知架构拒绝，宁可报错也不装错包。"""
    value = platform.machine() if machine is None else machine
    if value == "x86_64":
        return "x86_64"
    if value in ("arm64", "aarch64"):
        return "arm64"
    raise InvalidInputError(f"Unknown macOS architecture: {value!r}")


def update_repository() -> str:
    """更新源仓库（owner/repo）；环境变量覆盖，非法值直接报错而不是悄悄回落默认。"""
    value = (
        os.environ.get(UPDATE_REPOSITORY_ENV_VAR, "").strip()
        or DEFAULT_UPDATE_REPOSITORY
    )
    if not _REPOSITORY_PATTERN.fullmatch(value):
        raise InvalidInputError(
            f"{UPDATE_REPOSITORY_ENV_VAR} is not a valid owner/repo: {value!r}"
        )
    return value


def updates_dir() -> Path:
    """更新包下载目录。只算路径，不创建目录；相对路径覆盖拒绝（落点必须明确）。"""
    override = os.environ.get(UPDATES_DIR_ENV_VAR, "").strip()
    if override:
        path = Path(override)
        if not path.is_absolute():
            raise InvalidInputError(
                f"{UPDATES_DIR_ENV_VAR} must be an absolute path: {override}"
            )
        return path
    home = os.environ.get(DESKTOP_HOME_ENV_VAR, "").strip()
    if home:
        return Path(home) / "updates"
    return Path.home() / "Library" / "Application Support" / "OpenNotebook" / "updates"
