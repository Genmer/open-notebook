"""软考论文分段识别 endpoints（/api/ruankao/essay-structure）。

GET 读已存储结果（无行=未识别形态），POST 对来源全文重新识别并覆盖/
清行。识别结果供论文工作台读模式分段渲染使用。
"""

from fastapi import APIRouter, HTTPException
from loguru import logger

from api.models import (
    RuankaoEssayStructureAnalyzeRequest,
    RuankaoEssayStructureResponse,
)
from api.ruankao_essay_structure_service import analyze, get_stored
from open_notebook.exceptions import OpenNotebookError

router = APIRouter()


@router.get("/ruankao/essay-structure", response_model=RuankaoEssayStructureResponse)
async def read_essay_structure(source_id: str) -> RuankaoEssayStructureResponse:
    try:
        data = await get_stored(source_id)
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.exception(f"Error reading essay structure: {e}")
        raise HTTPException(status_code=500, detail="Error reading essay structure")
    return RuankaoEssayStructureResponse(**data)


@router.post(
    "/ruankao/essay-structure/analyze", response_model=RuankaoEssayStructureResponse
)
async def analyze_essay_structure(
    request: RuankaoEssayStructureAnalyzeRequest,
) -> RuankaoEssayStructureResponse:
    try:
        data = await analyze(request.source_id)
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.exception(f"Error analyzing essay structure: {e}")
        raise HTTPException(status_code=500, detail="Error analyzing essay structure")
    return RuankaoEssayStructureResponse(**data)
