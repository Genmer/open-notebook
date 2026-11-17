"""软考论文结构识别结果存储（ADR-021）。

每个 source 至多一行（migration 45 的 UNIQUE 索引兜底）：sections 存引擎
输出的分段数组（FLEXIBLE object，照 source_annotation.text_anchor 的坑先例），
不复制正文内容，正文仍以 source.full_text 为准。
"""

from dataclasses import asdict
from typing import Any, ClassVar, Dict, List, Optional, Union

from loguru import logger
from pydantic import field_validator
from surrealdb import RecordID

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel
from open_notebook.domain.ruankao_essay_structure import EssayStructureResult
from open_notebook.exceptions import DatabaseOperationError, InvalidInputError


class RuankaoEssayStructureRecord(ObjectModel):
    table_name: ClassVar[str] = "ruankao_essay_structure"
    nullable_fields: ClassVar[set[str]] = {"sections", "confidence"}

    source: Union[str, RecordID]
    sections: Optional[List[Dict[str, Any]]] = None
    confidence: Optional[float] = None

    @field_validator("source", mode="before")
    @classmethod
    def parse_source_ref(cls, value: Any) -> Any:
        if isinstance(value, str) and value:
            return ensure_record_id(value)
        return value

    @classmethod
    async def get_by_source(
        cls, source_id: str
    ) -> Optional["RuankaoEssayStructureRecord"]:
        try:
            rows = await repo_query(
                "SELECT * FROM ruankao_essay_structure WHERE source = $source_id",
                {"source_id": ensure_record_id(source_id)},
            )
            return cls(**rows[0]) if rows else None
        except InvalidInputError:
            raise
        except Exception as e:
            logger.error(f"Error fetching essay structure for {source_id}: {e}")
            raise DatabaseOperationError("Failed to fetch essay structure")

    @classmethod
    async def upsert_for_source(
        cls, source_id: str, result: EssayStructureResult
    ) -> "RuankaoEssayStructureRecord":
        """UNIQUE 冲突转 update：同一 source 重复识别覆盖旧分段。"""
        rid = ensure_record_id(source_id)
        payload: Dict[str, Any] = {
            "sections": [asdict(s) for s in result.sections],
            "confidence": result.overall_confidence,
        }
        try:
            existing = await repo_query(
                "SELECT id FROM ruankao_essay_structure WHERE source = $source_id",
                {"source_id": rid},
            )
            if existing:
                await repo_query(
                    "UPDATE $id SET sections = $sections, confidence = $confidence, "
                    "updated = time::now()",
                    {"id": ensure_record_id(str(existing[0]["id"])), **payload},
                )
            else:
                await repo_query(
                    "CREATE ruankao_essay_structure SET "
                    "source = $source_id, sections = $sections, "
                    "confidence = $confidence",
                    {"source_id": rid, **payload},
                )
        except InvalidInputError:
            raise
        except Exception as e:
            logger.error(f"Error upserting essay structure for {source_id}: {e}")
            raise DatabaseOperationError("Failed to save essay structure")
        stored = await cls.get_by_source(source_id)
        assert stored is not None, "upsert must leave a stored row"
        return stored

    @classmethod
    async def delete_for_source(cls, source_id: str) -> None:
        """非论文来源不落行；再次识别为非论文时清掉旧结果。"""
        try:
            await repo_query(
                "DELETE ruankao_essay_structure WHERE source = $source_id",
                {"source_id": ensure_record_id(source_id)},
            )
        except InvalidInputError:
            raise
        except Exception as e:
            logger.error(f"Error deleting essay structure for {source_id}: {e}")
            raise DatabaseOperationError("Failed to delete essay structure")
