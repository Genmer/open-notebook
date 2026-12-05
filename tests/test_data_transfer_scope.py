"""Registration check for the data-transfer export scope.

Every table a forward migration defines must either travel in export/import
packages (ALL_TABLES in commands/data_transfer_commands.py) or carry a reason
in NON_EXPORTED_TABLES below; otherwise these tests fail.
"""

import re
from pathlib import Path
from typing import Set

import pytest

import commands.data_transfer_commands as dtc
from open_notebook.database.async_migrate import AsyncMigration

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "open_notebook" / "database" / "migrations"

_DEFINE_TABLE_RE = re.compile(
    r"\bDEFINE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+|OVERWRITE\s+)?[`⟨]?(\w+)[`⟩]?",
    re.IGNORECASE,
)
_REMOVE_TABLE_RE = re.compile(
    r"\bREMOVE\s+TABLE\s+(?:IF\s+EXISTS\s+)?[`⟨]?(\w+)[`⟩]?",
    re.IGNORECASE,
)

# 迁移里没有 DEFINE TABLE、但运行时确实存在的表
TABLES_CREATED_OUTSIDE_MIGRATIONS = frozenset({"model", "command", "_sbl_migrations"})

# open_notebook 表本身没有同名成员：它是一张单例配置记录，导出时按
# content_settings / default_prompts / annotation_settings / default_models
# 四个成员名拆出去（都在 ALL_TABLES 里），所以表名本身并入导出范围。
OPEN_NOTEBOOK_SINGLETON_EXPORTS = frozenset({"open_notebook"})

EXPORT_SCOPE = set(dtc.ALL_TABLES) | OPEN_NOTEBOOK_SINGLETON_EXPORTS

# 不导出的表 -> 一句理由
NON_EXPORTED_TABLES = {
    # 每次模型调用的用量流水（ADR-010），属于本机运行统计，不随库迁移
    "model_usage": "per-call usage ledger (ADR-010), local runtime stats",
    # 后台任务记录，由任务执行器在运行时建表，换环境后这些任务不存在
    "command": "background job records, created by the worker at runtime",
    # 迁移版本记录，由目标库自己维护
    "_sbl_migrations": "migration version bookkeeping, owned by the target DB",
    # 对话会话历史，依赖本机的 sqlite 检查点文件，只导这张表无法还原
    "chat_session": "chat sessions depend on local sqlite checkpoint files",
    # 对话会话归属到笔记本或来源的关系；对话会话不导出，这些行导入后必然
    # 被跳过，所以不再导出（旧包带着也能导入，见 RETIRED_MEMBER_TABLES）
    "refers_to": "chat-session ownership edge; sessions never travel",
    # 导出和导入任务自己的进度记录，不是用户数据
    "data_transfer_state": "transfer job progress records, not user data",
    # 软考规则引擎的技术版本缓存（迁移 42），可以重新生成
    "ga_anchor_cache": "ruankao rule-engine cache (migration 42), regenerable",
    # 软考规则引擎的概念缓存（迁移 42），可以重新生成
    "ruankao_concept_cache": "ruankao concept cache (migration 42), regenerable",
    # 播客三张表之一；本机播客配置是未改动的出厂示例，用户已决定不纳入
    "episode_profile": "podcast sample data (factory defaults), not user data",
    # 同上
    "speaker_profile": "podcast sample data (factory defaults), not user data",
    # 同上
    "episode": "podcast sample data (factory defaults), not user data",
    # 迁移 1 建的播客配置表，代码里没有任何读写，是空表
    "podcast_config": "empty table from migration 1, never read or written",
}


def _migration_files() -> list:
    return sorted(
        (
            p
            for p in MIGRATIONS_DIR.glob("*.surrealql")
            if not p.name.endswith("_down.surrealql")
        ),
        key=lambda p: int(p.name.split(".")[0]),
    )


def _defined_tables() -> Set[str]:
    """Tables the forward migrations define, processed in statement order:
    REMOVE drops a name and a later DEFINE re-adds it (migration 7 rebuilds
    speaker_profile after dropping it)."""
    tables: Set[str] = set()
    for path in _migration_files():
        sql = AsyncMigration.from_file(str(path)).sql
        events = [
            (m.start(), True, m.group(1)) for m in _DEFINE_TABLE_RE.finditer(sql)
        ] + [(m.start(), False, m.group(1)) for m in _REMOVE_TABLE_RE.finditer(sql)]
        keyword_count = len(re.findall(r"\bDEFINE\s+TABLE\b", sql, re.IGNORECASE))
        parsed_defines = sum(1 for _, defined, _ in events if defined)
        assert keyword_count == parsed_defines, (
            f"{path.name}: 有 DEFINE TABLE 语句没解析出表名"
        )
        for _, defined, name in sorted(events):
            if defined:
                tables.add(name)
            else:
                tables.discard(name)
    return tables


def test_migrations_are_readable():
    tables = _defined_tables()
    for anchor in ("notebook", "source", "chat_context_pref"):
        assert anchor in tables, f"读不到迁移或锚点表缺失: {anchor}"


def assert_all_tables_registered(defined: Set[str]) -> None:
    unregistered = defined - EXPORT_SCOPE - set(NON_EXPORTED_TABLES)
    assert not unregistered, (
        f"迁移里定义的这些表既不在导出范围，也没有登记不导出的理由: "
        f"{sorted(unregistered)}。处理办法二选一：加入 data_transfer_commands.py "
        f"的导出清单，或登记到本文件 NON_EXPORTED_TABLES 并写明理由。"
    )


def test_every_defined_table_is_registered():
    assert_all_tables_registered(_defined_tables())


def test_unregistered_table_fails_check_and_names_the_table():
    with pytest.raises(AssertionError, match="brand_new_table"):
        assert_all_tables_registered(_defined_tables() | {"brand_new_table"})


def test_not_exported_list_has_no_stale_entries():
    known = _defined_tables() | TABLES_CREATED_OUTSIDE_MIGRATIONS
    stale = set(NON_EXPORTED_TABLES) - known
    assert not stale, (
        f"不导出清单里登记的这些表在迁移里找不到（已改名或删除？）: {sorted(stale)}"
    )


def test_no_table_is_both_exported_and_excluded():
    both = EXPORT_SCOPE & set(NON_EXPORTED_TABLES)
    assert not both, f"这些表同时在导出范围和不导出清单里，矛盾: {sorted(both)}"


def test_retired_members_are_listed_as_not_exported():
    assert set(dtc.RETIRED_MEMBER_TABLES) <= set(NON_EXPORTED_TABLES)
