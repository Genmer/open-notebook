"""桌面版构建/发布脚本（packaging/build_macos.py）的纯逻辑测试。

按路径加载脚本模块，把 capture / build_installer 整体换成假实现，
零网络、零真实构建（不跑 npm、PyInstaller、hdiutil）。
"""

from __future__ import annotations

import importlib.util
import json
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from open_notebook.desktop import installer_filename

REPO = Path(__file__).resolve().parents[1]
BUILD_PATH = REPO / "packaging" / "build_macos.py"

HEAD = "0123456789abcdef0123456789abcdef01234567"


def _load_build():
    spec = importlib.util.spec_from_file_location("build_macos_under_test", BUILD_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses 解析字符串注解时要按名回查 sys.modules，不注册会挂
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def build():
    return _load_build()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch, build):
    monkeypatch.setattr(build.time, "sleep", lambda _s: None)


class FakeRemote:
    """capture 的假实现：记录命令，按模拟的 git/gh 远端状态应答。"""

    def __init__(
        self,
        repository: str = "Genmer/open-notebook",
        authed: bool = True,
        dirty: str = "",
        untracked: str = "",
        pushed: bool = True,
        tag_exists: bool = False,
        upload_fail_left: int = 0,
        patch_fail_left: int = 0,
        latest_wrong_tag: str | None = None,
        latest_wrong_digest: str | None = None,
        latest_404: bool = False,
        asset_size: int = 0,
        asset_digest: str = "",
    ):
        self.repository = repository
        self.authed = authed
        self.dirty = dirty
        self.untracked = untracked
        self.pushed = pushed
        self.tag_exists = tag_exists
        self.upload_fail_left = upload_fail_left
        self.patch_fail_left = patch_fail_left
        self.latest_wrong_tag = latest_wrong_tag
        self.latest_wrong_digest = latest_wrong_digest
        self.latest_404 = latest_404
        self.asset_size = asset_size
        self.asset_digest = asset_digest
        self.calls: list[list[str]] = []
        self.releases: list[dict] = []
        self._next_id = 100

    def __call__(self, cmd: list[str], env: dict[str, str] | None = None) -> str:
        self.calls.append(list(cmd))
        return self._answer(cmd)

    def _answer(self, cmd: list[str]) -> str:
        if cmd[:2] == ["gh", "auth"] and "status" in cmd:
            if not self.authed:
                raise subprocess.CalledProcessError(1, cmd, stderr="not logged in")
            return ""
        if cmd[0] == "git":
            return self._git(cmd)
        if cmd[:3] == ["gh", "release", "create"]:
            release = {
                "id": self._next_id,
                "tag_name": cmd[3],
                "draft": True,
                "assets": [],
                "upload_url": (
                    f"https://uploads.github.com/repos/{self.repository}"
                    f"/releases/{self._next_id}/assets{{?name,size}}"
                ),
            }
            self._next_id += 1
            self.releases.append(release)
            return ""
        if cmd[:2] == ["gh", "api"] and "--method" in cmd:
            return self._gh_api_mutation(cmd)
        if cmd[:2] == ["gh", "api"]:
            return self._gh_api_get(cmd)
        raise AssertionError(f"测试没准备这条命令的应答：{cmd}")

    def _git(self, cmd: list[str]) -> str:
        if "status" in cmd and "--porcelain" in cmd:
            # --untracked-files=no 只看已跟踪文件；normal 模式附上未跟踪项
            return (
                self.dirty
                if "--untracked-files=no" in cmd
                else self.dirty + self.untracked
            )
        if "remote" in cmd:
            return f"https://github.com/{self.repository}.git\n"
        if "ls-remote" in cmd and "--tags" in cmd:
            tag = cmd[-1].removeprefix("refs/tags/")
            return f"{HEAD}\trefs/tags/{tag}\n" if self.tag_exists else ""
        if "ls-remote" in cmd:
            ref = cmd[-1]
            return f"{HEAD}\t{ref}\n" if self.pushed else ""
        if "rev-parse" in cmd and "--abbrev-ref" in cmd:
            return "main\n"
        if "rev-parse" in cmd:
            return f"{HEAD}\n"
        if cmd[:2] == ["git", "fetch"]:
            return ""
        raise AssertionError(f"测试没准备这条 git 命令的应答：{cmd}")

    def _gh_api_mutation(self, cmd: list[str]) -> str:
        method = cmd[cmd.index("--method") + 1]
        url = cmd[cmd.index("--method") + 2]
        if method == "POST":
            if self.upload_fail_left > 0:
                self.upload_fail_left -= 1
                raise subprocess.CalledProcessError(1, cmd, stderr="upload failed")
            base, _, query = url.partition("?")
            name = query.removeprefix("name=")
            release = next(
                r
                for r in self.releases
                if url.startswith(r["upload_url"].split("{")[0])
            )
            release["assets"].append(
                {"name": name, "size": self.asset_size, "digest": self.asset_digest}
            )
            return ""
        if method == "PATCH":
            if self.patch_fail_left > 0:
                self.patch_fail_left -= 1
                raise subprocess.CalledProcessError(1, cmd, stderr="patch failed")
            release_id = int(url.rsplit("/", 1)[-1])
            release = next(r for r in self.releases if r["id"] == release_id)
            release["draft"] = False
            return ""
        raise AssertionError(f"测试没准备这条 gh api 命令的应答：{cmd}")

    def _gh_api_get(self, cmd: list[str]) -> str:
        url = cmd[2]
        if url.endswith("releases?per_page=100"):
            return json.dumps(self.releases)
        if url.endswith("releases/latest"):
            if self.latest_404:
                # 发布刚落定时 latest 可能一直 404，模拟永远等不到同步
                raise subprocess.CalledProcessError(1, cmd, stderr="404")
            published = [r for r in self.releases if not r["draft"]]
            if self.latest_wrong_tag is not None or not published:
                if not published:
                    raise subprocess.CalledProcessError(1, cmd, stderr="404")
                tag = self.latest_wrong_tag
            else:
                tag = published[-1]["tag_name"]
            asset = {}
            if published:
                asset = (
                    dict(published[-1]["assets"][0]) if published[-1]["assets"] else {}
                )
            if self.latest_wrong_digest is not None and asset:
                asset["digest"] = self.latest_wrong_digest
            return json.dumps({"tag_name": tag, "assets": [asset] if asset else []})
        raise AssertionError(f"测试没准备这条 gh api 命令的应答：{cmd}")

    def create_count(self) -> int:
        return sum(1 for c in self.calls if c[:3] == ["gh", "release", "create"])

    def mutating_calls(self) -> list[list[str]]:
        return [
            c
            for c in self.calls
            if c[:3] == ["gh", "release", "create"]
            or c[:2] in (["git", "tag"], ["git", "push"])
            or ("--method" in c and c[c.index("--method") + 1] in ("POST", "PATCH"))
        ]


def _plan(build, tmp_path: Path, sha: str = "f" * 64, size: int = 266_000_000):
    return build.ReleasePlan(
        version="1.15.1",
        tag="v1.15.1",
        arch="x86_64",
        dmg=tmp_path / "OpenNotebook-1.15.1-macos-x86_64.dmg",
        sha256=sha,
        size=size,
        repository="Genmer/open-notebook",
        commit=HEAD,
    )


def _patch(build, monkeypatch, remote: FakeRemote, plan) -> None:
    monkeypatch.setattr(build, "capture", remote)
    monkeypatch.setattr(build, "build_installer", lambda version, arch, reuse: plan)
    # 不依赖本机是否装了 gh
    monkeypatch.setattr(
        build.shutil,
        "which",
        lambda name: "/usr/local/bin/gh" if name == "gh" else None,
    )
    remote.asset_size = plan.size
    remote.asset_digest = f"sha256:{plan.sha256}"


# ---------- read_app_version ----------


@pytest.mark.parametrize("raw,expected", [("1.15.1", "1.15.1"), ("v1.15.1", "1.15.1")])
def test_read_app_version_accepts_triplet(build, tmp_path, raw, expected):
    p = tmp_path / "pyproject.toml"
    p.write_text(f'[project]\nversion = "{raw}"\n')
    assert build.read_app_version(p) == expected


@pytest.mark.parametrize("raw", ["1.15", "1.15.1-rc1", "nightly"])
def test_read_app_version_rejects_non_triplet(build, tmp_path, raw):
    p = tmp_path / "pyproject.toml"
    p.write_text(f'[project]\nversion = "{raw}"\n')
    with pytest.raises(SystemExit) as excinfo:
        build.read_app_version(p)
    assert excinfo.value.code != 0


# ---------- verify_bundle_version ----------


def _make_app(tmp_path: Path, version: str = "1.15.0") -> Path:
    app = tmp_path / "OpenNotebook.app"
    resources = app / "Contents" / "Resources"
    resources.mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(
            {"CFBundleShortVersionString": version, "CFBundleVersion": version}, f
        )
    (resources / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    return app


def test_verify_bundle_version_passes_when_consistent(build, tmp_path):
    app = _make_app(tmp_path, "1.15.0")
    build.verify_bundle_version(app, "1.15.0")


def test_verify_bundle_version_fails_on_info_plist_mismatch(build, tmp_path):
    app = _make_app(tmp_path, "1.15.0")
    with open(app / "Contents" / "Info.plist", "r+b") as f:
        info = plistlib.load(f)
        info["CFBundleShortVersionString"] = "0.0.0"
        f.seek(0)
        plistlib.dump(info, f)
        f.truncate()
    with pytest.raises(SystemExit) as excinfo:
        build.verify_bundle_version(app, "1.15.0")
    assert excinfo.value.code != 0
    assert "CFBundleShortVersionString" in str(excinfo.value.code)


def test_verify_bundle_version_fails_on_cf_bundle_version_mismatch(build, tmp_path):
    app = _make_app(tmp_path, "1.15.0")
    with open(app / "Contents" / "Info.plist", "r+b") as f:
        info = plistlib.load(f)
        info["CFBundleVersion"] = "9"
        f.seek(0)
        plistlib.dump(info, f)
        f.truncate()
    with pytest.raises(SystemExit) as excinfo:
        build.verify_bundle_version(app, "1.15.0")
    assert excinfo.value.code != 0
    assert "CFBundleVersion" in str(excinfo.value.code)


def test_verify_bundle_version_fails_on_missing_info_plist(build, tmp_path):
    app = _make_app(tmp_path, "1.15.0")
    (app / "Contents" / "Info.plist").unlink()
    with pytest.raises(SystemExit) as excinfo:
        build.verify_bundle_version(app, "1.15.0")
    assert excinfo.value.code != 0
    assert "Info.plist" in str(excinfo.value.code)


def test_verify_bundle_version_fails_on_pyproject_mismatch(build, tmp_path):
    app = _make_app(tmp_path, "1.15.0")
    pyproject = app / "Contents" / "Resources" / "pyproject.toml"
    pyproject.write_text('[project]\nversion = "1.14.0"\n')
    with pytest.raises(SystemExit) as excinfo:
        build.verify_bundle_version(app, "1.15.0")
    assert excinfo.value.code != 0
    assert "pyproject.toml" in str(excinfo.value.code)


def test_verify_bundle_version_fails_on_missing_pyproject(build, tmp_path):
    app = _make_app(tmp_path, "1.15.0")
    (app / "Contents" / "Resources" / "pyproject.toml").unlink()
    with pytest.raises(SystemExit) as excinfo:
        build.verify_bundle_version(app, "1.15.0")
    assert excinfo.value.code != 0
    assert "pyproject.toml" in str(excinfo.value.code)


# ---------- dmg_path ----------


@pytest.mark.parametrize(
    "version,arch",
    [("1.15.1", "x86_64"), ("1.15.0", "arm64"), ("2.0.0", "x86_64")],
)
def test_dmg_path_uses_installer_filename(build, version, arch):
    assert build.dmg_path(version, arch).name == installer_filename(version, arch)
    assert build.dmg_path(version, arch) == build.REPO / "dist" / installer_filename(
        version, arch
    )


# ---------- --release --dry-run ----------


def test_release_dry_run_prints_plan_and_never_mutates(
    build, monkeypatch, tmp_path, capsys
):
    remote = FakeRemote()
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)

    build.main(["--release", "--dry-run"])

    out = capsys.readouterr().out
    assert plan.version in out
    assert plan.tag in out
    assert plan.dmg.name in out
    assert plan.sha256 in out
    assert "未创建 tag、草稿，未上传" in out
    assert remote.mutating_calls() == []


# ---------- preflight 失败场景 ----------


@pytest.mark.parametrize(
    "make_remote,message",
    [
        (lambda: FakeRemote(tag_exists=True), "远端已有同名 tag"),
        (
            lambda: FakeRemote(dirty=" M open_notebook/config.py\n"),
            "工作区有未提交改动",
        ),
        (lambda: FakeRemote(authed=False), "gh 未登录"),
        (lambda: FakeRemote(pushed=False), "当前提交还没推送"),
    ],
)
def test_preflight_failures_block_release(
    build, monkeypatch, tmp_path, make_remote, message
):
    remote = make_remote()
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)

    with pytest.raises(SystemExit) as excinfo:
        build.main(["--release", "--yes"])

    assert excinfo.value.code != 0
    assert message in str(excinfo.value.code)
    assert remote.mutating_calls() == []
    assert remote.create_count() == 0


def test_preflight_passes_with_only_untracked_files(
    build, monkeypatch, tmp_path, capsys
):
    # 用户工作区常态就放着不进 git 的会话产物，只有未跟踪文件时不能拦发布
    remote = FakeRemote(
        untracked=(
            "?? out/report.html\n?? design/mock.html\n"
            "?? flowcharts/flow.md\n?? .zcodeignore\n"
        )
    )
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)

    build.main(["--release", "--dry-run"])  # 不 sys.exit 即预检通过

    out = capsys.readouterr().out
    assert "未跟踪的路径" in out
    assert "4 个未跟踪的路径" in out
    assert "out/report.html" in out  # 提示里列前几项
    status_calls = [
        c for c in remote.calls if c[:2] == ["git", "status"] and "--porcelain" in c
    ]
    # 脏判断那条必须只看已跟踪文件
    assert any("--untracked-files=no" in c for c in status_calls)


def test_preflight_tracked_changes_still_block(build, monkeypatch, tmp_path):
    # 已跟踪文件有改动 → 仍然失败，且未跟踪文件不会掩盖它
    remote = FakeRemote(
        dirty=" M open_notebook/config.py\n", untracked="?? out/x.html\n"
    )
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)

    with pytest.raises(SystemExit) as excinfo:
        build.main(["--release", "--yes"])

    assert "工作区有未提交改动" in str(excinfo.value.code)
    assert remote.create_count() == 0


# ---------- 正常流程的调用顺序 ----------


def test_release_order_draft_upload_verify_publish(
    build, monkeypatch, tmp_path, capsys
):
    remote = FakeRemote()
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)

    build.main(["--release", "--yes"])

    calls = remote.calls

    def index_of(predicate) -> int:
        return next(i for i, c in enumerate(calls) if predicate(c))

    def indices_of(predicate) -> list[int]:
        return [i for i, c in enumerate(calls) if predicate(c)]

    create = index_of(lambda c: c[:3] == ["gh", "release", "create"])
    upload = index_of(
        lambda c: "--method" in c and c[c.index("--method") + 1] == "POST"
    )
    publish = index_of(
        lambda c: "--method" in c and c[c.index("--method") + 1] == "PATCH"
    )
    # verify_remote_asset 是上传后的一次列表 GET
    list_gets = indices_of(lambda c: c[:2] == ["gh", "api"] and "--method" not in c)
    verify_list = next(i for i in list_gets if i > upload)

    assert create < upload < verify_list < publish
    create_call = calls[create]
    assert plan.tag in create_call and "--draft" in create_call
    assert "--target" in create_call and plan.commit in create_call
    # 最新 Release 接口已确认同步
    assert any(
        c[:2] == ["gh", "api"] and c[2].endswith("releases/latest") for c in calls
    )
    # tag 只随 Release 创建，全程不跑 git tag / git push
    assert not any(c[:2] in (["git", "tag"], ["git", "push"]) for c in calls)
    out = capsys.readouterr().out
    assert plan.sha256 in out and plan.dmg.name in out


# ---------- 上传失败后重跑：Release 只创建一次 ----------


def test_upload_failure_keeps_draft_and_rerun_uploads_once(
    build, monkeypatch, tmp_path, capsys
):
    remote = FakeRemote(upload_fail_left=1)
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)

    with pytest.raises(SystemExit) as excinfo:
        build.main(["--release", "--yes"])
    assert excinfo.value.code != 0
    assert "--release --reuse-dmg --yes" in str(
        excinfo.value.code
    )  # 失败提示里给了重跑命令
    assert remote.create_count() == 1  # 第一次已建草稿

    build.main(["--release", "--reuse-dmg", "--yes"])  # 重跑成功

    assert remote.create_count() == 1  # 复用草稿，没有再 create
    assert [r["draft"] for r in remote.releases] == [False]  # 已发布
    assert "跳过上传" not in capsys.readouterr().out  # 失败的那次没传上去，重跑是真上传


def test_upload_skipped_when_asset_already_matches(
    build, monkeypatch, tmp_path, capsys
):
    # 第一次：上传成功但发布（PATCH）失败，草稿和附件都留在远端
    remote = FakeRemote(patch_fail_left=1)
    plan = _plan(build, tmp_path)
    _patch(build, monkeypatch, remote, plan)
    with pytest.raises(SystemExit):
        build.main(["--release", "--yes"])
    calls_after_first = len(remote.calls)
    assert [r["draft"] for r in remote.releases] == [True]

    build.main(["--release", "--reuse-dmg", "--yes"])  # 重跑：草稿附件已一致

    new_calls = remote.calls[calls_after_first:]
    assert not any(
        "--method" in c and c[c.index("--method") + 1] == "POST" for c in new_calls
    )
    assert "跳过上传" in capsys.readouterr().out
    assert [r["draft"] for r in remote.releases] == [False]  # 这次发布成功


# ---------- 发布后轮询 releases/latest ----------


def test_wait_latest_success_requires_matching_tag_size_digest(
    build, monkeypatch, tmp_path, capsys
):
    scenarios = (
        (lambda: FakeRemote(), True),
        (lambda: FakeRemote(latest_wrong_tag="v0.0.9"), False),
        (lambda: FakeRemote(latest_wrong_digest="sha256:" + "0" * 64), False),
        # releases/latest 一直 404：轮询耗尽后非 0 退出
        (lambda: FakeRemote(latest_404=True), False),
    )
    for make_remote, should_pass in scenarios:
        remote = make_remote()
        plan = _plan(build, tmp_path)
        _patch(build, monkeypatch, remote, plan)
        if should_pass:
            build.main(["--release", "--yes"])
            assert "已同步" in capsys.readouterr().out
        else:
            with pytest.raises(SystemExit) as excinfo:
                build.main(["--release", "--yes"])
            assert excinfo.value.code != 0
            assert "已发布但最新 Release 接口尚未同步" in str(excinfo.value.code)
            assert [r["draft"] for r in remote.releases] == [False]  # 已发布不受影响


# ---------- 参数约束 ----------


def test_release_conflicts_with_no_dmg(build):
    with pytest.raises(SystemExit) as excinfo:
        build.main(["--release", "--no-dmg"])
    assert excinfo.value.code != 0


def test_dry_run_requires_release(build):
    with pytest.raises(SystemExit) as excinfo:
        build.main(["--dry-run"])
    assert excinfo.value.code != 0


def test_reuse_dmg_requires_release(build):
    with pytest.raises(SystemExit) as excinfo:
        build.main(["--reuse-dmg"])
    assert excinfo.value.code != 0


# ---------- 真实仓库的 pyproject 版本可解析 ----------


def test_repo_version_parses_as_triplet(build):
    # 真仓库 pyproject 的 version 必须是三段数字（构建和发布都依赖）
    version = build.read_app_version()
    assert version.count(".") == 2
    assert version.isdigit() is False  # 有分隔点
    assert version.replace(".", "").isdigit()
