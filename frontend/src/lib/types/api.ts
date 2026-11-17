export interface NotebookResponse {
  id: string
  name: string
  description: string
  archived: boolean
  created: string
  updated: string
  source_count: number
  note_count: number
}

export interface NoteResponse {
  id: string
  title: string | null
  content: string | null
  note_type: string | null
  created: string
  updated: string
}

export interface SourceEmbeddingStatus {
  status: 'not_embedded' | 'queued' | 'running' | 'completed' | 'partial' | 'failed'
  embedded_chunks: number
  total_chunks?: number | null
  error?: string | null
  command_id?: string | null
}

export type SourceProcessingStepKey = 'extraction' | 'embedding' | 'transformation' | 'completion'

export type SourceProcessingStepStatus =
  | 'pending'
  | 'in_progress'
  | 'done'
  | 'failed'
  | 'skipped'
  | 'unknown'

export interface SourceProcessingStep {
  key: SourceProcessingStepKey
  status: SourceProcessingStepStatus
  current?: number | null
  total?: number | null
  error?: string | null
}

export interface SourceListResponse {
  id: string
  title: string | null
  topics?: string[]                  // Make optional to match Python API
  asset: {
    file_path?: string
    url?: string
  } | null
  embedded: boolean
  embedded_chunks: number            // ADD: From Python API
  insights_count: number
  created: string
  updated: string
  file_available?: boolean
  // ADD: Async processing fields from Python API
  command_id?: string
  status?: string
  processing_info?: Record<string, unknown>
  embedding_status?: string | null
  // True when the 软考 essay rule engine recognizes the full text
  is_essay?: boolean
}

export interface SourceDetailResponse extends SourceListResponse {
  full_text: string
  notebooks?: string[]  // List of notebook IDs this source is linked to
  embedding?: SourceEmbeddingStatus | null
}

export type SourceResponse = SourceDetailResponse

export interface SourceTitleResponse {
  id: string
  title: string | null
}

export interface SourceTypeGroupResponse {
  key: string
  count: number
}


export interface SourceInsightJob {
  command_id: string
  transformation_id?: string | null
  transformation_title?: string | null
  status: string
  error_message?: string | null
}

export interface SourceStatusResponse {
  status?: string
  message: string
  processing_info?: Record<string, unknown>
  command_id?: string
  embedding?: SourceEmbeddingStatus | null
  steps?: SourceProcessingStep[] | null
  insight_jobs?: SourceInsightJob[] | null
}

export type SourceViewType = 'ai_content' | 'ai_title' | 'custom'

export interface SourceViewResponse {
  id: string
  name: string
  view_type: SourceViewType
  is_default: boolean
  last_classified_at: string | null
  classify_progress: ClassifyProgress | null
  created: string | null
  updated: string | null
}

export interface ClassifyProgress {
  stage: 'clustering' | 'llm' | 'assigning' | 'done' | 'failed'
  percent: number
  message: string
  error: string | null
  groups_created?: number
  sources_classified?: number
  unclassified?: number
}

export interface ClassifyViewResponse {
  command_id: string
}

export interface SourceGroupResponse {
  id: string
  view_id: string
  name: string
  parent_id: string | null
  source_count: number
  created: string | null
  updated: string | null
}

export interface GroupMembersRequest {
  source_ids: string[]
}

export interface GroupMembersResponse {
  moved: number
}

export interface ViewUngroupResponse {
  removed: number
}

export interface CopyFailure {
  source_id: string
  reason: string
}

export interface CopyToGroupResponse {
  created: string[]
  failed: CopyFailure[]
}

export interface ViewDeleteResponse {
  deleted_groups: number
}

export interface GroupDeleteResponse {
  deleted_groups: number
  deleted_sources: number
}

export interface SettingsResponse {
  default_content_processing_engine_doc?: string
  default_content_processing_engine_url?: string
  default_embedding_option?: string
  auto_delete_files?: string
  docling_ocr?: boolean
  docling_formulas?: boolean
  docling_vision?: boolean
  youtube_preferred_languages?: string[]
  // Raw DB values: undefined means "not set, follow env var / default".
  chunk_size?: number
  chunk_overlap?: number
  min_chunk_size?: number
  embedding_batch_size?: number
  usage_tracking_enabled?: boolean
  // Read-only resolved values (DB > env > default) for display.
  effective_chunk_size: number
  effective_chunk_overlap: number
  effective_min_chunk_size: number
  effective_embedding_batch_size: number
}

export interface Capabilities {
  docling_available: boolean
  crawl4ai_available: boolean
  crawl4ai_remote_configured: boolean
}

export interface CreateNotebookRequest {
  name: string
  description?: string
}

export interface UpdateNotebookRequest {
  name?: string
  description?: string
  archived?: boolean
}

export interface NotebookDeletePreview {
  notebook_id: string
  notebook_name: string
  note_count: number
  exclusive_source_count: number
  shared_source_count: number
}

export interface NotebookDeleteResponse {
  message: string
  deleted_notes: number
  deleted_sources: number
  unlinked_sources: number
}

export interface CreateNoteRequest {
  title?: string
  content: string
  note_type?: string
  notebook_id?: string
}

export interface CreateSourceRequest {
  // Backward compatibility: support old single notebook_id
  notebook_id?: string
  // New multi-notebook support
  notebooks?: string[]
  // Required fields
  type: 'link' | 'upload' | 'text'
  url?: string
  file_path?: string
  content?: string
  text_format?: 'txt' | 'md'
  title?: string
  transformations?: string[]
  embed?: boolean
  delete_source?: boolean
  // New async processing support
  async_processing?: boolean
}

export interface UpdateNoteRequest {
  title?: string
  content?: string
  note_type?: string
}

export interface UpdateSourceRequest {
  title?: string
  type?: 'link' | 'upload' | 'text'
  url?: string
  content?: string
}

export interface APIError {
  detail: string
}

// Project environment types (软考项目环境) — mirror of the backend
// ProjectEnvResponse family in api/models.py.
export type ProjectEnvSourceType = 'real' | 'mock'
export type ProjectEnvStatus =
  | 'creation_pending'
  | 'pending'
  | 'material_pending'
  | 'material_ready'
  | 'verified'
  | 'needs_review'
  | 'failed'

export interface ProjectEnvAiAssisted {
  polish_count?: number
  last_polished_at?: string
  // PRD 导入双通道标记（mock: prd_seed 任务 / real: prd_imported 创建）
  prd_import?: boolean
  prd_imported_at?: string
}

export interface ProjectEnvTimeAdjusted {
  from: { period_start: string; period_end: string }
  to: { period_start: string; period_end: string }
  reason?: string
}

export interface ProjectEnvTimeWarning {
  rule: string
  severity: string
  message: string
  params?: Record<string, unknown>
}

export interface ProjectEnvVerificationProgress {
  stage?: string
  percent?: number
  message?: string
  error?: string | null
  updated?: string
}

export interface ProjectEnv {
  id: string
  name: string
  background: string
  period_start: string
  period_end: string
  source_type: ProjectEnvSourceType
  keywords: string[] | null
  tech_background: string
  tuning_process: string | null
  problems_solutions: string | null
  my_role: string | null
  scale: string | null
  generic_paragraph?: string | null
  generic_background?: string | null
  generic_closing?: string | null
  prd_content?: string | null
  prd_filename?: string | null
  // Absent until the mock drafting phase writes it (the serializer omits
  // unset fields), hence optional in addition to nullable.
  draft_content?: Record<string, unknown> | null
  // 创造模式收口后选中的技术栈卡片（详情页直接渲染，不走 extractTechs）
  tech_cards?: ProjectEnvTechCards | null
  // 仅创造模式待收口（creation_pending）的环境响应携带；其他状态恒空
  creation_draft?: ProjectEnvCreationDraft | null
  status: ProjectEnvStatus | string
  ai_assisted: ProjectEnvAiAssisted | null
  time_adjusted: ProjectEnvTimeAdjusted | null
  time_warnings: ProjectEnvTimeWarning[]
  pending_claims_count: number
  session_ref_count: number
  verification_progress: ProjectEnvVerificationProgress | null
  has_snapshot: boolean
  active_job_id: string | null
  created: string
  updated: string
}

export interface CreateProjectEnvRequest {
  name: string
  background: string
  period_start: string
  period_end: string
  source_type: ProjectEnvSourceType
  keywords?: string[]
  tech_background: string
  tuning_process?: string | null
  problems_solutions?: string | null
  my_role?: string | null
  scale?: string | null
  generic_paragraph?: string | null
  generic_background?: string | null
  generic_closing?: string | null
  background_ai_polished?: boolean
  // PRD 导入（real 通道）：解析结果经预览确认后创建
  prd_imported?: boolean
  prd_content?: string | null
  prd_filename?: string | null
  // 生成素材（创造模式）：建行不验证，进 creation_pending
  defer_verification?: boolean
}

export interface UpdateProjectEnvRequest {
  name?: string
  background?: string
  period_start?: string
  period_end?: string
  source_type?: ProjectEnvSourceType
  keywords?: string[]
  tech_background?: string
  tuning_process?: string | null
  problems_solutions?: string | null
  my_role?: string | null
  scale?: string | null
  generic_paragraph?: string | null
  generic_background?: string | null
  generic_closing?: string | null
  // prd_content/prd_filename 已删：PRD 原稿只读，不可经 PUT 修改
}

export interface MockGenerateRequest {
  name?: string
  keywords: string[]
  industry?: string
  period_start?: string
  period_end?: string
  // 'direct' (default) drafts+verifies from keywords right away;
  // 'materials' stops at the candidate step for user selection;
  // 'creation' (生成素材) submits no job — the env sits in creation_pending
  // until the box-by-box creation flow finalizes.
  flow?: 'direct' | 'materials' | 'creation'
  // PRD 导入（mock 通道）：PRD 抽取的五叙述字段种子，仅 direct 流程
  prd_seed?: Record<string, string>
  prd_content?: string | null
  prd_filename?: string | null
}

export interface MockGenerateResponse {
  id: string
  // flow=creation（生成素材）不提交任何后台任务
  job_id: string | null
}

// PRD 导入解析（prd-parse）：镜像后端 PrdParseDraft / PrdParseResponse。
// 无 scale 字段是刻意的（解析层就不抽规模类内容）。
export interface PrdParseDraft {
  name: string
  period_start: string
  period_end: string
  industry: string
  keywords: string[]
  background: string
  tech_background: string
  tuning_process: string
  problems_solutions: string
  my_role: string
}

export interface PrdParseResponse {
  draft: PrdParseDraft
  // 服务端从空值推导的未提供字段名列表
  omitted: string[]
  input_truncated: boolean
  extracted_chars: number
  prd_content?: string | null
  prd_filename?: string | null
}

// Materials / routes candidates (mock env 素材生成步骤) — mirror of the
// backend MaterialsStatusResponse family. category is a TEXT_FIELDS id.
export interface ProjectEnvMaterialItem {
  id: string
  category: string
  title: string
  text: string
  tags?: string[]
}

export interface ProjectEnvRouteProposal {
  id: string
  title: string
  summary: string
  tech_stack: string[]
  scale: string
  role: string
  highlights: string[]
  period?: { start: string; end: string }
}

export interface ProjectEnvCandidateList<T> {
  items: T[]
  generated_at?: string
}

export interface ProjectEnvMaterialsSelection {
  kind: 'materials' | 'routes' | string
  material_ids?: string[] | null
  route_id?: string | null
  submitted_at?: string
}

export interface ProjectEnvMaterialsStatus {
  status: ProjectEnvStatus | string
  job?: { id: string; status?: string; error_message?: string | null } | null
  progress?: ProjectEnvVerificationProgress | null
  materials?: ProjectEnvCandidateList<ProjectEnvMaterialItem> | null
  routes?: ProjectEnvCandidateList<ProjectEnvRouteProposal> | null
  selection?: ProjectEnvMaterialsSelection | null
}

export interface MaterialsSubmitRequest {
  kind: 'materials' | 'routes'
  material_ids?: string[]
  route_id?: string
}

// --- 创造模式（生成素材流）类型 — mirror of the backend Creation* models ---

// 顺序权威：background → tech_stack → tuning_process → problems_solutions → generic_paragraph
export type ProjectEnvCreationStage =
  | 'background'
  | 'tech_stack'
  | 'tuning_process'
  | 'problems_solutions'
  | 'generic_paragraph'

export const CREATION_STAGES: readonly ProjectEnvCreationStage[] = [
  'background',
  'tech_stack',
  'tuning_process',
  'problems_solutions',
  'generic_paragraph',
]

// kind 与 TechKind 同集（backend CREATION_CARD_KINDS）
export interface ProjectEnvTechCard {
  name: string
  version?: string | null
  kind: string
  description?: string
  selected?: boolean
  round?: number
}

export interface ProjectEnvTechCards {
  items: ProjectEnvTechCard[]
  generated_at?: string
}

// creation_draft.boxes[stage]：文本框 {text}，tech_stack 框 {cards, paragraph}
export interface ProjectEnvCreationBox {
  text?: string
  cards?: ProjectEnvTechCard[]
  paragraph?: string
  generic_background?: string | null
  generic_closing?: string | null
  confirmed_at?: string
  // 随框 save 持久化的用户提示词（revisit/续作回填；不传/空白=清除）
  prompt?: string
}

export interface ProjectEnvCreationDraft {
  boxes: Partial<Record<ProjectEnvCreationStage, ProjectEnvCreationBox>>
  my_role: string
  input_source?: Record<string, unknown> | null
  regen_rounds: number
  finalized_at?: string
}

export interface CreationStatusResponse {
  status: ProjectEnvStatus | string
  creation_draft: ProjectEnvCreationDraft | null
  // 注册表在途的素材框名（后台续跑中的生成任务；前端据此 attach_only 重挂）
  running_stages: string[]
}

export interface CreationGenerateResponse {
  stage: ProjectEnvCreationStage | string
  text?: string | null
  // background 框在 keywords/prd 通道附带 AI 生成的本人角色
  my_role?: string | null
  cards?: ProjectEnvTechCard[] | null
  paragraph?: string | null
  dropped?: number | null
  generic_background?: string | null
  generic_closing?: string | null
}

export interface CreationGenerateRequest {
  prompt?: string
  target?: 'all' | 'background' | 'closing'
}

export interface CreationCardsRegenerateRequest {
  mode: 'more' | 'polish'
  prompt?: string
}

export interface CreationCardsRegenerateResponse {
  cards: ProjectEnvTechCard[]
  paragraph?: string | null
  dropped: number
  rounds_used: number
}

export interface CreationParagraphRequest {
  cards: ProjectEnvTechCard[]
  prompt?: string
}

export interface CreationParagraphResponse {
  paragraph: string
}

export interface CreationBoxSaveRequest {
  // 文本框：text（background 框可带 my_role）；tech_stack 框：cards + paragraph；generic_paragraph 框可带双段
  text?: string
  my_role?: string
  cards?: ProjectEnvTechCard[]
  paragraph?: string
  generic_background?: string | null
  generic_closing?: string | null
  prompt?: string
}

export interface CreationFinalizeRequest {
  // 收口时覆盖本人角色（不传则沿用 creation_draft.my_role）
  my_role?: string
}

export interface PolishBackgroundRequest {
  background: string
  name?: string
  tech_background?: string
}

export interface PolishBackgroundResponse {
  polished: string
}

export interface ProjectEnvLaneResult {
  verdict: string
  issues?: string[]
}

export type ProjectEnvLane = 'A' | 'B' | 'C'
export type ProjectEnvLanes = Partial<Record<ProjectEnvLane, ProjectEnvLaneResult>>

export interface ProjectEnvClaimRound {
  round: number
  action: string
  lane_results?: ProjectEnvLanes
  corrected_text?: string
  verdict: string
}

export type ProjectEnvPointState =
  | 'pending'
  | 'passed'
  | 'manual_review'
  | 'dismissed'
  | 'rewritten'
  | 'exempt'
  | 'error'

export interface ProjectEnvClaimPoint {
  point_id: string
  quote: string
  field: string
  type?: string
  state: ProjectEnvPointState | string
  manual_reason?: string
  lanes?: ProjectEnvLanes
  rounds?: ProjectEnvClaimRound[]
}

export interface ProjectEnvVerificationSummary {
  total?: number
  passed?: number
  failed?: number
  manual?: number
  uncovered?: number
}

export interface ProjectEnvVerificationStatus {
  status: ProjectEnvStatus | string
  job?: { id: string; status?: string; error_message?: string | null } | null
  progress?: ProjectEnvVerificationProgress | null
  summary?: ProjectEnvVerificationSummary | null
  points: ProjectEnvClaimPoint[]
  degraded?: Record<string, unknown> | null
}

export interface RewriteClaimRequest {
  text: string
}

export interface RewriteClaimResponse {
  passed: boolean
  lanes: ProjectEnvLanes
  env: ProjectEnv
}

export interface ReverifyResponse {
  job_id: string
}

// reason_code: 'running' (concurrent-run guard) | 'prd_basis_lost' | 'error'
export interface SkippedEnv {
  env_id: string
  name: string
  reason_code: string
}

export interface ReverifyAllResponse {
  submitted: number
  skipped: SkippedEnv[]
}

export interface SuggestClaimRewriteResponse {
  suggestion: string
  explanation: string
}

export interface GenericParagraphResponse {
  paragraph: string
}

export interface GenericBackgroundResponse {
  generic_background: string
}

export interface GenericClosingResponse {
  generic_closing: string
}

export interface GenericDualResponse {
  generic_background: string
  generic_closing: string
}

// Fill-in-the-blank fixed-parts draft (abstract/background/closing), derived
// only from the caller's ProjectEnv material; saved by the user into the
// writing-desk draft, never persisted server-side.
export interface FixedPartsResponse {
  abstract: string
  background: string
  closing: string
}

export interface ProjectEnvDeleteResponse {
  success: boolean
  affected_sessions: number
}

// Source Chat Types
// Base session interface with common fields
export interface BaseChatSession {
  id: string
  title: string
  created: string
  updated: string
  message_count?: number
  model_override?: string | null
  agent?: string | null
  project_env?: string | null
}

export interface SourceChatSession extends BaseChatSession {
  source_id: string
  model_override?: string
}

export interface SourceChatMessage {
  id: string
  type: 'human' | 'ai'
  content: string
  timestamp?: string
  // Run metadata (PDR-004): only notebook chat messages carry these; the
  // parallel group renderer reads them off the shared message shape.
  model_name?: string | null
  agent_name?: string | null
  run_role?: string | null
  group_id?: string | null
}

export interface SourceChatContextIndicator {
  sources: string[]
  insights: string[]
  notes: string[]
}

export interface SourceChatSessionWithMessages extends SourceChatSession {
  messages: SourceChatMessage[]
  context_indicators?: SourceChatContextIndicator
}

export interface CreateSourceChatSessionRequest {
  source_id: string
  title?: string
  model_override?: string
}

export interface UpdateSourceChatSessionRequest {
  title?: string
  model_override?: string
}

export interface SendMessageRequest {
  message: string
  model_override?: string
}

export interface SourceChatStreamEvent {
  type: 'user_message' | 'ai_message' | 'context_indicators' | 'complete' | 'error'
  content?: string
  data?: unknown
  message?: string
  timestamp?: string
}

// Notebook Chat Types
export interface NotebookChatSession extends BaseChatSession {
  notebook_id: string
}

export interface NotebookChatMessage {
  id: string
  type: 'human' | 'ai'
  content: string
  timestamp?: string
  model_name?: string | null
  agent_name?: string | null
  run_role?: string | null
  group_id?: string | null
  // 'summary' on the message a compression job produced; null/absent otherwise.
  message_kind?: string | null
}

export interface NotebookChatSessionWithMessages extends NotebookChatSession {
  messages: NotebookChatMessage[]
}

export interface CreateNotebookChatSessionRequest {
  notebook_id: string
  title?: string
  model_override?: string
  agent?: string
  project_env?: string
}

export interface UpdateNotebookChatSessionRequest {
  title?: string
  model_override?: string | null
  agent?: string | null
  project_env?: string | null
}

export interface SendNotebookChatMessageRequest {
  session_id: string
  message: string
  context: {
    sources: Array<Record<string, unknown>>
    notes: Array<Record<string, unknown>>
  }
  model_override?: string
  agent_override?: string
}

export interface BuildContextRequest {
  notebook_id: string
  context_config: {
    sources: Record<string, string>
    notes: Record<string, string>
  }
  /**
   * Optional chat session id: the backend includes the session's checkpoint
   * history in the returned breakdown. Servers predating the breakdown
   * endpoint ignore the extra field.
   */
  session_id?: string
}

/** One segment of the context breakdown, keyed by prompt part. */
export type ContextSegmentKey = 'system_prompt' | 'history' | 'sources' | 'notes'

/** A per-message entry of the history segment (message_id doubles as the delete key). */
export interface ContextBreakdownHistoryItem {
  message_id: string
  role: 'human' | 'ai'
  chars: number
  percent: number
}

/** A per-source entry of the sources segment (mode mirrors the request status). */
export interface ContextBreakdownSourceItem {
  id: string
  title: string
  /** Request status string ("full content" | "insights"); null on the default path. */
  mode?: string | null
  chars: number
  percent: number
}

/** A per-note entry of the notes segment. */
export interface ContextBreakdownNoteItem {
  id: string
  title: string
  chars: number
  percent: number
}

/** One stacked-bar segment of the context composition breakdown. */
export interface ContextBreakdownSegment {
  key: ContextSegmentKey
  chars: number
  percent: number
  message_count?: number | null
  items?: Array<
    ContextBreakdownHistoryItem | ContextBreakdownSourceItem | ContextBreakdownNoteItem
  > | null
}

/** Char-based composition breakdown of the assembled chat context. */
export interface ContextBreakdown {
  total_chars: number
  estimated_tokens: number
  segments: ContextBreakdownSegment[]
}

export interface BuildContextResponse {
  context: {
    sources: Array<Record<string, unknown>>
    notes: Array<Record<string, unknown>>
  }
  token_count: number
  char_count: number
  /** Present only when the backend assembles breakdowns (session-aware call). */
  breakdown?: ContextBreakdown
}

/** Request body for the bulk history-message delete endpoint. */
export interface DeleteChatMessagesRequest {
  message_ids: string[]
}

/** Authoritative response after a history delete/clear: what remains. */
export interface DeleteChatMessagesResponse {
  session_id: string
  deleted_count: number
  messages: NotebookChatMessage[]
}

/** Body for the async history-compression submit endpoint (2..500 ids). */
export interface CompressChatMessagesRequest {
  message_ids: string[]
}

/** 200 body of the compression submit endpoint — a command job id to poll. */
export interface CompressChatJobResponse {
  job_id: string
  session_id: string
  status: string
}

/**
 * Result payload a completed compress_chat_history job leaves on
 * GET /commands/jobs/{job_id} → result. Only the status and counters are
 * consumed client-side; the summary text arrives via the session refetch.
 */
export interface CompressChatHistoryResult {
  success?: boolean
  session_id?: string
  summary_message_id?: string | null
  compressed_count?: number
  remaining_count?: number
  chars_before?: number
  chars_after?: number
  processing_time?: number
  error_message?: string | null
}

/** One AI-assigned topic group of the history classification. */
export interface ChatTopicGroup {
  name: string
  message_ids: string[]
}

/** Response of the synchronous topic-classification endpoint. */
export interface ChatTopicClassification {
  session_id: string
  groups: ChatTopicGroup[]
  truncated: boolean
  total_messages: number
  classified_messages: number
}

export interface RecentlyViewedResponse {
  type: 'notebook' | 'source'
  id: string
  title: string
  last_viewed_at: string
}

// Usage tracking types. estimated_tokens / previous_totals are optional so
// the UI keeps working against an API that predates them.
export interface UsageTotals {
  calls: number
  input_tokens: number
  output_tokens: number
  total_tokens: number
  estimated_tokens?: number
  estimated_cost_cny?: number | null
}

export interface UsageByModel extends UsageTotals {
  model_name?: string | null
  provider?: string | null
}

export interface UsageByDay extends UsageTotals {
  day: string
}

export interface UsageDayModel {
  day: string
  model_name: string | null
  total_tokens: number
}

export interface UsageSummaryResponse {
  totals: UsageTotals
  previous_totals?: UsageTotals
  by_model: UsageByModel[]
  by_day: UsageByDay[]
  daily_by_model: UsageDayModel[]
  // Model names excluded from totals.estimated_cost_cny because no price is
  // stored for them; the usage page points the user at the model settings.
  unpriced_models?: string[]
}

export interface UsageRecord {
  id?: string | null
  created?: string | null
  day?: string | null
  model_name?: string | null
  provider?: string | null
  model_id?: string | null
  call_type?: string | null
  correlation_id?: string | null
  input_tokens?: number | null
  output_tokens?: number | null
  total_tokens?: number | null
  is_estimated: boolean
  success: boolean
  error?: string | null
}

export interface UsageRecordsResponse {
  records: UsageRecord[]
  total: number
}

export interface UsageClearResponse {
  deleted: number
}

// Ruankao essay library marks (软考范文库标记, /api/ruankao/essay-marks)
export type EssayMarkTargetType = 'source' | 'source_group'

export interface EssayMarkStats {
  marked_sources: number
  marked_groups: number
  effective_total: number
}

export interface EssayLibraryGroup {
  id: string
  name: string
  parent_id: string | null
  depth: number
  marked: boolean
  effective_count: number
}

export interface EssayLibrarySource {
  id: string
  title: string | null
  extension: string | null
  updated: string
  marked_direct: boolean
  via_group_ids: string[]
  source_group_ids: string[]
}

export interface DanglingMark {
  id: string
  target_type: string
  target_id: string
}

export interface EssayMarksLibraryResponse {
  stats: EssayMarkStats
  groups: EssayLibraryGroup[]
  sources: EssayLibrarySource[]
  dangling_marks: DanglingMark[]
}

export interface EssayMarkToggleRequest {
  target_type: EssayMarkTargetType
  target_id: string
}

export interface EssayMarkToggleResponse {
  marked: boolean
  target_type: EssayMarkTargetType
  target_id: string
}

export interface EssayMarkRecord {
  id: string
  target_type: string
  target_id: string
  created: string
}

export interface EssayMarkSourceStatus {
  id: string
  marked_direct: boolean
  via_group_ids: string[]
  effective: boolean
}

export interface EssayMarksResponse {
  marks: EssayMarkRecord[]
  stats: EssayMarkStats
  effective_source_ids: string[]
  source: EssayMarkSourceStatus | null
}

export interface DanglingCleanupResponse {
  removed: number
}

// Ruankao question workbench generation (软考题目工作台, POST /api/ruankao/questions/generate)
// Red line (ADR-017): the request carries ONLY exam metadata + the user's
// note — no source id, no retrieval, model essays unreachable by construction.
export type QuestionGenerationKind = 'breakdown' | 'q2_points' | 'outline'

export interface QuestionGeneratePrompts {
  q1?: string
  q2?: string
  q3?: string
}

export interface QuestionGenerateRequest {
  kind: QuestionGenerationKind
  title: string
  year?: string
  domain?: string
  prompts?: QuestionGeneratePrompts
  note?: string
}

// Full-essay generation (整篇生成, POST /api/ruankao/questions/essay/generate/stream).
// The one sanctioned red-line extension (ADR-017): beyond exam metadata + note it
// also carries env_id, resolved server-side through the same verified-snapshot
// channel chat uses — the only added context is the candidate's own project env.
// model_id (explicit model) and agent_id (提示词模板 — the agent's system prompt
// becomes style-only extra instructions) follow the quick-chat resolution chain.
export interface QuestionEssayGenerateRequest {
  env_id: string
  title: string
  year?: string
  domain?: string
  prompts?: QuestionGeneratePrompts
  note?: string
  model_id?: string
  agent_id?: string
}

export interface BreakdownAngle {
  name: string
  thesis_hint: string
  material_match: string
  difficulty: 'easy' | 'medium' | 'hard'
  similarity_risk: 'low' | 'medium' | 'high'
}

export interface BreakdownResult {
  kind: 'breakdown'
  angles: BreakdownAngle[]
  combo_advice: string
}

export interface Q2Point {
  heading: string
  detail: string
}

export interface Q2PointsResult {
  kind: 'q2_points'
  framework: string
  points: Q2Point[]
  outline_hint: string
  // 本次概念核验通道：cache=本地知识库 / web=真联网核验 / unavailable=不可用
  concept_verification?: 'cache' | 'web' | 'unavailable' | null
}

export interface OutlineParagraph {
  role: 'q2' | 'q3'
  outline: string
  data_anchors: string[]
}

export interface OutlineResult {
  kind: 'outline'
  paragraphs: OutlineParagraph[]
}

export type QuestionGenerateResult =
  | BreakdownResult
  | Q2PointsResult
  | OutlineResult
