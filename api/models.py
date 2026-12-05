from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# Notebook models
class NotebookCreate(BaseModel):
    name: str = Field(..., description="Name of the notebook")
    description: str = Field(default="", description="Description of the notebook")


class NotebookUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Name of the notebook")
    description: Optional[str] = Field(None, description="Description of the notebook")
    archived: Optional[bool] = Field(
        None, description="Whether the notebook is archived"
    )


class NotebookResponse(BaseModel):
    id: str
    name: str
    description: str
    archived: bool
    created: str
    updated: str
    source_count: int
    note_count: int


class RecentlyViewedResponse(BaseModel):
    type: Literal["notebook", "source"]
    id: str
    title: str
    last_viewed_at: str


# Study artifact models
class ArtifactCreate(BaseModel):
    """Request to generate a study artifact (stored as an AI note)."""

    artifact_type: Literal[
        "study_guide",
        "faq",
        "flashcards",
        "essay_draft",
        "comparison",
        "mindmap",
    ] = Field(..., description="Kind of artifact to generate")
    instruction: Optional[str] = Field(
        None, description="Optional free-text instructions for the generator"
    )
    context_config: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "Same protocol as POST /chat/context: {sources: {id: status}, "
            "notes: {id: status}} with 'not in' / 'insights' / 'full content'"
        ),
    )


class ArtifactJobResponse(BaseModel):
    job_id: str
    status: str
    artifact_type: str
    message: str


# Search models
class NotebookScopeMixin(BaseModel):
    """Optional notebook scope shared by Search and Ask requests (#574, #87).

    Both `notebook_id` (single, the shape #574 proposed and existing clients
    already send) and `notebook_ids` (several) are accepted; `scope_notebook_ids`
    merges them. An empty scope means the whole knowledge base.
    """

    notebook_id: Optional[str] = Field(
        None, description="Restrict results to a single notebook"
    )
    notebook_ids: Optional[List[str]] = Field(
        None,
        max_length=50,
        description="Restrict results to these notebooks (omit or empty for all)",
    )

    @property
    def scope_notebook_ids(self) -> List[str]:
        # Keep empty strings so validation rejects them instead of silently
        # widening the scope to the whole knowledge base.
        merged: List[str] = []
        for nb_id in [self.notebook_id, *(self.notebook_ids or [])]:
            if nb_id is not None and nb_id not in merged:
                merged.append(nb_id)
        return merged


class SearchRequest(NotebookScopeMixin):
    query: str = Field(..., description="Search query")
    type: Literal["text", "vector"] = Field("text", description="Search type")
    limit: int = Field(100, description="Maximum number of results", ge=1, le=1000)
    search_sources: bool = Field(True, description="Include sources in search")
    search_notes: bool = Field(True, description="Include notes in search")
    minimum_score: float = Field(
        0.2, description="Minimum score for vector search", ge=0, le=1
    )


class SearchResponse(BaseModel):
    results: List[Dict[str, Any]] = Field(..., description="Search results")
    total_count: int = Field(..., description="Total number of results")
    search_type: str = Field(..., description="Type of search performed")


class AskRequest(NotebookScopeMixin):
    question: str = Field(..., description="Question to ask the knowledge base")
    strategy_model: str = Field(..., description="Model ID for query strategy")
    answer_model: str = Field(..., description="Model ID for individual answers")
    final_answer_model: str = Field(..., description="Model ID for final answer")


class AskResponse(BaseModel):
    answer: str = Field(..., description="Final answer from the knowledge base")
    question: str = Field(..., description="Original question")


# Models API models
class ModelCreate(BaseModel):
    name: str = Field(..., description="Model name (e.g., gpt-5-mini, claude, gemini)")
    provider: str = Field(
        ..., description="Provider name (e.g., openai, anthropic, gemini)"
    )
    type: str = Field(
        ...,
        description="Model type (language, embedding, text_to_speech, speech_to_text)",
    )
    credential: Optional[str] = Field(
        None, description="Credential ID to link this model to"
    )


class ModelResponse(BaseModel):
    id: str
    name: str
    provider: str
    type: str
    credential: Optional[str] = None
    created: str
    updated: str
    # Estimated pricing, CNY per 1M tokens (see open_notebook.ai.model_pricing).
    price_input_per_m: Optional[float] = None
    price_output_per_m: Optional[float] = None
    price_source: Optional[str] = None
    price_matched_key: Optional[str] = None
    price_fetched_at: Optional[str] = None


class ModelPriceUpdate(BaseModel):
    """Manual price entry, CNY per 1M tokens."""

    price_input_per_m: float = Field(..., ge=0)
    price_output_per_m: float = Field(..., ge=0)


class ModelPriceRefreshResponse(BaseModel):
    id: str
    price_input_per_m: Optional[float] = None
    price_output_per_m: Optional[float] = None
    price_source: Optional[str] = None
    price_matched_key: Optional[str] = None
    price_fetched_at: Optional[str] = None
    found: bool = False


class DefaultModelsResponse(BaseModel):
    default_chat_model: Optional[str] = None
    default_transformation_model: Optional[str] = None
    large_context_model: Optional[str] = None
    default_text_to_speech_model: Optional[str] = None
    default_speech_to_text_model: Optional[str] = None
    default_embedding_model: Optional[str] = None
    default_tools_model: Optional[str] = None
    default_qa_model: Optional[str] = None


class ProviderAvailabilityResponse(BaseModel):
    available: List[str] = Field(..., description="List of available providers")
    unavailable: List[str] = Field(..., description="List of unavailable providers")
    supported_types: Dict[str, List[str]] = Field(
        ..., description="Provider to supported model types mapping"
    )


# Transformations API models
class TransformationCreate(BaseModel):
    name: str = Field(..., description="Transformation name")
    title: str = Field(..., description="Display title for the transformation")
    description: str = Field(
        ..., description="Description of what this transformation does"
    )
    prompt: str = Field(..., description="The transformation prompt")
    apply_default: bool = Field(
        False, description="Whether to apply this transformation by default"
    )
    model_id: Optional[str] = Field(
        None, description="Model ID to use by default for this transformation"
    )


class TransformationUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Transformation name")
    title: Optional[str] = Field(
        None, description="Display title for the transformation"
    )
    description: Optional[str] = Field(
        None, description="Description of what this transformation does"
    )
    prompt: Optional[str] = Field(None, description="The transformation prompt")
    apply_default: Optional[bool] = Field(
        None, description="Whether to apply this transformation by default"
    )
    model_id: Optional[str] = Field(
        None, description="Model ID to use by default for this transformation"
    )


class TransformationResponse(BaseModel):
    id: str
    name: str
    title: str
    description: str
    prompt: str
    apply_default: bool
    model_id: Optional[str] = None
    created: str
    updated: str


class TransformationExecuteRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    transformation_id: str = Field(
        ..., description="ID of the transformation to execute"
    )
    input_text: str = Field(..., description="Text to transform")
    model_id: Optional[str] = Field(
        None, description="Model ID to use for this transformation run"
    )


class TransformationExecuteResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    output: str = Field(..., description="Transformed text")
    transformation_id: str = Field(..., description="ID of the transformation used")
    model_id: Optional[str] = Field(None, description="Model ID used")


# Default Prompt API models
class DefaultPromptResponse(BaseModel):
    transformation_instructions: str = Field(
        ..., description="Default transformation instructions"
    )


class DefaultPromptUpdate(BaseModel):
    transformation_instructions: str = Field(
        ..., description="Default transformation instructions"
    )


# Notes API models
class NoteCreate(BaseModel):
    title: Optional[str] = Field(None, description="Note title")
    content: str = Field(..., description="Note content")
    note_type: Optional[str] = Field("human", description="Type of note (human, ai)")
    notebook_id: Optional[str] = Field(
        None, description="Notebook ID to add the note to"
    )


class NoteUpdate(BaseModel):
    title: Optional[str] = Field(None, description="Note title")
    content: Optional[str] = Field(None, description="Note content")
    note_type: Optional[str] = Field(None, description="Type of note (human, ai)")


class NoteResponse(BaseModel):
    id: str
    title: Optional[str]
    content: Optional[str]
    note_type: Optional[str]
    created: str
    updated: str
    command_id: Optional[str] = None


# Source annotation API models (PDR-003)
class PdfQuadPayload(BaseModel):
    x1: float = Field(..., description="Left edge in PDF user space (y up)")
    y1: float = Field(..., description="Bottom edge in PDF user space")
    x2: float = Field(..., description="Right edge in PDF user space")
    y2: float = Field(..., description="Top edge in PDF user space")


class PdfAnchorPayload(BaseModel):
    page: int = Field(..., ge=1, description="1-based page number")
    quads: List[PdfQuadPayload] = Field(
        ..., min_length=1, description="Rectangle set covering the selection"
    )


class TextAnchorPayload(BaseModel):
    quote: str = Field(..., min_length=1, description="Selected text")
    prefix: str = Field("", description="Text immediately before the quote")
    suffix: str = Field("", description="Text immediately after the quote")
    start_offset: int = Field(0, ge=0)
    end_offset: int = Field(0, ge=0)
    section_title: Optional[str] = None


class SourceAnnotationCreate(BaseModel):
    source_id: str = Field(..., description="Source the annotation belongs to")
    color: str = Field(
        ..., description="Semantic color token (gold/fern/plum/slate/clay)"
    )
    line_style: str = Field(
        "wavy", description="Underline shape: wavy | straight | mark (highlighter)"
    )
    body: Optional[str] = Field(None, description="Annotation text (optional)")
    display_position: Optional[str] = Field(
        None,
        description=(
            "Body presentation slot; MVP always persists NULL regardless of "
            "the value sent (PDR-003 ruling 9)"
        ),
    )
    quote: Optional[str] = Field(None, description="Redundant quote for overviews")
    text_anchor: Optional[TextAnchorPayload] = None
    pdf_anchor: Optional[PdfAnchorPayload] = None


class SourceAnnotationUpdate(BaseModel):
    color: Optional[str] = None
    line_style: Optional[str] = None
    body: Optional[str] = None
    display_position: Optional[str] = None
    quote: Optional[str] = None
    text_anchor: Optional[TextAnchorPayload] = None
    pdf_anchor: Optional[PdfAnchorPayload] = None


class SourceAnnotationResponse(BaseModel):
    id: str
    source: str
    color: str
    line_style: str
    body: Optional[str] = None
    display_position: Optional[str] = None
    quote: Optional[str] = None
    text_anchor: Optional[Dict[str, object]] = None
    pdf_anchor: Optional[Dict[str, object]] = None
    page: Optional[int] = None
    start_offset: Optional[int] = None
    created: str
    updated: str


class AnnotationSettingsPayload(BaseModel):
    color_names: Dict[str, str] = Field(
        default_factory=dict,
        description="Custom semantic names per color token (i18n defaults apply elsewhere)",
    )


class AnnotationSettingsResponse(BaseModel):
    id: str
    color_names: Dict[str, str]


# Embedding API models
class EmbedRequest(BaseModel):
    item_id: str = Field(..., description="ID of the item to embed")
    item_type: str = Field(..., description="Type of item (source, note)")
    async_processing: bool = Field(
        False, description="Process asynchronously in background"
    )


class EmbedResponse(BaseModel):
    success: bool = Field(..., description="Whether embedding was successful")
    message: str = Field(..., description="Result message")
    item_id: str = Field(..., description="ID of the item that was embedded")
    item_type: str = Field(..., description="Type of item that was embedded")
    command_id: Optional[str] = Field(
        None, description="Command ID for async processing"
    )


# Rebuild request/response models
class RebuildRequest(BaseModel):
    mode: Literal["existing", "all", "missing"] = Field(
        ...,
        description=(
            "Rebuild mode: 'existing' only re-embeds items with embeddings, "
            "'all' embeds everything, 'missing' only embeds sources without a "
            "completed embedding (sources-only)"
        ),
    )
    include_sources: bool = Field(True, description="Include sources in rebuild")
    include_notes: bool = Field(True, description="Include notes in rebuild")
    include_insights: bool = Field(True, description="Include insights in rebuild")


class RebuildResponse(BaseModel):
    command_id: str = Field(..., description="Command ID to track progress")
    total_items: int = Field(..., description="Estimated number of items to process")
    message: str = Field(..., description="Status message")


class RebuildProgress(BaseModel):
    processed: int = Field(..., description="Number of items processed")
    total: int = Field(..., description="Total items to process")
    percentage: float = Field(..., description="Progress percentage")


class RebuildStats(BaseModel):
    sources: int = Field(0, description="Sources processed")
    notes: int = Field(0, description="Notes processed")
    insights: int = Field(0, description="Insights processed")
    failed: int = Field(0, description="Failed items")


class RebuildStatusResponse(BaseModel):
    command_id: str = Field(..., description="Command ID")
    status: str = Field(..., description="Status: queued, running, completed, failed")
    progress: Optional[RebuildProgress] = None
    stats: Optional[RebuildStats] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error_message: Optional[str] = None


class EmbeddingStatusSummary(BaseModel):
    total_sources: int = Field(..., description="Sources with non-empty full_text")
    completed: int = Field(..., description="Sources with a completed embedding")
    queued: int = Field(..., description="Sources queued for embedding")
    running: int = Field(..., description="Sources currently embedding")
    failed: int = Field(..., description="Sources whose last embedding failed")
    partial: int = Field(..., description="Sources partially embedded")
    not_embedded: int = Field(..., description="Sources never embedded")
    pending: int = Field(
        ..., description="not_embedded + failed + partial: still worth embedding"
    )


# Source grouping API models (views + hierarchical groups)
class SourceViewCreate(BaseModel):
    name: str = Field(..., description="View name (1-100 chars after strip)")
    view_type: Literal["ai_content", "ai_title", "custom"] = Field(
        ..., description="View type"
    )


class SourceViewUpdate(BaseModel):
    name: Optional[str] = Field(None, description="New view name (1-100 chars)")


class SourceViewResponse(BaseModel):
    id: str
    name: str
    view_type: str
    is_default: bool = Field(..., description="True for the two built-in views")
    last_classified_at: Optional[str] = None
    classify_progress: Optional[Dict[str, Any]] = None
    created: Optional[str] = None
    updated: Optional[str] = None


class SourceGroupCreate(BaseModel):
    name: str = Field(..., description="Group name (1-100 chars after strip)")
    parent_id: Optional[str] = Field(
        None, description="Parent group id; omit or null for a root group"
    )


class SourceGroupUpdate(BaseModel):
    name: Optional[str] = Field(None, description="New group name (1-100 chars)")
    parent_id: Optional[str] = Field(
        None, description="New parent group id; null moves the group to the root"
    )


class SourceGroupResponse(BaseModel):
    id: str
    view_id: str
    name: str
    parent_id: Optional[str] = None
    source_count: int
    created: Optional[str] = None
    updated: Optional[str] = None


class ViewDeleteResponse(BaseModel):
    deleted_groups: int


class GroupDeleteResponse(BaseModel):
    deleted_groups: int
    deleted_sources: int


class GroupMembersRequest(BaseModel):
    source_ids: List[str] = Field(
        ..., description="Source ids (1-100 items); validated in the service"
    )


class GroupMembersResponse(BaseModel):
    moved: int


class ViewUngroupResponse(BaseModel):
    removed: int


class CopyFailure(BaseModel):
    source_id: str
    reason: str = Field(..., description="Failure reason, truncated to 200 chars")


class CopyToGroupResponse(BaseModel):
    created: List[str]
    failed: List[CopyFailure]


class ClassifyViewResponse(BaseModel):
    command_id: str = Field(
        ..., description="Job id to poll via GET /api/commands/jobs/{id}"
    )


# Settings API models
class SettingsResponse(BaseModel):
    default_content_processing_engine_doc: Optional[str] = None
    default_content_processing_engine_url: Optional[str] = None
    default_embedding_option: Optional[str] = None
    auto_delete_files: Optional[str] = None
    docling_ocr: Optional[bool] = None
    docling_formulas: Optional[bool] = None
    docling_vision: Optional[bool] = None
    youtube_preferred_languages: Optional[List[str]] = None
    # Raw DB values: None means "not set, follow env var / default".
    chunk_size: Optional[int] = None
    chunk_overlap: Optional[int] = None
    min_chunk_size: Optional[int] = None
    embedding_batch_size: Optional[int] = None
    usage_tracking_enabled: Optional[bool] = None
    # Read-only resolved values (DB > env > default) for display.
    effective_chunk_size: int
    effective_chunk_overlap: int
    effective_min_chunk_size: int
    effective_embedding_batch_size: int


class SettingsUpdate(BaseModel):
    default_content_processing_engine_doc: Optional[str] = None
    default_content_processing_engine_url: Optional[str] = None
    default_embedding_option: Optional[str] = None
    auto_delete_files: Optional[str] = None
    docling_ocr: Optional[bool] = None
    docling_formulas: Optional[bool] = None
    docling_vision: Optional[bool] = None
    youtube_preferred_languages: Optional[List[str]] = None
    chunk_size: Optional[int] = Field(None, ge=100)
    chunk_overlap: Optional[int] = Field(None, ge=0)
    min_chunk_size: Optional[int] = Field(None, ge=0)
    embedding_batch_size: Optional[int] = Field(None, ge=1)
    usage_tracking_enabled: Optional[bool] = None


# Sources API models
class AssetModel(BaseModel):
    file_path: Optional[str] = None
    url: Optional[str] = None


class SourceCreate(BaseModel):
    # Backward compatibility: support old single notebook_id
    notebook_id: Optional[str] = Field(
        None, description="Notebook ID to add the source to (deprecated, use notebooks)"
    )
    # New multi-notebook support
    notebooks: Optional[List[str]] = Field(
        None,
        max_length=50,
        description="List of notebook IDs to add the source to (max 50)",
    )
    # Required fields
    type: str = Field(..., description="Source type: link, upload, or text")
    url: Optional[str] = Field(None, description="URL for link type")
    file_path: Optional[str] = Field(None, description="File path for upload type")
    content: Optional[str] = Field(None, description="Text content for text type")
    text_format: Optional[Literal["txt", "md"]] = Field(
        None, description="Save format for text type sources (filename extension)"
    )
    title: Optional[str] = Field(None, description="Source title")
    transformations: Optional[List[str]] = Field(
        default_factory=list,
        max_length=50,
        description="Transformation IDs to apply (max 50)",
    )
    embed: bool = Field(False, description="Whether to embed content for vector search")
    delete_source: bool = Field(
        False, description="Whether to delete uploaded file after processing"
    )
    # New async processing support
    async_processing: bool = Field(
        False, description="Whether to process source asynchronously"
    )

    @model_validator(mode="after")
    def validate_notebook_fields(self):
        # Ensure only one of notebook_id or notebooks is provided
        if self.notebook_id is not None and self.notebooks is not None:
            raise ValueError(
                "Cannot specify both 'notebook_id' and 'notebooks'. Use 'notebooks' for multi-notebook support."
            )

        # Convert single notebook_id to notebooks array for internal processing
        if self.notebook_id is not None:
            self.notebooks = [self.notebook_id]
            # Keep notebook_id for backward compatibility in response

        # Set empty array if no notebooks specified (allow sources without notebooks)
        if self.notebooks is None:
            self.notebooks = []

        return self


class SourceUpdate(BaseModel):
    title: Optional[str] = Field(None, description="Source title")
    topics: Optional[List[str]] = Field(None, description="Source topics")


class SourceEmbeddingStatus(BaseModel):
    status: Literal[
        "not_embedded", "queued", "running", "completed", "partial", "failed"
    ]
    embedded_chunks: int = 0
    total_chunks: Optional[int] = None
    error: Optional[str] = None
    command_id: Optional[str] = None


SourceProcessingStepKey = Literal[
    "extraction", "embedding", "transformation", "completion"
]
SourceProcessingStepStatus = Literal[
    "pending", "in_progress", "done", "failed", "skipped", "unknown"
]


class SourceProcessingStep(BaseModel):
    key: SourceProcessingStepKey
    status: SourceProcessingStepStatus
    current: Optional[int] = None  # in_progress 分子（嵌入=embedded_chunks，转换=m）
    total: Optional[int] = None  # 分母（转换=N；嵌入 total_chunks 空则 None）
    error: Optional[str] = None  # failed 时的截断错误


class SourceResponse(BaseModel):
    id: str
    title: Optional[str]
    topics: Optional[List[str]]
    asset: Optional[AssetModel]
    full_text: Optional[str]
    embedded: bool
    embedded_chunks: int
    file_available: Optional[bool] = None
    created: str
    updated: str
    # New fields for async processing
    command_id: Optional[str] = None
    status: Optional[str] = None
    processing_info: Optional[Dict] = None
    # Notebook associations
    notebooks: Optional[List[str]] = None
    embedding: Optional[SourceEmbeddingStatus] = None
    # True when the rule engine recognizes the full text as a 软考 essay
    is_essay: bool = False


class SourceListResponse(BaseModel):
    id: str
    title: Optional[str]
    topics: Optional[List[str]]
    asset: Optional[AssetModel]
    embedded: bool  # Boolean flag indicating if source has embeddings
    embedded_chunks: int  # Number of embedded chunks
    insights_count: int
    created: str
    updated: str
    file_available: Optional[bool] = None
    # Status fields for async processing
    command_id: Optional[str] = None
    status: Optional[str] = None
    processing_info: Optional[Dict[str, Any]] = None
    embedding_status: Optional[str] = None
    # True when the rule engine recognizes the full text as a 软考 essay
    is_essay: bool = False


class SourceTitleResponse(BaseModel):
    id: str
    title: Optional[str]


class SourceTypeGroupResponse(BaseModel):
    key: str
    count: int


# Insights API models
class SourceInsightResponse(BaseModel):
    id: str
    source_id: str
    insight_type: str
    content: str
    # Optional: insights created before migration 19 have no timestamps,
    # and the API must return null for them (never the string "None").
    created: Optional[str] = None
    updated: Optional[str] = None


class InsightCreationResponse(BaseModel):
    """Response for async insight creation."""

    status: Literal["pending"] = "pending"
    message: str = "Insight generation started"
    source_id: str
    transformation_id: str
    command_id: Optional[str] = None


class SaveAsNoteRequest(BaseModel):
    notebook_id: Optional[str] = Field(None, description="Notebook ID to add note to")


class CreateSourceInsightRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    transformation_id: str = Field(..., description="ID of transformation to apply")
    model_id: Optional[str] = Field(
        None, description="Model ID (uses default if not provided)"
    )


class SourceSectionAnalysisRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    section_title: str = Field(
        ..., max_length=300, description="Title of the section to analyze"
    )
    section_text: str = Field(..., description="Extracted text of the section")
    page_start: Optional[int] = Field(
        None, description="1-based first page of the section"
    )
    page_end: Optional[int] = Field(
        None, description="1-based last page of the section"
    )
    locale: str = Field("en-US", description="UI locale for the answer language")


class SourceSectionAnalysisResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    analysis_markdown: str = Field(..., description="Section analysis as markdown")
    model_name: Optional[str] = Field(None, description="Name of the model used")
    provider: Optional[str] = Field(None, description="Provider of the model used")
    truncated: bool = Field(
        False, description="True when the section text was truncated before analysis"
    )


class SourceSectionAnalysisSubmitResponse(BaseModel):
    """Async handshake for POST /sources/{id}/sections/analyze: the analysis
    itself lands in the command job result (GET /commands/jobs/{job_id})."""

    model_config = ConfigDict(protected_namespaces=())

    job_id: str = Field(..., description="Submitted command job id")
    status: str = Field("submitted", description="Submission status")


# Source status response
class SourceInsightJob(BaseModel):
    # One run_transformation command for this source (recent ones only; the
    # UI watches new/running entries and shows terminal failures).
    command_id: str
    transformation_id: Optional[str] = None
    transformation_title: Optional[str] = None
    status: str
    error_message: Optional[str] = None


class SourceStatusResponse(BaseModel):
    status: Optional[str] = Field(None, description="Processing status")
    message: str = Field(..., description="Descriptive message about the status")
    processing_info: Optional[Dict[str, Any]] = Field(
        None, description="Detailed processing information"
    )
    command_id: Optional[str] = Field(None, description="Command ID if available")
    embedding: Optional[SourceEmbeddingStatus] = None
    steps: Optional[List[SourceProcessingStep]] = None
    insight_jobs: Optional[List[SourceInsightJob]] = Field(
        None, description="Recent insight-generation jobs for this source"
    )


class PassageLocateResponse(BaseModel):
    """Best-matching excerpt for a clicked citation's surrounding answer text.

    score is the n-gram overlap fraction between the answer window and the
    returned quote (0-1); the UI falls back to a plain source open when it is
    low or the endpoint 404s.
    """

    source_id: str
    chunk_order: int
    quote: str
    score: float


# Error response
class ErrorResponse(BaseModel):
    error: str
    message: str


# API Key Configuration models
class SetApiKeyRequest(BaseModel):
    """Request to set an API key for a provider."""

    api_key: Optional[str] = Field(None, description="API key for the provider")
    base_url: Optional[str] = Field(
        None, description="Base URL for URL-based providers (Ollama, OpenAI-compatible)"
    )
    endpoint: Optional[str] = Field(None, description="Endpoint URL for Azure OpenAI")
    api_version: Optional[str] = Field(None, description="API version for Azure OpenAI")
    endpoint_llm: Optional[str] = Field(
        None, description="Service-specific endpoint for LLM (Azure)"
    )
    endpoint_embedding: Optional[str] = Field(
        None, description="Service-specific endpoint for embedding (Azure)"
    )
    endpoint_stt: Optional[str] = Field(
        None, description="Service-specific endpoint for STT (Azure)"
    )
    endpoint_tts: Optional[str] = Field(
        None, description="Service-specific endpoint for TTS (Azure)"
    )
    service_type: Optional[Literal["llm", "embedding", "stt", "tts"]] = Field(
        None,
        description="Service type for OpenAI-compatible providers (llm, embedding, stt, tts)",
    )
    # Vertex AI specific fields
    vertex_project: Optional[str] = Field(
        None, description="Google Cloud Project ID for Vertex AI"
    )
    vertex_location: Optional[str] = Field(
        None, description="Google Cloud Region for Vertex AI (e.g., us-central1)"
    )
    vertex_credentials_path: Optional[str] = Field(
        None, description="Path to Google Cloud service account JSON file"
    )

    @field_validator(
        "api_key",
        "base_url",
        "endpoint",
        "api_version",
        "endpoint_llm",
        "endpoint_embedding",
        "endpoint_stt",
        "endpoint_tts",
        "vertex_project",
        "vertex_location",
        "vertex_credentials_path",
        mode="before",
    )
    @classmethod
    def validate_not_empty_string(cls, v: Optional[str]) -> Optional[str]:
        """Reject empty strings - convert to None or raise error."""
        if v is not None:
            stripped = v.strip()
            if not stripped:
                return None  # Treat empty/whitespace-only as None
            return stripped
        return v


class ApiKeyStatusResponse(BaseModel):
    """Response showing which providers are configured and their source."""

    configured: Dict[str, bool] = Field(
        ..., description="Map of provider name to whether it is configured"
    )
    source: Dict[str, Literal["database", "environment", "none"]] = Field(
        ...,
        description="Map of provider name to configuration source (database, environment, or none)",
    )
    encryption_configured: bool = Field(
        ...,
        description="Whether OPEN_NOTEBOOK_ENCRYPTION_KEY is set (required to store keys in database)",
    )


class TestConnectionResponse(BaseModel):
    """Response from testing a provider connection."""

    provider: str = Field(..., description="Provider name that was tested")
    success: bool = Field(..., description="Whether connection test succeeded")
    message: str = Field(..., description="Result message with details")


class MigrateFromEnvRequest(BaseModel):
    """Request to migrate API keys from environment variables to database."""

    force: bool = Field(
        False, description="Force overwrite existing database configurations"
    )


class MigrationResult(BaseModel):
    """Response from migrating API keys from environment to database."""

    message: str = Field(..., description="Summary message")
    migrated: List[str] = Field(
        default_factory=list, description="Providers successfully migrated"
    )
    skipped: List[str] = Field(
        default_factory=list, description="Providers skipped (already in DB)"
    )
    errors: List[str] = Field(
        default_factory=list, description="Migration errors by provider"
    )


# Notebook delete cascade models
# Credential models

# Kept in sync with the provider registry
# (open_notebook/ai/provider_registry.py PROVIDERS — the backend source of
# truth). A Literal can't be built at runtime, so this is the one remaining
# manual copy; tests/test_credential_provider_validation.py enforces the sync.
# The frontend consumes GET /api/providers at runtime and needs no edit.
SupportedProvider = Literal[
    "openai",
    "anthropic",
    "google",
    "groq",
    "mistral",
    "deepseek",
    "xai",
    "openrouter",
    "dashscope",
    "zhipu",
    "minimax",
    "xiaomi_mimo",
    "xiaomi_mimo_token_plan",
    "novita",
    "siliconflow",
    "zai",
    "ppq",
    "cohere",
    "voyage",
    "elevenlabs",
    "deepgram",
    "ollama",
    "omlx",
    "azure",
    "vertex",
    "openai_compatible",
    "anthropic_compatible",
]


class ProviderInfoResponse(BaseModel):
    """Provider metadata from the provider registry."""

    name: str = Field(..., description="Provider identifier (e.g. openai)")
    display_name: str = Field(..., description="Human-friendly provider name")
    modalities: List[str] = Field(
        ..., description="Default modalities supported by the provider"
    )
    docs_url: Optional[str] = Field(
        None, description="Where to get an API key / set the provider up"
    )
    env_configured: bool = Field(
        ..., description="Whether the provider is configured via environment variables"
    )


class CapabilitiesResponse(BaseModel):
    """Runtime availability of the opt-in heavy extraction engines.

    Reflects what is actually importable/reachable in this container — not merely
    what the OPEN_NOTEBOOK_ENABLE_* flags request — so the UI can gate engine
    options honestly (e.g. still show "unavailable" while a first-boot install
    is in progress). See docs/7-DEVELOPMENT/decisions/ADR-007-optin-runtimes.md.
    """

    docling_available: bool = Field(
        ...,
        description="Docling is installed: the docling document engine, OCR toggle and image sources work.",
    )
    crawl4ai_available: bool = Field(
        ...,
        description="Crawl4AI is usable: the local package is installed OR a remote server is configured.",
    )
    crawl4ai_remote_configured: bool = Field(
        ...,
        description="A remote Crawl4AI endpoint is configured via CRAWL4AI_API_URL (no local install needed).",
    )


def validate_url_key_provider_required_fields(
    provider: Optional[str],
    base_url: Optional[str],
    api_key: Optional[str],
) -> None:
    """Shared required-field rule for providers that need BOTH a base URL and an
    API key (currently anthropic_compatible).

    Called from both the create path (CreateCredentialRequest validator, which sees
    the full request payload) and the update path
    (credentials_service.ensure_provider_required_fields, which runs against the
    merged credential). Raises ValueError when a required field is missing.
    """
    if (provider or "").lower() == "anthropic_compatible":
        if not base_url or not str(base_url).strip():
            raise ValueError("Anthropic-compatible credentials require a base URL")
        if not api_key or not str(api_key).strip():
            raise ValueError("Anthropic-compatible credentials require an API key")


class CreateCredentialRequest(BaseModel):
    """Request to create a new credential."""

    name: str = Field(..., description="Credential name")
    provider: SupportedProvider = Field(
        ..., description="Provider name (openai, anthropic, etc.)"
    )
    modalities: List[str] = Field(
        default_factory=list,
        description="Supported modalities (language, embedding, text_to_speech, speech_to_text)",
    )
    api_key: Optional[str] = Field(None, description="API key (stored encrypted)")
    base_url: Optional[str] = Field(None, description="Base URL")
    endpoint: Optional[str] = Field(None, description="Endpoint URL (Azure)")
    api_version: Optional[str] = Field(None, description="API version (Azure)")
    endpoint_llm: Optional[str] = Field(None, description="LLM endpoint")
    endpoint_embedding: Optional[str] = Field(None, description="Embedding endpoint")
    endpoint_stt: Optional[str] = Field(None, description="STT endpoint")
    endpoint_tts: Optional[str] = Field(None, description="TTS endpoint")
    project: Optional[str] = Field(None, description="Project ID (Vertex)")
    location: Optional[str] = Field(None, description="Location (Vertex)")
    credentials_path: Optional[str] = Field(
        None, description="Credentials file path (Vertex)"
    )
    num_ctx: Optional[int] = Field(
        None, description="Context window size (Ollama only; defaults to 8192)"
    )

    @model_validator(mode="after")
    def _validate_provider_required_fields(self):
        validate_url_key_provider_required_fields(
            self.provider, self.base_url, self.api_key
        )
        return self


class UpdateCredentialRequest(BaseModel):
    """Request to update an existing credential."""

    name: Optional[str] = Field(None, description="Credential name")
    modalities: Optional[List[str]] = Field(None, description="Supported modalities")
    api_key: Optional[str] = Field(None, description="API key (stored encrypted)")
    base_url: Optional[str] = Field(None, description="Base URL")
    endpoint: Optional[str] = Field(None, description="Endpoint URL")
    api_version: Optional[str] = Field(None, description="API version")
    endpoint_llm: Optional[str] = Field(None, description="LLM endpoint")
    endpoint_embedding: Optional[str] = Field(None, description="Embedding endpoint")
    endpoint_stt: Optional[str] = Field(None, description="STT endpoint")
    endpoint_tts: Optional[str] = Field(None, description="TTS endpoint")
    project: Optional[str] = Field(None, description="Project ID")
    location: Optional[str] = Field(None, description="Location")
    credentials_path: Optional[str] = Field(None, description="Credentials path")
    num_ctx: Optional[int] = Field(
        None, description="Context window size (Ollama only; defaults to 8192)"
    )


class CredentialResponse(BaseModel):
    """Response for a credential (never includes api_key)."""

    id: str
    name: str
    provider: str
    modalities: List[str]
    base_url: Optional[str] = None
    endpoint: Optional[str] = None
    api_version: Optional[str] = None
    endpoint_llm: Optional[str] = None
    endpoint_embedding: Optional[str] = None
    endpoint_stt: Optional[str] = None
    endpoint_tts: Optional[str] = None
    project: Optional[str] = None
    location: Optional[str] = None
    credentials_path: Optional[str] = None
    num_ctx: Optional[int] = None
    has_api_key: bool = False
    created: str
    updated: str
    model_count: int = 0
    decryption_error: Optional[str] = None


class CredentialDeleteResponse(BaseModel):
    """Response for credential deletion."""

    message: str
    deleted_models: int = 0


class DiscoveredModelResponse(BaseModel):
    """A model discovered from a provider."""

    name: str
    provider: str
    model_type: Optional[str] = None
    description: Optional[str] = None


class DiscoverModelsResponse(BaseModel):
    """Response from model discovery."""

    credential_id: str
    provider: str
    discovered: List[DiscoveredModelResponse]


class RegisterModelData(BaseModel):
    """A model to register with user-specified type."""

    name: str
    provider: str
    model_type: str  # Required: user specifies the type


class RegisterModelsRequest(BaseModel):
    """Request to register discovered models."""

    models: List[RegisterModelData]


class RegisterModelsResponse(BaseModel):
    """Response from model registration."""

    created: int
    existing: int


class NotebookDeletePreview(BaseModel):
    notebook_id: str = Field(..., description="ID of the notebook")
    notebook_name: str = Field(..., description="Name of the notebook")
    note_count: int = Field(..., description="Number of notes that will be deleted")
    exclusive_source_count: int = Field(
        ..., description="Number of sources only in this notebook"
    )
    shared_source_count: int = Field(
        ..., description="Number of sources shared with other notebooks"
    )


class NotebookDeleteResponse(BaseModel):
    message: str = Field(..., description="Success message")
    deleted_notes: int = Field(..., description="Number of notes deleted")
    deleted_sources: int = Field(..., description="Number of exclusive sources deleted")
    unlinked_sources: int = Field(
        ..., description="Number of sources unlinked from notebook"
    )
    deleted_chat_sessions: int = Field(
        ..., description="Number of chat sessions deleted"
    )


# Usage API models
class UsageTotals(BaseModel):
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_tokens: int = 0
    estimated_cost_cny: Optional[float] = None


class UsageByModel(BaseModel):
    model_name: Optional[str] = None
    provider: Optional[str] = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_tokens: int = 0
    estimated_cost_cny: Optional[float] = None


class UsageByDay(BaseModel):
    day: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class UsageDayModel(BaseModel):
    day: str
    model_name: Optional[str] = None
    total_tokens: int = 0


class UsageSummaryResponse(BaseModel):
    totals: UsageTotals
    previous_totals: UsageTotals
    by_model: List[UsageByModel]
    by_day: List[UsageByDay]
    daily_by_model: List[UsageDayModel] = []
    # Models seen in the window that have no stored price: their tokens are
    # excluded from estimated_cost_cny.
    unpriced_models: List[str] = []


class UsageRecord(BaseModel):
    id: Optional[str] = None
    created: Optional[datetime] = None
    day: Optional[str] = None
    model_name: Optional[str] = None
    provider: Optional[str] = None
    model_id: Optional[str] = None
    call_type: Optional[str] = None
    correlation_id: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    is_estimated: bool = False
    success: bool = True
    error: Optional[str] = None


class UsageRecordsResponse(BaseModel):
    records: List[UsageRecord]
    total: int


class UsageClearResponse(BaseModel):
    deleted: int


# Data transfer (export/import) models
class DataTransferStartResponse(BaseModel):
    command_id: str = Field(..., description="ID of the submitted command job")
    message: str = Field(..., description="Human-readable confirmation")


class TransferProgress(BaseModel):
    stage: Optional[str] = None
    percent: int = 0
    message: Optional[str] = None
    error: Optional[str] = None
    # Structured per-item progress ({table,current,total,item,...}) the frontend
    # renders with localized templates; None for stages without item detail.
    detail: Optional[Dict[str, Any]] = None
    # Last detail per finished stage id, so stage rows keep their result stats
    # across page refreshes.
    stages: Optional[Dict[str, Dict[str, Any]]] = None


class ExportSummary(BaseModel):
    package_filename: str
    package_size_bytes: int = 0
    package_type: Literal["full", "models"] = "full"
    counts: Dict[str, int] = {}
    files_skipped: int = 0
    # First MAX_SKIPPED_FILE_DETAILS entries; files_skipped stays the total.
    skipped_files: List[Dict[str, str]] = []
    duration_seconds: Optional[float] = None
    embedding_model_id: Optional[str] = None
    embedding_dimension: Optional[int] = None
    exported_at: Optional[str] = None


class ExportStatusResponse(BaseModel):
    # none | queued | running | completed | failed
    status: Literal["none", "queued", "running", "completed", "failed"]
    command_id: Optional[str] = None
    progress: Optional[TransferProgress] = None
    summary: Optional[ExportSummary] = None


class TransferWarning(BaseModel):
    # Mirrors commands.data_transfer_commands.TransferWarning: stable code +
    # interpolation params so the frontend can localize; the raw English text
    # in `warnings` stays as fallback.
    code: str
    params: Dict[str, Any] = {}


class ImportSummary(BaseModel):
    imported: Dict[str, int] = {}
    skipped: Dict[str, int] = {}
    warnings: List[str] = []
    warning_codes: List[TransferWarning] = []
    embedding_model_id: Optional[str] = None
    embedding_dimension: Optional[int] = None
    duration_seconds: Optional[float] = None


class ImportStatusResponse(BaseModel):
    status: Literal["none", "queued", "running", "completed", "failed"]
    command_id: Optional[str] = None
    progress: Optional[TransferProgress] = None
    summary: Optional[ImportSummary] = None


class PackageDeleteResponse(BaseModel):
    deleted: bool


class ExportStartRequest(BaseModel):
    # models: only credential/model/default_models (API keys in plain text!)
    # notebooks: topic package restricted to the given notebook ids
    scope: Literal["full", "models", "notebooks"] = "full"
    include_models: bool = False
    notebook_ids: List[str] = []


class ExportEstimateResponse(BaseModel):
    """Pre-export preview: exact counts/asset sizes, sampled text volume.

    estimated_package_bytes is a deflated-zip approximation shown with a "~"
    by the UI, not a promise.
    """

    scope: str
    notebook_ids: List[str] = []
    notebooks: int
    sources: int
    notes: int
    insights: int
    embeddings: int
    asset_files: int
    asset_bytes: int
    text_chars: int
    estimated_package_bytes: int


class ImportScanConflictItem(BaseModel):
    kind: Literal["credential", "model"]
    id: str
    local: Dict[str, Any] = {}
    package: Dict[str, Any] = {}
    diff_fields: List[str] = []
    default_action: Literal["skip", "overwrite"] = "skip"


class ChunkSessionCreateRequest(BaseModel):
    """Start (or resume) a chunked import upload for one zip package."""

    filename: str
    total_size: int
    chunk_size: int
    total_chunks: int
    # Stable per file (name+size+mtime client-side); the same key resumes its
    # unfinished session instead of starting from zero.
    client_key: Optional[str] = None


class ChunkSessionResponse(BaseModel):
    upload_id: str
    filename: str
    total_size: int
    chunk_size: int
    total_chunks: int
    uploaded_chunks: List[int] = []


class ChunkUploadResponse(BaseModel):
    received: int
    size: int


class ChunkCompleteRequest(BaseModel):
    # Optional whole-package integrity check (hex sha256 of the merged zip).
    sha256: Optional[str] = None


class ImportScanResponse(BaseModel):
    scan_id: str
    package_type: Literal["full", "models"]
    format_version: int
    counts: Dict[str, int] = {}
    conflicts: List[ImportScanConflictItem] = []
    decisions_required: int = 0


class ImportDecisionIn(BaseModel):
    kind: Literal["credential", "model"]
    id: str
    action: Literal["skip", "overwrite"]


class ImportExecuteRequest(BaseModel):
    scan_id: str
    decisions: List[ImportDecisionIn] = []


# Task Center (aggregated view over the surreal-commands table)
class TaskProgress(BaseModel):
    kind: str
    embedded_chunks: Optional[int] = None
    total_chunks: Optional[int] = None
    stage: Optional[str] = None
    percent: Optional[int] = None
    message: Optional[str] = None
    elapsed_seconds: Optional[float] = None
    stopwatch: Optional[str] = None
    token_count: Optional[int] = None
    stream_text: Optional[str] = None


class StageInfo(BaseModel):
    id: str
    title: str
    desc: Optional[str] = None
    description: Optional[str] = None
    status: str = "pending"


class LiveProgressTokenStats(BaseModel):
    is_model: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    tokens_per_sec: float = 0.0
    tokens_per_second: Optional[float] = None
    model: Optional[str] = None
    chunks: Optional[int] = None
    total_chunks: Optional[int] = None


class JobLiveProgressResponse(BaseModel):
    job_id: str
    command: str
    status: str
    stage: str
    stage_index: int = 0
    total_stages: int = 4
    stages: List[StageInfo] = Field(default_factory=list)
    percent: int = 0
    elapsed_seconds: float = 0.0
    stopwatch: str = "00:00"
    token_count: int = 0
    tokens: LiveProgressTokenStats = Field(default_factory=LiveProgressTokenStats)
    stream_text: Optional[str] = None
    message: Optional[str] = None
    logs: List[Dict[str, Any]] = Field(default_factory=list)
    created: Optional[str] = None
    updated: Optional[str] = None
    error_message: Optional[str] = None


class TaskEntry(BaseModel):
    id: str
    name: str
    type: str = Field(..., description="Task bucket: insight/embedding/…")
    target: Optional[str] = Field(None, description="Resource title the task acts on")
    status: str
    retryable: bool = Field(
        ..., description="Whether the retry endpoint accepts this command"
    )
    progress: Optional[TaskProgress] = None
    error_message: Optional[str] = None
    created: Optional[str] = None
    updated: Optional[str] = None


class TaskListResponse(BaseModel):
    tasks: List[TaskEntry] = []
    total: int = 0
    counts: Dict[str, int] = {}


# Storage usage page
class StorageTableStats(BaseModel):
    count: int = 0
    estimated_bytes: int = 0
    # embeddings only: average vector width across stored chunks
    dimensions: int = 0


class StorageDiskSection(BaseModel):
    bytes: int = 0
    files: int = 0


class StorageExportEstimate(BaseModel):
    # last_package: real size of the most recent export zip;
    # estimated: extrapolated from sampled compression ratios
    basis: Literal["last_package", "estimated"]
    estimated_bytes: int


class StorageSummaryResponse(BaseModel):
    database: Dict[str, Any] = Field(
        ...,
        description="Per-table estimates keyed by table name plus estimated_bytes total",
    )
    disk: Dict[str, Any] = Field(
        ...,
        description="Real on-disk usage: root path, total_bytes, per-directory sections",
    )
    export_estimate: StorageExportEstimate
    totals: Dict[str, int] = Field(
        ..., description="database_bytes and disk_bytes roll-ups"
    )


class ContextTreeSource(BaseModel):
    id: str
    title: Optional[str] = None
    insights_count: int = 0
    # Derived from the source_embedding table (source has no embedded column);
    # drives the row-level embed-state dot in the Gemini sources column.
    embedded: bool = False
    embedding_status: Optional[str] = None


class ContextTreeGroup(BaseModel):
    id: str
    name: str
    parent_id: Optional[str] = None


class ContextTreeMembership(BaseModel):
    source_id: str
    group_id: str


class NotebookContextTreeResponse(BaseModel):
    """Folder tree + notebook sources for the chat context picker."""

    sources: List[ContextTreeSource] = []
    groups: List[ContextTreeGroup] = []
    memberships: List[ContextTreeMembership] = []


class WebSearchRequest(BaseModel):
    query: str
    mode: Literal["fast", "deep"] = "fast"
    limit: int = 5


class WebSearchItem(BaseModel):
    id: str
    title: str
    url: str
    snippet: str


class WebSearchResponse(BaseModel):
    query: str
    mode: str
    results: List[WebSearchItem]


# Agents API models (PDR-004)
class AgentCreate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    name: str = Field(..., max_length=100, description="Unique agent name")
    system_prompt: str = Field(
        ..., description="Persona injected into the chat system prompt"
    )
    description: Optional[str] = Field(None, max_length=500)
    model: Optional[str] = Field(None, description="Model record id, e.g. 'model:abc'")
    temperature: Optional[float] = Field(None, ge=0, le=2)
    max_tokens: Optional[int] = Field(None, gt=0)
    enabled: bool = True
    sort_order: int = Field(0, ge=0)


class AgentUpdate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    name: Optional[str] = Field(None, max_length=100)
    system_prompt: Optional[str] = None
    description: Optional[str] = Field(None, max_length=500)
    model: Optional[str] = Field(None, description="Null clears the model binding")
    temperature: Optional[float] = Field(None, ge=0, le=2)
    max_tokens: Optional[int] = Field(None, gt=0)
    enabled: Optional[bool] = None
    sort_order: Optional[int] = Field(None, ge=0)


class AgentResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    name: str
    system_prompt: str
    description: Optional[str] = None
    model_id: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    enabled: bool
    sort_order: int
    in_use_session_count: int = 0
    created: str
    updated: str


class PolishPromptRequest(BaseModel):
    draft: str = Field(
        ...,
        min_length=1,
        max_length=8000,
        description="Raw system prompt draft, possibly just a one-line idea",
    )
    name: Optional[str] = Field(
        None, max_length=100, description="Optional intended agent name for context"
    )
    description: Optional[str] = Field(
        None,
        max_length=500,
        description="Optional intended agent description for context",
    )


class PolishPromptResponse(BaseModel):
    polished: str = Field(..., description="Polished, ready-to-use system prompt")


# Project environment API models (软考项目环境)
class ProjectEnvCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    background: str = Field("", description="Project background narrative")
    period_start: str = Field(..., description="Project start month, YYYY.MM")
    period_end: str = Field(..., description="Project end month, YYYY.MM")
    source_type: str = Field(..., description="'real' or 'mock'")
    keywords: Optional[List[str]] = Field(None, description="Domain keywords")
    tech_background: str = Field("", description="Technical background narrative")
    tuning_process: Optional[str] = None
    problems_solutions: Optional[str] = None
    my_role: Optional[str] = None
    scale: Optional[str] = None
    generic_paragraph: Optional[str] = Field(None, max_length=5000)
    generic_background: Optional[str] = Field(None, max_length=5000)
    generic_closing: Optional[str] = Field(None, max_length=5000)
    background_ai_polished: bool = Field(
        False, description="Background text came from the polish endpoint"
    )
    prd_imported: bool = Field(
        False, description="Fields came from the PRD-parse preview (real channel)"
    )
    prd_content: Optional[str] = Field(None, description="Original PRD content text")
    prd_filename: Optional[str] = Field(
        None, description="Original PRD filename if uploaded"
    )
    defer_verification: bool = Field(
        False,
        description="Enter the creation flow (生成素材) instead of verifying now",
    )


class ProjectEnvUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    background: Optional[str] = None
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    source_type: Optional[str] = None
    keywords: Optional[List[str]] = None
    tech_background: Optional[str] = None
    tuning_process: Optional[str] = None
    problems_solutions: Optional[str] = None
    my_role: Optional[str] = None
    scale: Optional[str] = None
    generic_paragraph: Optional[str] = Field(None, max_length=5000)
    generic_background: Optional[str] = Field(None, max_length=5000)
    generic_closing: Optional[str] = Field(None, max_length=5000)
    # prd_content/prd_filename 有意不在 PUT 模型：PRD 原稿只读，只能随
    # 创建/PRD 导入通道写入（update 循环从不应用它们）


class ProjectEnvResponse(BaseModel):
    id: str
    name: str
    background: str = ""
    period_start: str = ""
    period_end: str = ""
    source_type: str
    keywords: Optional[List[str]] = None
    industry: Optional[str] = None
    # 仅 creation_pending 的详情响应携带（续作引导数已确认框）；列表恒空
    creation_draft: Optional[Dict[str, Any]] = None
    tech_background: str = ""
    tuning_process: Optional[str] = None
    problems_solutions: Optional[str] = None
    my_role: Optional[str] = None
    scale: Optional[str] = None
    generic_paragraph: Optional[str] = None
    generic_background: Optional[str] = None
    generic_closing: Optional[str] = None
    prd_content: Optional[str] = None
    prd_filename: Optional[str] = None
    # Mock drafts live here until promotion; the detail dialog shows them
    # while the environment is still pending verification.
    draft_content: Optional[Dict[str, Any]] = None
    # 创造模式收口后选中的技术栈卡片（详情页直接渲染）
    tech_cards: Optional[Dict[str, Any]] = None
    status: str
    ai_assisted: Optional[Dict[str, Any]] = None
    time_adjusted: Optional[Dict[str, Any]] = None
    time_warnings: List[Dict[str, Any]] = Field(default_factory=list)
    pending_claims_count: int = 0
    session_ref_count: int = 0
    verification_progress: Optional[Dict[str, Any]] = None
    has_snapshot: bool = False
    active_job_id: Optional[str] = None
    created: str = ""
    updated: str = ""


class MockGenerateRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    keywords: List[str] = Field(..., min_length=2, max_length=8)
    industry: Optional[str] = Field(None, max_length=20)
    period_start: Optional[str] = Field(None, description="YYYY.MM, optional")
    period_end: Optional[str] = Field(None, description="YYYY.MM, optional")
    flow: str = Field("direct", description="direct | materials")
    # PRD 抽取的五叙述字段种子：仅 direct 流程（seed 与 materials 互斥）
    prd_seed: Optional[Dict[str, str]] = Field(None)
    prd_content: Optional[str] = Field(None, description="Original PRD content text")
    prd_filename: Optional[str] = Field(
        None, description="Original PRD filename if uploaded"
    )


class MockGenerateResponse(BaseModel):
    id: str
    # flow=creation（生成素材）不提交任何后台任务
    job_id: Optional[str] = None


# PRD 导入（prd-parse）：解析草稿的 API 镜像（pipeline 侧 PrdParseDraft 是 LLM
# 解析目标，此处是响应形状——无 scale 字段是刻意的）
class PrdParseDraft(BaseModel):
    name: str = ""
    period_start: str = ""
    period_end: str = ""
    industry: str = ""
    keywords: List[str] = []
    background: str = ""
    tech_background: str = ""
    tuning_process: str = ""
    problems_solutions: str = ""
    my_role: str = ""


class PrdParseResponse(BaseModel):
    draft: PrdParseDraft
    # 服务端从空值推导的未提供字段名列表（不由 LLM 自报）
    omitted: List[str] = []
    input_truncated: bool = False
    extracted_chars: int = 0
    prd_content: Optional[str] = None
    prd_filename: Optional[str] = None


class PolishBackgroundRequest(BaseModel):
    background: str = Field(..., min_length=1, max_length=8000)
    name: Optional[str] = Field(None, max_length=100)
    tech_background: Optional[str] = Field(None, max_length=4000)


class PolishBackgroundResponse(BaseModel):
    polished: str


class VerificationStatusResponse(BaseModel):
    status: str
    job: Optional[Dict[str, Any]] = None
    progress: Optional[Dict[str, Any]] = None
    summary: Optional[Dict[str, Any]] = None
    points: List[Dict[str, Any]] = Field(default_factory=list)
    degraded: Optional[Dict[str, Any]] = None


class MaterialsStatusResponse(BaseModel):
    status: str
    job: Optional[Dict[str, Any]] = None
    progress: Optional[Dict[str, Any]] = None
    materials: Optional[Dict[str, Any]] = None
    routes: Optional[Dict[str, Any]] = None
    selection: Optional[Dict[str, Any]] = None


class MaterialsSubmitRequest(BaseModel):
    kind: str = Field(..., description="materials | routes")
    material_ids: Optional[List[str]] = None  # kind=materials 时必填非空
    route_id: Optional[str] = None  # kind=routes 时必填


# --- 创造模式（生成素材流：逐框生成/编辑/保存，收口进验证管线） ---


class CreationStatusResponse(BaseModel):
    status: str
    creation_draft: Optional[Dict[str, Any]] = None
    # 注册表在途的素材框名（后台续跑中的生成任务；前端据此 attach_only 重挂）
    running_stages: List[str] = []


class CreationGenerateResponse(BaseModel):
    stage: str
    text: Optional[str] = None
    # background 框在 keywords/prd 通道附带 AI 生成的本人角色
    my_role: Optional[str] = None
    cards: Optional[List[Dict[str, Any]]] = None
    paragraph: Optional[str] = None
    dropped: Optional[int] = None
    generic_background: Optional[str] = None
    generic_closing: Optional[str] = None


class CreationGenerateRequest(BaseModel):
    # 用户为本次生成补充的提示词（空=不带；方向性参考，从属于模板结构契约）
    prompt: Optional[str] = None
    target: Optional[str] = Field("all", description="all | background | closing")


class CreationCardsRegenerateRequest(BaseModel):
    mode: str = Field(..., description="more | polish")
    prompt: Optional[str] = None


class CreationCardsRegenerateResponse(BaseModel):
    cards: List[Dict[str, Any]] = Field(default_factory=list)
    paragraph: Optional[str] = None
    dropped: int = 0
    rounds_used: int = 0


class CreationParagraphRequest(BaseModel):
    cards: List[Dict[str, Any]] = Field(..., description="选中的技术栈卡片")
    prompt: Optional[str] = None


class CreationParagraphResponse(BaseModel):
    paragraph: str


class CreationBoxSaveRequest(BaseModel):
    # 文本框：text（background 框可带 my_role）；tech_stack 框：cards + paragraph；generic_paragraph 框：可带 generic_background + generic_closing
    text: Optional[str] = None
    my_role: Optional[str] = None
    cards: Optional[List[Dict[str, Any]]] = None
    paragraph: Optional[str] = None
    generic_background: Optional[str] = None
    generic_closing: Optional[str] = None
    prompt: Optional[str] = None


class CreationFinalizeRequest(BaseModel):
    # 收口时覆盖本人角色（不传则沿用 creation_draft.my_role）
    my_role: Optional[str] = Field(None, max_length=4000)


class ReverifyResponse(BaseModel):
    job_id: str


class SkippedEnv(BaseModel):
    env_id: str
    name: str
    reason_code: str  # "running" | "prd_basis_lost" | "creation_pending" | "error"


class ReverifyAllResponse(BaseModel):
    submitted: int
    skipped: List[SkippedEnv]


class RewriteClaimRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


class RewriteClaimResponse(BaseModel):
    passed: bool
    lanes: Dict[str, Any]
    env: ProjectEnvResponse


class SuggestClaimRewriteResponse(BaseModel):
    suggestion: str = Field(..., description="Suggested replacement paragraph")
    explanation: str = Field(
        ..., description="What was fixed and why it should pass verification"
    )


class GenericParagraphResponse(BaseModel):
    paragraph: str


class GenericBackgroundResponse(BaseModel):
    generic_background: str


class GenericClosingResponse(BaseModel):
    generic_closing: str


class GenericDualResponse(BaseModel):
    generic_background: str
    generic_closing: str


class FixedPartsResponse(BaseModel):
    """Stateless fill-in-the-blank drafts of the three exam-essay fixed parts
    (abstract / background / closing), derived only from the caller's own
    ProjectEnv material. The user reviews/edits and saves them into the
    writing-desk draft — this response is never persisted server-side."""

    abstract: str = Field(
        ..., description="Abstract slot (<=300 chars, punctuation included)"
    )
    background: str = Field(..., description="Project background slot (~500 chars)")
    closing: str = Field(..., description="Closing slot (~400 chars)")


# Ruankao essay library mark API models (软考范文库标记)
class EssayMarkToggleRequest(BaseModel):
    target_type: str = Field(..., description="'source' or 'source_group'")
    target_id: str = Field(..., min_length=1)


class EssayMarkToggleResponse(BaseModel):
    marked: bool
    target_type: str
    target_id: str


class EssayMarkStats(BaseModel):
    marked_sources: int
    marked_groups: int
    effective_total: int


class EssayLibraryGroup(BaseModel):
    id: str
    name: str
    parent_id: Optional[str] = None
    depth: int
    marked: bool
    effective_count: int


class EssayLibrarySource(BaseModel):
    id: str
    title: Optional[str] = None
    extension: Optional[str] = None
    updated: str = ""
    marked_direct: bool
    via_group_ids: List[str] = Field(default_factory=list)
    source_group_ids: List[str] = Field(default_factory=list)


class DanglingMark(BaseModel):
    id: str
    target_type: str
    target_id: str


class EssayMarksLibraryResponse(BaseModel):
    stats: EssayMarkStats
    groups: List[EssayLibraryGroup]
    sources: List[EssayLibrarySource]
    dangling_marks: List[DanglingMark]


class EssayMarkRecord(BaseModel):
    id: str
    target_type: str
    target_id: str
    created: str = ""


class EssayMarkSourceStatus(BaseModel):
    id: str
    marked_direct: bool
    via_group_ids: List[str]
    effective: bool


class EssayMarksResponse(BaseModel):
    marks: List[EssayMarkRecord]
    stats: EssayMarkStats
    effective_source_ids: List[str]
    source: Optional[EssayMarkSourceStatus] = None


class DanglingCleanupResponse(BaseModel):
    removed: int


# Ruankao essay structure API models (软考论文分段识别, ADR-021).
RuankaoEssaySectionType = Literal[
    "abstract", "background", "q2", "arg1", "arg2", "arg3", "arg4", "closing"
]


class RuankaoEssaySection(BaseModel):
    type: RuankaoEssaySectionType
    start_offset: int = Field(
        ...,
        ge=0,
        description="Unicode code point index of the section start in source full_text",
    )
    end_offset: int = Field(
        ...,
        ge=0,
        description=(
            "Unicode code point index of the section end (exclusive); "
            "full_text[start_offset:end_offset] is always the section text"
        ),
    )
    char_count: int = Field(..., ge=0, description="end_offset - start_offset")
    confidence: float = Field(..., ge=0.0, le=1.0)


class RuankaoEssayStructureResponse(BaseModel):
    source_id: str
    analyzed: bool = Field(..., description="False when no result is stored")
    is_essay: bool
    overall_confidence: Optional[float] = None
    sections: List[RuankaoEssaySection] = Field(default_factory=list)
    created: Optional[str] = None
    updated: Optional[str] = None


class RuankaoEssayStructureAnalyzeRequest(BaseModel):
    source_id: str = Field(..., min_length=1)


# Ruankao question workbench generation API models (软考题目工作台生成).
# Red line (ADR-017): the request carries ONLY exam metadata (title / year /
# domain / the three question prompts) plus the candidate's own note — there
# is no source_id, so marked model essays are unreachable by construction.
class QuestionGeneratePrompts(BaseModel):
    """Verbatim question texts; empty string = omitted (not asked)."""

    q1: str = ""
    q2: str = ""
    q3: str = ""


class QuestionGenerateRequest(BaseModel):
    kind: Literal["breakdown", "q2_points", "outline"]
    # 「必填」在 handler 里按 trim 后非空裁决（缺字段/空白统一 422 no_title，
    # 不让 pydantic 的 min_length 抢先返回无 reason 的校验错误）
    title: str = ""
    year: str = ""
    domain: str = ""
    prompts: QuestionGeneratePrompts = Field(default_factory=QuestionGeneratePrompts)
    note: str = ""


# 整篇生成（essay draft）请求体：题目元数据与 QuestionGenerateRequest 同构
# （无 kind），外加 env_id —— 项目环境由服务端按 id 取并经
# render_project_env_context 的验证门渲染成上下文；取不到/门未开在流前 422
# no_env。红线（ADR-017 扩展）：语境 = 考试元数据 + 备注 + 考生本人的项目
# 环境数据，仍无任何范文/检索通道。model_id/agent_id（UI 名「提示词模板」）
# 走 quick_chat 同款解析：智能体悬空/禁用降级为默认，显式模型优先于智能体
# 绑定模型；智能体 system_prompt 仅作附加写作要求注入，压不过红线。
class QuestionEssayGenerateRequest(BaseModel):
    env_id: str = ""
    title: str = ""
    year: str = ""
    domain: str = ""
    prompts: QuestionGeneratePrompts = Field(default_factory=QuestionGeneratePrompts)
    note: str = ""
    model_id: str = ""
    agent_id: str = ""


class QuestionBreakdownAngle(BaseModel):
    name: str
    thesis_hint: str
    material_match: str
    difficulty: Literal["easy", "medium", "hard"]
    similarity_risk: Literal["low", "medium", "high"]


class BreakdownResult(BaseModel):
    kind: Literal["breakdown"] = "breakdown"
    angles: List[QuestionBreakdownAngle]
    combo_advice: str


class QuestionQ2Point(BaseModel):
    heading: str
    detail: str


class Q2PointsResult(BaseModel):
    kind: Literal["q2_points"] = "q2_points"
    framework: str
    points: List[QuestionQ2Point]
    outline_hint: str
    # 本次概念核验通道：cache=本地知识库 / web=真联网核验 / unavailable=不可用
    concept_verification: Optional[Literal["cache", "web", "unavailable"]] = None


class QuestionOutlineParagraph(BaseModel):
    role: Literal["q2", "q3"]
    outline: str
    data_anchors: List[str]


class OutlineResult(BaseModel):
    kind: Literal["outline"] = "outline"
    paragraphs: List[QuestionOutlineParagraph]


QuestionGenerateResponse = Union[BreakdownResult, Q2PointsResult, OutlineResult]


# Desktop update API models
UpdateErrorReason = Literal[
    "network",
    "rateLimited",
    "noRelease",
    "noAsset",
    "unexpectedDownload",
    "checksumMismatch",
    "diskSpace",
    "writeFailed",
    "fileMissing",
]
UpdateDownloadState = Literal[
    "idle", "downloading", "verifying", "ready", "failed", "cancelled"
]


class UpdateAssetInfo(BaseModel):
    name: str
    size: int


class UpdateCheckResponse(BaseModel):
    supported: bool
    current_version: Optional[str] = None
    latest_version: Optional[str] = None
    has_update: bool = False
    release_url: Optional[str] = None
    asset: Optional[UpdateAssetInfo] = None
    error: Optional[UpdateErrorReason] = None
    checked_at: Optional[str] = None  # ISO 8601, UTC


class UpdateDownloadStatus(BaseModel):
    supported: bool
    state: UpdateDownloadState = "idle"
    version: Optional[str] = None
    loaded: int = 0
    total: int = 0
    error: Optional[UpdateErrorReason] = None


class UpdateOpenResponse(BaseModel):
    opened: bool = True
