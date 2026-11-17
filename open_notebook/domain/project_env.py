"""Project environment domain (软考项目环境).

A project_env is a reusable project setting for exam-essay writing: a period,
a source type (real | mock) and five narrative fields. Status lifecycle:
pending -> verified | needs_review | failed; only the verified_snapshot is
ever injected into chat prompts.
"""

from datetime import datetime
from typing import Any, ClassVar, Dict, List, Optional

from pydantic import model_validator

from open_notebook.domain.base import ObjectModel
from open_notebook.domain.project_env_rules import MONTH_RE, SOURCE_TYPES
from open_notebook.exceptions import InvalidInputError

NAME_MAX_CHARS = 100
INDUSTRY_MAX_CHARS = 20
# mock 生成的公司所在行业默认值（公司自研视角的行业背景）
DEFAULT_INDUSTRY = "物流行业"

STATUSES = (
    "pending",
    "verified",
    "needs_review",
    "failed",
    "material_pending",
    "material_ready",
    "creation_pending",
)

# 创造模式（生成素材流）的五个素材框，固定生成顺序
CREATION_STAGES = (
    "background",
    "tech_stack",
    "tuning_process",
    "problems_solutions",
    "generic_paragraph",
)

TEXT_FIELDS = (
    "background",
    "tech_background",
    "tuning_process",
    "problems_solutions",
    "my_role",
    "scale",
)

# Editing any of these invalidates verification and re-triggers a full run.
VERIFICATION_TRIGGER_FIELDS = (
    "background",
    "tech_background",
    "tuning_process",
    "problems_solutions",
    "my_role",
    "scale",
    "period_start",
    "period_end",
)


class ProjectEnv(ObjectModel):
    table_name: ClassVar[str] = "project_env"
    # keywords 不在此列：迁移 36 起库 schema 为非空 array<string>，
    # 允许写 NONE 会直接被 SurrealDB 拒绝（PRD/手动 real 建环境即踩）
    nullable_fields: ClassVar[set[str]] = {
        "industry",
        "tuning_process",
        "problems_solutions",
        "my_role",
        "scale",
        "draft_content",
        "verified_snapshot",
        "pending_claims",
        "time_adjusted",
        "ai_assisted",
        "verification_progress",
        "verification_token",
        "active_job_id",
        "materials",
        "materials_selection",
        "generic_paragraph",
        "generic_background",
        "generic_closing",
        "prd_content",
        "prd_filename",
        "creation_draft",
        "tech_cards",
    }

    def _prepare_save_data(self) -> Dict[str, Any]:
        # Progress is written only by the fenced conditional UPDATE in the
        # verify command; a full-field save here would replay a stale in-memory
        # {} over the live progress. Drop it from every save.
        data = super()._prepare_save_data()
        data.pop("verification_progress", None)
        return data

    name: str
    background: str = ""
    period_start: str = ""
    period_end: str = ""
    source_type: str
    # 非 Optional：库 schema（迁移 36）要求 array<string>，API 边界负责把缺省折叠成 []
    keywords: List[str] = []
    # mock 生成时公司所在行业（公司自研视角）
    industry: Optional[str] = None
    tech_background: str = ""
    tuning_process: Optional[str] = None
    problems_solutions: Optional[str] = None
    my_role: Optional[str] = None
    scale: Optional[str] = None
    status: str = "pending"
    draft_content: Optional[Dict[str, Any]] = None
    verified_snapshot: Optional[Dict[str, Any]] = None
    pending_claims: Optional[List[Dict[str, Any]]] = None
    time_adjusted: Optional[Dict[str, Any]] = None
    ai_assisted: Optional[Dict[str, Any]] = None
    verification_progress: Optional[Dict[str, Any]] = None
    verification_token: Optional[str] = None
    active_job_id: Optional[str] = None
    # 素材/路线候选 store 与用户提交的选择（形状见迁移 38 与素材端点契约）
    materials: Optional[Dict[str, Any]] = None
    materials_selection: Optional[Dict[str, Any]] = None
    # 用户内容：不进快照、不触发验证、mock 重生成也不清（迁移 39/46）
    generic_paragraph: Optional[str] = None
    generic_background: Optional[str] = None
    generic_closing: Optional[str] = None
    # PRD 原稿持久化（文本与文件名，迁移 43）
    prd_content: Optional[str] = None
    prd_filename: Optional[str] = None
    # 创造模式（生成素材流）：逐框草稿/确认状态与通道输入（迁移 44）
    creation_draft: Optional[Dict[str, Any]] = None
    # 收口后选中的技术栈结构化卡片（迁移 44）
    tech_cards: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def enforce_project_env_rules(self) -> "ProjectEnv":
        if not self.name.strip():
            raise InvalidInputError("name cannot be empty")
        if len(self.name) > NAME_MAX_CHARS:
            raise InvalidInputError(f"name exceeds {NAME_MAX_CHARS} characters")
        if self.source_type not in SOURCE_TYPES:
            raise InvalidInputError(
                f"source_type must be one of {', '.join(SOURCE_TYPES)}"
            )
        if self.status not in STATUSES:
            raise InvalidInputError(f"status must be one of {', '.join(STATUSES)}")
        for period in (self.period_start, self.period_end):
            if period and not MONTH_RE.match(period):
                raise InvalidInputError(
                    f"period '{period}' must use the YYYY.MM format"
                )
        if self.industry and len(self.industry.strip()) > INDUSTRY_MAX_CHARS:
            raise InvalidInputError(f"industry exceeds {INDUSTRY_MAX_CHARS} characters")
        return self

    def candidate_fields(self) -> Dict[str, Any]:
        """The candidate text under verification: draft_content while a mock
        run is pending, the main fields once promoted (or for real sources)."""
        source: Any = self
        if self.source_type == "mock" and self.draft_content:
            source = self.draft_content
        if isinstance(source, dict):
            return {field: source.get(field) for field in TEXT_FIELDS}
        return {field: getattr(source, field, None) for field in TEXT_FIELDS}

    def text_for(self, field: str) -> str:
        return str(self.candidate_fields().get(field) or "")

    def apply_candidate_text(self, field: str, text: str) -> None:
        """Write a corrected text back to whichever object currently holds the
        candidate (draft_content for a pending mock, main field otherwise)."""
        if self.source_type == "mock" and self.draft_content:
            self.draft_content[field] = text
        else:
            setattr(self, field, text)

    def build_snapshot(self) -> Dict[str, Any]:
        """Freeze the (already verified) candidate into the injection source."""
        candidate = self.candidate_fields()
        snapshot: Dict[str, Any] = {
            "name": self.name,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "source_type": self.source_type,
            "frozen_at": datetime.now().isoformat(),
        }
        snapshot.update(candidate)
        return snapshot

    def promote_draft(self) -> None:
        """Copy a verified mock draft into the main text fields."""
        if self.draft_content:
            for field in TEXT_FIELDS:
                value = self.draft_content.get(field)
                setattr(self, field, value if isinstance(value, str) else None)
