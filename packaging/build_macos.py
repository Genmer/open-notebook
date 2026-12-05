"""Open Notebook 桌面版 macOS 构建编排（.app + dmg）。

一条命令：前端 production 构建 → PyInstaller（windowed，产出
OpenNotebook.app）→ surreal/node sidecar 组装进 Contents/Resources →
ad-hoc 签名 → hdiutil 打 dmg（含 /Applications 拖拽符号链接）。

用法：
  .venv/bin/python packaging/build_macos.py [--skip-frontend] [--no-dmg]
  .venv/bin/python packaging/build_macos.py --release [--dry-run] [--reuse-dmg] [--yes]
前置：packaging/bin/surreal 已就位（darwin 版 v2.3.6，下载地址与勘误见
DESKTOP_PACKAGING_NOTES.md §3/§6；注意 darwin 包后缀是 .tgz 不是 .tar.gz）。
发布流程与重跑规则见 DESKTOP_PACKAGING_NOTES.md §9。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from open_notebook.desktop import (  # noqa: E402
    DEFAULT_UPDATE_REPOSITORY,
    installer_filename,
    macos_arch,
    parse_version_triplet,
)
from open_notebook.exceptions import InvalidInputError  # noqa: E402

# BUNDLE 输出 dist/desktop/OpenNotebook.app；COLLECT 平铺目录是它的原料副本，
# 构建后删除。dmg 镜像源 = dist/desktop（只含 .app + /Applications 符号链接），
# dmg 文件本身放 dist/ 一层，避免落在镜像源里
DIST = REPO / "dist" / "desktop"
APP_BUNDLE = DIST / "OpenNotebook.app"
RESOURCES = APP_BUNDLE / "Contents" / "Resources"
WEB = RESOURCES / "web"


def _deprioritize() -> None:  # subprocess preexec_fn
    try:
        os.nice(5)
    except OSError:
        pass


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print(f"[build] {' '.join(cmd)}" + (f"  (cwd={cwd})" if cwd else ""))
    subprocess.run(cmd, cwd=cwd, check=True, preexec_fn=_deprioritize)


def build_frontend() -> None:
    npm = shutil.which("npm")
    if not npm:
        sys.exit("[build] 找不到 npm")
    # Windows POC 构建前全清 .next（dev 残留类型校验器引用已删页面会 TS2307）；
    # mac 上 next dev 正跑在 .next/dev 时全清会连坐，默认不清，挂了再 --clean-next
    run([npm, "run", "build"], cwd=REPO / "frontend")


def assemble_web() -> None:
    next_dir = REPO / "frontend" / ".next"
    standalone = next_dir / "standalone"
    if not standalone.joinpath("server.js").exists():
        sys.exit("[build] frontend/.next/standalone 缺失，先构建前端")
    node_bin = shutil.which("node")
    if not node_bin:
        sys.exit("[build] 找不到 node")

    if WEB.exists():
        shutil.rmtree(WEB)
    WEB.mkdir(parents=True)

    # Next standalone 三件套：server.js 树 + .next/static + public
    shutil.copytree(standalone, WEB, dirs_exist_ok=True)
    shutil.copytree(next_dir / "static", WEB / ".next" / "static", dirs_exist_ok=True)
    public = REPO / "frontend" / "public"
    if public.is_dir():
        shutil.copytree(public, WEB / "public", dirs_exist_ok=True)
    node_dst = WEB / "node"
    shutil.copy2(node_bin, node_dst)
    node_dst.chmod(0o755)
    print(f"[build] Resources/web 组装完成（node {node_bin}）")


def build_backend() -> None:
    surreal_src = REPO / "packaging" / "bin" / "surreal"
    if not surreal_src.exists():
        sys.exit("[build] packaging/bin/surreal 缺失，先下载 darwin sidecar")

    # COLLECT/BUNDLE 会整目录删建，先预删防脏（dist/desktop 是纯构建产物）
    if DIST.exists():
        shutil.rmtree(DIST)
    # spec 在构建 venv 里枚举 esperanto provider，必须用项目 venv 的解释器跑
    run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            str(REPO / "packaging" / "open_notebook.spec"),
            "--distpath",
            str(DIST),
            "--workpath",
            str(REPO / "build" / "pyinstaller"),
            "--noconfirm",
        ]
    )
    if not APP_BUNDLE.exists():
        sys.exit(f"[build] 预期产物 {APP_BUNDLE} 不存在（spec 是否丢了 BUNDLE？）")
    # COLLECT 平铺目录是 BUNDLE 的原料副本（约 300MB），删掉只留 .app
    collect_dir = DIST / "OpenNotebook"
    if collect_dir.exists():
        shutil.rmtree(collect_dir)
    RESOURCES.mkdir(parents=True, exist_ok=True)
    surreal_dst = RESOURCES / "surreal"
    shutil.copy2(surreal_src, surreal_dst)
    surreal_dst.chmod(0o755)
    print(f"[build] 后端打包完成 → {APP_BUNDLE}")


def sign_app() -> None:
    # 无开发者账号：ad-hoc 签名。分发给他人时首次打开需右键→打开过 Gatekeeper
    run(["codesign", "--force", "--deep", "--sign", "-", str(APP_BUNDLE)])
    run(["codesign", "--verify", "--deep", "--strict", str(APP_BUNDLE)])


def make_dmg(dmg: Path) -> None:
    if dmg.exists():
        dmg.unlink()
    apps_link = DIST / "Applications"
    if not apps_link.is_symlink():
        apps_link.symlink_to("/Applications")
    run(
        [
            "hdiutil",
            "create",
            "-volname",
            "OpenNotebook",
            "-srcfolder",
            str(DIST),
            "-ov",
            "-format",
            "UDZO",
            str(dmg),
        ]
    )
    print(f"[build] dmg → {dmg}（{dmg.stat().st_size / 1048576:.1f} MB）")


def report() -> None:
    def size(p: Path) -> int:
        if p.is_file():
            return p.stat().st_size
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

    print(f"[build] 应用包：{APP_BUNDLE}")
    for sub in ("Contents/MacOS", "Contents/Frameworks", "Contents/Resources"):
        p = APP_BUNDLE / sub
        mb = size(p) / 1048576 if p.exists() else 0
        print(f"        {sub:<22} {mb:8.1f} MB")
    print(f"        合计                   {size(APP_BUNDLE) / 1048576:8.1f} MB")


def capture(cmd: list[str], env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(
        cmd, cwd=REPO, check=True, capture_output=True, text=True, env=env
    )
    return proc.stdout


def _gh_env() -> dict[str, str]:
    # gh 只认环境变量里的代理；shell 没设时补系统代理（macOS 在系统设置里配的代理不进环境）
    env = dict(os.environ)
    have = {key.upper() for key in env}
    for scheme, url in urllib.request.getproxies().items():
        key = {"http": "HTTP_PROXY", "https": "HTTPS_PROXY", "all": "ALL_PROXY"}.get(
            scheme.lower()
        )
        if key and key not in have:
            env[key] = url
    return env


def dmg_path(version: str, arch: str) -> Path:
    return REPO / "dist" / installer_filename(version, arch)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_bundle_version(app: Path, expected: str) -> None:
    reasons: list[str] = []
    plist_path = app / "Contents" / "Info.plist"
    pyproject_path = app / "Contents" / "Resources" / "pyproject.toml"
    try:
        with open(plist_path, "rb") as f:
            info = plistlib.load(f)
    except FileNotFoundError:
        info = None
        reasons.append(f"缺 {plist_path}")
    if info is not None:
        for key in ("CFBundleShortVersionString", "CFBundleVersion"):
            if info.get(key) != expected:
                reasons.append(f"Info.plist {key}={info.get(key)!r}，应为 {expected}")
    try:
        with open(pyproject_path, "rb") as f:
            bundled = tomllib.load(f)["project"]["version"]
    except (FileNotFoundError, KeyError):
        bundled = None
        reasons.append(f"缺 {pyproject_path} 或其中没有 project.version")
    if bundled is not None and bundled != expected:
        reasons.append(f"包内 pyproject.toml version={bundled!r}，应为 {expected}")
    if reasons:
        sys.exit("[build] 版本自检失败：\n  " + "\n  ".join(reasons))


@dataclass(frozen=True)
class ReleasePlan:
    version: str
    tag: str
    arch: str
    dmg: Path
    sha256: str
    size: int
    repository: str
    commit: str


def read_app_version(pyproject: Path = REPO / "pyproject.toml") -> str:
    with open(pyproject, "rb") as f:
        raw = tomllib.load(f)["project"]["version"]
    try:
        return parse_version_triplet(raw)
    except InvalidInputError:
        sys.exit(
            f"[release] pyproject.toml 的 version={raw!r} 不是三段数字，先改成正式版再发布"
        )


def _repository_from_remote(url: str) -> str | None:
    # https://github.com/u/r(.git) 或 git@github.com:u/r(.git) → u/r
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?/?$", url)
    return m.group(1) if m else None


def preflight(version: str, tag: str, assume_yes: bool) -> str:
    def fail(msg: str) -> NoReturn:
        sys.exit(f"[release] {msg}")

    if shutil.which("gh") is None:
        fail("找不到 gh 命令，先安装 GitHub CLI（brew install gh）")
    try:
        capture(["gh", "auth", "status"])
    except subprocess.CalledProcessError:
        fail("gh 未登录，先 gh auth login")

    # 脏工作区只看已跟踪文件：用户的工作区常态就有会话产物（未跟踪），拦了就永远发不了
    status = capture(["git", "status", "--porcelain", "--untracked-files=no"])
    if status.strip():
        fail("工作区有未提交改动，先提交：\n" + status.rstrip())
    untracked = capture(
        ["git", "status", "--porcelain", "--untracked-files=normal"]
    ).splitlines()
    untracked = [line[3:] for line in untracked if line.startswith("?? ")]
    if untracked:
        preview = "、".join(untracked[:3]) + (
            f" 等 {len(untracked)} 项" if len(untracked) > 3 else ""
        )
        print(
            f"[release] 工作区有 {len(untracked)} 个未跟踪的路径（不影响发布，但不会进这次发布对应的提交）：{preview}"
        )

    url = capture(["git", "remote", "get-url", "origin"]).strip()
    repository = _repository_from_remote(url)
    if not repository:
        fail(f"无法从 origin remote 解析 用户名/仓库名：{url}")

    if capture(["git", "ls-remote", "--tags", "origin", f"refs/tags/{tag}"]).strip():
        fail(f"远端已有同名 tag：{tag}（一个版本号只发一次）")

    branch = capture(["git", "rev-parse", "--abbrev-ref", "HEAD"]).strip()
    if branch == "HEAD":
        fail("当前处于游离 HEAD（没有分支），先切到分支再发布")
    commit = capture(["git", "rev-parse", "HEAD"]).strip()
    remote_head = capture(
        ["git", "ls-remote", "origin", f"refs/heads/{branch}"]
    ).split()
    if not remote_head or remote_head[0] != commit:
        fail(f"当前提交还没推送到 origin/{branch}，先 git push")

    print(
        f"[release] 目标 {repository} · {tag}（commit {commit[:12]}）\n"
        "[release] 发布 Release 会触发 .github/workflows/build-and-release.yml"
        "（多架构 Docker 构建，镜像名指向上游 lfnovo），本命令不改工作流"
    )
    if repository != DEFAULT_UPDATE_REPOSITORY:
        print(
            f"[release] ================= 警告 =================\n"
            f"[release] 目标仓库 {repository} 不是应用默认更新来源 {DEFAULT_UPDATE_REPOSITORY}，\n"
            "[release] 发布后应用内检查不到更新（除非用户配置 OPEN_NOTEBOOK_DESKTOP_UPDATE_REPOSITORY 指向它）\n"
            "[release] =========================================="
        )
    if not assume_yes:
        if (
            input(f"[release] 确认发布到 {repository} 的 {tag}？（y/N）")
            .strip()
            .lower()
            != "y"
        ):
            fail("已取消")
    return repository


def build_installer(version: str, arch: str, reuse: bool) -> ReleasePlan:
    dmg = dmg_path(version, arch)
    record_path = REPO / "dist" / f"{dmg.name}.sha256.json"
    commit = capture(["git", "rev-parse", "HEAD"]).strip()

    if reuse:
        missing = [str(p) for p in (dmg, record_path) if not p.exists()]
        if missing:
            sys.exit(
                "[release] --reuse-dmg 需要已有安装包和校验记录：\n  "
                + "\n  ".join(missing)
                + "\n  去掉 --reuse-dmg 重新打包"
            )
        record = json.loads(record_path.read_text())
        reasons = []
        if record.get("commit") != commit:
            reasons.append(
                f"校验记录的 commit={record.get('commit')} 与当前 HEAD={commit} 不一致"
            )
        actual_sha = sha256_of(dmg)
        if record.get("sha256") != actual_sha:
            reasons.append(f"{dmg.name} 的 sha256 与校验记录不一致")
        if reasons:
            sys.exit(
                "[release] --reuse-dmg 校验不过：\n  "
                + "\n  ".join(reasons)
                + "\n  去掉 --reuse-dmg 重新打包"
            )
        size = dmg.stat().st_size
    else:
        build_frontend()
        # 顺序：先 PyInstaller（COLLECT 整目录删建），自检版本，再组装 Resources，最后签名
        build_backend()
        verify_bundle_version(APP_BUNDLE, version)
        assemble_web()
        sign_app()
        report()
        make_dmg(dmg)
        actual_sha = sha256_of(dmg)
        size = dmg.stat().st_size
        record_path.write_text(
            json.dumps(
                {
                    "version": version,
                    "arch": arch,
                    "commit": commit,
                    "sha256": actual_sha,
                    "size": size,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )

    repository = _repository_from_remote(
        capture(["git", "remote", "get-url", "origin"]).strip()
    )
    if not repository:
        sys.exit("[release] 无法从 origin remote 解析 用户名/仓库名")
    return ReleasePlan(
        version=version,
        tag="v" + version,
        arch=arch,
        dmg=dmg,
        sha256=actual_sha,
        size=size,
        repository=repository,
        commit=commit,
    )


def _gh(cmd: list[str]) -> str:
    try:
        return capture(cmd, env=_gh_env())
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or "").strip().splitlines()
        reason = detail[-1] if detail else "无输出"
        sys.exit(
            f"[release] 命令失败（{' '.join(cmd[:4])}）：{reason}\n  重跑：.venv/bin/python packaging/build_macos.py --release --reuse-dmg --yes"
        )


def _find_release(plan: ReleasePlan) -> dict | None:
    releases = json.loads(
        _gh(["gh", "api", f"repos/{plan.repository}/releases?per_page=100"])
    )
    return next((r for r in releases if r.get("tag_name") == plan.tag), None)


def ensure_draft(plan: ReleasePlan) -> tuple[int, str, list[dict]]:
    release = _find_release(plan)
    if release is None:
        _gh(
            [
                "gh",
                "release",
                "create",
                plan.tag,
                "--draft",
                "--title",
                plan.tag,
                "--generate-notes",
                "--target",
                plan.commit,
                "-R",
                plan.repository,
            ]
        )
        # 刚创建的草稿在列表接口可能延迟可见
        for _ in range(10):
            time.sleep(3)
            release = _find_release(plan)
            if release is not None:
                break
        if release is None:
            sys.exit(
                f"[release] 创建后仍查不到 tag={plan.tag} 的草稿 Release；"
                "直接重跑 --release --reuse-dmg --yes（草稿已建过就不会再建）"
            )
    if not release.get("draft"):
        sys.exit(f"[release] 远端已有非草稿的 {plan.tag}（一个版本号只发一次）")
    upload_url = release["upload_url"].split("{", 1)[0]
    return release["id"], upload_url, release.get("assets", [])


def upload_asset(plan: ReleasePlan, upload_url: str, assets: list[dict]) -> None:
    for asset in assets:
        if (
            asset.get("name") == plan.dmg.name
            and asset.get("size") == plan.size
            and asset.get("digest") == f"sha256:{plan.sha256}"
        ):
            print(f"[release] 草稿已有校验一致的附件，跳过上传：{asset.get('name')}")
            return
    _gh(
        [
            "gh",
            "api",
            "--method",
            "POST",
            f"{upload_url}?name={plan.dmg.name}",
            "--input",
            str(plan.dmg),
            "-H",
            "Content-Type: application/octet-stream",
        ]
    )
    print(f"[release] 附件已上传：{plan.dmg.name}")


def verify_remote_asset(plan: ReleasePlan) -> None:
    release = _find_release(plan)
    if release is None:
        sys.exit(f"[release] 校验失败：查不到 tag={plan.tag} 的 Release")
    asset = next(
        (a for a in release.get("assets", []) if a.get("name") == plan.dmg.name), None
    )
    if asset is None:
        sys.exit(
            f"[release] 校验失败：Release 里没有 {plan.dmg.name}；草稿保留，直接重跑即可补传"
        )
    reasons = []
    if asset.get("size") != plan.size:
        reasons.append(f"远端 size={asset.get('size')}，本地 {plan.size}")
    digest = asset.get("digest")
    if not digest:
        reasons.append("远端附件没有 digest，应用端下载后没法校验，不能发布")
    elif digest != f"sha256:{plan.sha256}":
        reasons.append(f"远端 digest={digest}，本地 sha256:{plan.sha256}")
    if reasons:
        sys.exit(
            "[release] 远端附件校验不一致：\n  "
            + "\n  ".join(reasons)
            + "\n  草稿保留，直接重跑"
        )


def publish(plan: ReleasePlan, release_id: int) -> None:
    _gh(
        [
            "gh",
            "api",
            "--method",
            "PATCH",
            f"repos/{plan.repository}/releases/{release_id}",
            "-F",
            "draft=false",
        ]
    )
    print(f"[release] 草稿已发布：{plan.repository} 的 {plan.tag}")


def wait_latest(plan: ReleasePlan) -> None:
    expected_digest = f"sha256:{plan.sha256}"
    for _ in range(10):
        time.sleep(3)
        try:
            latest = json.loads(
                capture(
                    ["gh", "api", f"repos/{plan.repository}/releases/latest"],
                    env=_gh_env(),
                )
            )
        except subprocess.CalledProcessError:
            continue  # 发布刚落定时 latest 可能 404，等下一轮
        if latest.get("tag_name") != plan.tag:
            continue
        asset = next(
            (a for a in latest.get("assets", []) if a.get("name") == plan.dmg.name),
            None,
        )
        if (
            asset
            and asset.get("size") == plan.size
            and asset.get("digest") == expected_digest
        ):
            print(f"[release] releases/latest 已同步到 {plan.tag}，附件校验一致")
            try:
                capture(["git", "fetch", "origin", "tag", plan.tag])
            except subprocess.CalledProcessError:
                print(
                    "[release] 本地 fetch tag 失败（不影响发布，需要时手动 git fetch）"
                )
            return
    sys.exit(
        f"[release] 已发布但最新 Release 接口尚未同步，稍后手动核对 {plan.repository} 的 {plan.tag}"
    )


def release(args: argparse.Namespace) -> None:
    version = read_app_version()
    tag = "v" + version
    try:
        arch = macos_arch()
    except InvalidInputError as e:
        sys.exit(f"[release] 无法识别本机架构：{e}")
    preflight(version, tag, args.yes or args.dry_run)
    plan = build_installer(version, arch, args.reuse_dmg)
    print(
        f"[release] 版本 {plan.version} · tag {plan.tag}\n"
        f"[release] 安装包 {plan.dmg.name}（{plan.size / 1048576:.1f} MB）\n"
        f"[release] sha256 {plan.sha256}"
    )
    if args.dry_run:
        print("[release] --dry-run：未创建 tag、草稿，未上传")
        return
    release_id, upload_url, assets = ensure_draft(plan)
    upload_asset(plan, upload_url, assets)
    verify_remote_asset(plan)
    publish(plan, release_id)
    wait_latest(plan)
    print(
        f"[release] 完成：{plan.repository} 已发布 {plan.tag}，应用内更新检查即可发现"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--skip-frontend", action="store_true", help="跳过 npm run build（已有产物时）"
    )
    parser.add_argument(
        "--clean-next",
        action="store_true",
        help="构建前全清 frontend/.next（默认不清，保护运行中的 next dev）",
    )
    parser.add_argument("--no-dmg", action="store_true", help="只出 .app，不打包 dmg")
    parser.add_argument(
        "--release",
        action="store_true",
        help="发布 dmg 到 fork 的 GitHub Release（流程见 DESKTOP_PACKAGING_NOTES.md §9）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="（需 --release）只构建不碰远端，打印发布计划",
    )
    parser.add_argument(
        "--reuse-dmg",
        action="store_true",
        help="（需 --release）跳过打包，复用 dist/ 里校验一致的安装包（失败重跑用）",
    )
    parser.add_argument("--yes", action="store_true", help="跳过发布前确认")
    args = parser.parse_args(argv)

    if args.dry_run and not args.release:
        parser.error("--dry-run 需要同时给 --release")
    if args.reuse_dmg and not args.release:
        parser.error("--reuse-dmg 需要同时给 --release")
    if args.release and args.no_dmg:
        parser.error("--release 与 --no-dmg 不能同时用（发布产物就是 dmg）")

    if args.release:
        release(args)
        return 0

    version = read_app_version()
    if args.clean_next:
        next_dir = REPO / "frontend" / ".next"
        if next_dir.exists():
            shutil.rmtree(next_dir)
    if not args.skip_frontend:
        build_frontend()
    # 顺序：先 PyInstaller（COLLECT 整目录删建），自检版本，再组装 Resources，最后签名
    build_backend()
    verify_bundle_version(APP_BUNDLE, version)
    assemble_web()
    sign_app()
    report()
    if not args.no_dmg:
        try:
            arch = macos_arch()
        except InvalidInputError as e:
            sys.exit(f"[build] 无法识别本机架构：{e}")
        make_dmg(dmg_path(version, arch))
    return 0


if __name__ == "__main__":
    sys.exit(main())
