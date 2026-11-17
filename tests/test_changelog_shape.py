"""CHANGELOG.md 结构规则（AGENTS.md：单 [Unreleased]，每类型只一节）。

纯文本断言，不依赖数据库（同迁移 SQL 文本测试的姿势）。
"""

from pathlib import Path
from typing import List

CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"


def _unreleased_block() -> List[str]:
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "## [Unreleased]")
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return lines[start:end]


def test_changelog_has_single_unreleased_section():
    assert CHANGELOG.read_text(encoding="utf-8").count("## [Unreleased]") == 1


def test_creation_mode_entry_appears_exactly_once():
    block = "\n".join(_unreleased_block())
    assert block.count("Creation mode for project environments") == 1


def test_unreleased_has_no_duplicate_type_sections():
    headers = [line.strip() for line in _unreleased_block() if line.startswith("### ")]
    duplicates = sorted({h for h in headers if headers.count(h) > 1})
    assert duplicates == []
