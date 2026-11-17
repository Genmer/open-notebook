"""软考论文结构识别 service：读取存储结果 / 触发重新识别。

识别引擎是纯函数（domain.ruankao_essay_structure），这里负责取 Source
全文、落库/清行和响应组装。非论文来源不落行（重复识别为非论文时删除
既有行），论文来源 upsert 覆盖。
"""

from typing import Any, Dict, List

from loguru import logger
from surrealdb import RecordID

from open_notebook.database.repository import ensure_record_id
from open_notebook.domain.notebook import Source
from open_notebook.domain.ruankao_essay_structure import (
    EssayStructureResult,
    assert_structure_invariants,
    detect_essay_structure,
)
from open_notebook.domain.ruankao_essay_structure_record import (
    RuankaoEssayStructureRecord,
)
from open_notebook.exceptions import DatabaseOperationError, InvalidInputError


def _validate_source_id(source_id: str) -> RecordID:
    stripped = (source_id or "").strip()
    if not stripped:
        raise InvalidInputError("source_id cannot be empty")
    try:
        rid = ensure_record_id(stripped)
    except Exception:
        raise InvalidInputError(f"Invalid source_id: {source_id}")
    if rid.table_name != "source":
        raise InvalidInputError("source_id must be a source record id")
    return rid


def _unanalyzed(source_id: str) -> Dict[str, Any]:
    return {
        "source_id": source_id,
        "analyzed": False,
        "is_essay": False,
        "overall_confidence": None,
        "sections": [],
        "created": None,
        "updated": None,
    }


def _to_payload(source_id: str, record: RuankaoEssayStructureRecord) -> Dict[str, Any]:
    sections: List[Dict[str, Any]] = list(record.sections or [])
    return {
        "source_id": source_id,
        "analyzed": True,
        "is_essay": bool(record.sections),
        "overall_confidence": record.confidence,
        "sections": sections,
        "created": str(record.created) if record.created else None,
        "updated": str(record.updated) if record.updated else None,
    }


async def get_stored(source_id: str) -> Dict[str, Any]:
    """已存储的识别结果；无行返回未识别形态。"""
    rid = _validate_source_id(source_id)  # 非法 id -> InvalidInputError -> 400
    record = await RuankaoEssayStructureRecord.get_by_source(str(rid))
    if record is None or not record.sections:
        return _unanalyzed(str(rid))
    return _to_payload(str(rid), record)


async def analyze(source_id: str) -> Dict[str, Any]:
    """对来源全文跑一次识别：论文 upsert，非论文清行不落。"""
    rid = _validate_source_id(source_id)
    source = await Source.get(str(rid))  # NotFoundError -> 404
    full_text = source.full_text or ""
    result: EssayStructureResult = detect_essay_structure(full_text)
    if not result.is_essay:
        await RuankaoEssayStructureRecord.delete_for_source(str(rid))
        return _unanalyzed(str(rid))

    try:
        # 写库前再自检一次引擎不变量；违反说明引擎有 bug，拒绝落行
        assert_structure_invariants(full_text, result.sections)
    except AssertionError as e:
        logger.error(
            f"Essay structure invariants violated for {source_id}: {e}; refusing to store"
        )
        raise DatabaseOperationError("Essay structure invariants violated")

    record = await RuankaoEssayStructureRecord.upsert_for_source(str(rid), result)
    return _to_payload(str(rid), record)
