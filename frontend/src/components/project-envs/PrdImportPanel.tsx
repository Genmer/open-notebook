'use client'

import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { IndustryCombobox } from '@/components/ruankao/IndustryCombobox'
import { LlmProgressPanel } from '@/components/common/LlmProgressPanel'
import {
  Building2,
  Bot,
  Check,
  FileText,
  Info,
  Loader2,
  Sparkles,
  UploadCloud,
  X,
} from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { useModels } from '@/lib/hooks/use-models'
import { useProjectEnvs } from '@/lib/hooks/use-project-envs'
import { useLlmProgressStream } from '@/lib/hooks/use-llm-progress-stream'
import { projectEnvsApi } from '@/lib/api/project-envs'
import type { PrdParseDraft } from '@/lib/types/api'
import {
  inferDefaultPeriod,
  isPeriodValid,
  validatePeriod,
  type ProjectEnvMode,
} from '@/lib/utils/project-env-time'
import { cn } from '@/lib/utils'
import { KEYWORD_MAX, KEYWORD_MIN, KeywordInput } from './KeywordInput'
import { TimeRangeField } from './TimeRangeField'
import { DEFAULT_INDUSTRY, INDUSTRY_STORAGE_KEY } from '@/lib/ruankao/industry-pool'

// prd_seed 只由五个叙述字段组成（period/keywords/industry 走各自通道）
const NARRATIVE_FIELDS = [
  'background',
  'tech_background',
  'tuning_process',
  'problems_solutions',
  'my_role',
] as const

// 真实通道 my_role 缺省：软考论文作者默认身份，预览可改，不填即用它
export const DEFAULT_MY_ROLE = '系统架构师'

// 识别模型下拉哨兵：default=系统默认链路（先例 QuestionBankPanel ESSAY_MODEL_DEFAULT）
const PRD_MODEL_DEFAULT = '__default__'

export interface PrdImportRealPayload {
  name: string
  background: string
  period_start: string
  period_end: string
  keywords: string[]
  tech_background: string
  tuning_process: string | null
  problems_solutions: string | null
  my_role: string | null
  prd_content?: string
  prd_filename?: string
}

export interface PrdImportMockPayload {
  name: string
  keywords: string[]
  industry: string
  period_start: string
  period_end: string
  prd_seed: Record<string, string>
  prd_content?: string
  prd_filename?: string
}

interface PrdImportPanelProps {
  createPending: boolean
  mockPending: boolean
  onConfirmReal: (payload: PrdImportRealPayload) => void
  onConfirmMock: (payload: PrdImportMockPayload) => void
  // 生成素材（创造模式）双入口：建行不验证 / flow=creation
  onGenerateReal?: (payload: PrdImportRealPayload) => void
  onGenerateMock?: (payload: PrdImportMockPayload) => void
  onBack: () => void
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function PrdImportPanel({
  createPending,
  mockPending,
  onConfirmReal,
  onConfirmMock,
  onGenerateReal,
  onGenerateMock,
  onBack,
}: PrdImportPanelProps) {
  const { t } = useTranslation()
  const [phase, setPhase] = useState<'input' | 'parsing' | 'preview'>('input')
  const [importMode, setImportMode] = useState<ProjectEnvMode>('real')
  const [inputTab, setInputTab] = useState<'file' | 'text'>('file')
  const [text, setText] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [dragging, setDragging] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  // 流式解析（断连即取消）+ 本地秒表/速度/tokens/阶段面板
  const progress = useLlmProgressStream()
  const [parseError, setParseError] = useState<{ reason: string; message: string | null } | null>(null)
  // Token fence: a canceled parse may still resolve later; the stale
  // response must not flip the UI into preview (same posture as polish).
  const parseTokenRef = useRef(0)
  // 发起解析的 token：取消（parseTokenRef 自增）后到达的错误不展示
  const runTokenRef = useRef(0)

  const [draft, setDraft] = useState<PrdParseDraft | null>(null)
  const [rawPrdContent, setRawPrdContent] = useState<string>('')
  const [rawPrdFilename, setRawPrdFilename] = useState<string | undefined>()
  const [omitted, setOmitted] = useState<Set<string>>(new Set())
  const [truncated, setTruncated] = useState(false)
  const [period, setPeriod] = useState({ start: '', end: '' })
  const [periodInferred, setPeriodInferred] = useState(false)
  const [keywords, setKeywords] = useState<string[]>([])
  const [industry, setIndustry] = useState(
    () =>
      (typeof window !== 'undefined' &&
        localStorage.getItem(INDUSTRY_STORAGE_KEY)) ||
      DEFAULT_INDUSTRY
  )
  // 识别模型选择（会话内存态；仅影响本次 prd 识别）
  const [modelId, setModelId] = useState<string>(PRD_MODEL_DEFAULT)
  // 辅助提示词（会话内存态；与识别模型同口径，仅影响本次 prd 解析）
  const [auxPrompt, setAuxPrompt] = useState('')
  const { data: allModels } = useModels()
  const languageModels = (allModels ?? []).filter((m) => m.type === 'language')
  // 渲染期回落：选中的模型被删（列表里没了）→ 显示层回落哨兵，请求不发
  const modelValue = languageModels.some((m) => m.id === modelId)
    ? modelId
    : PRD_MODEL_DEFAULT

  const { data: existingEnvs } = useProjectEnvs('manage')
  const existingNames = new Set(
    (existingEnvs ?? []).map((env) => env.name.trim()).filter(Boolean)
  )

  const hasText = !!text.trim()
  const hasFile = !!file
  const bothInputs = hasText && hasFile
  const noInputs = !hasText && !hasFile

  const handleParse = () => {
    if (bothInputs || noInputs) return
    const form = new FormData()
    if (hasText) form.append('text', text.trim())
    else if (file) form.append('file', file)
    // 哨兵=系统默认链路：非哨兵才携带，仅影响本次识别
    if (modelValue !== PRD_MODEL_DEFAULT) form.append('model_id', modelValue)
    // 辅助提示词：去空白后非空才携带
    const aux = auxPrompt.trim()
    if (aux) form.append('aux_prompt', aux)
    const token = ++parseTokenRef.current
    runTokenRef.current = token
    setParseError(null)
    setPhase('parsing')
    progress
      .run((onEvent, signal) => projectEnvsApi.parsePrdStream(form, onEvent, signal))
      .then((result) => {
        // null = error/detached：错误经 progress.status 副作用回输入页
        if (!result || parseTokenRef.current !== token) return
        setRawPrdContent(result.prd_content || text.trim())
        setRawPrdFilename(result.prd_filename || file?.name || undefined)
        const role = result.draft.my_role.trim() || DEFAULT_MY_ROLE
        setDraft({
          ...result.draft,
          my_role: role,
        })
        const omittedSet = new Set(result.omitted)
        if (!result.draft.my_role.trim()) {
          omittedSet.delete('my_role')
        }
        setOmitted(omittedSet)
        setTruncated(result.input_truncated)

        const rawStart = result.draft.period_start?.trim()
        const rawEnd = result.draft.period_end?.trim()
        if (isPeriodValid(rawStart, rawEnd)) {
          setPeriod({ start: rawStart!, end: rawEnd! })
          setPeriodInferred(false)
        } else {
          setPeriod(inferDefaultPeriod())
          setPeriodInferred(true)
        }

        setKeywords(result.draft.keywords)
        if (result.draft.industry.trim()) setIndustry(result.draft.industry.trim())
        setPhase('preview')
      })
  }

  // 流失败 → 回输入页并记录分流信息（取消后的迟到错误不展示）
  useEffect(() => {
    if (progress.status !== 'error') return
    if (runTokenRef.current !== parseTokenRef.current) return
    setPhase((prev) => (prev === 'parsing' ? 'input' : prev))
    setParseError({ reason: progress.errorReason ?? 'parse_failed', message: progress.errorMessage })
  }, [progress.status, progress.errorReason, progress.errorMessage])

  const cancelParse = () => {
    parseTokenRef.current++
    progress.abort()
    setParseError(null)
    setPhase('input')
    setPeriodInferred(false)
  }

  const handleFileDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    setDragging(false)
    if (phase === 'parsing') return
    const droppedFile = event.dataTransfer.files?.[0]
    if (droppedFile) {
      setFile(droppedFile)
      setInputTab('file')
    }
  }

  const handleRemoveFile = () => {
    setFile(null)
    if (fileInputRef.current) {
      fileInputRef.current.value = ''
    }
  }

  const errorInfo = parseError

  const setField = (field: keyof PrdParseDraft, value: string) => {
    setDraft((prev) => (prev ? { ...prev, [field]: value } : prev))
  }

  const nameExists = !!draft?.name.trim() && existingNames.has(draft.name.trim())

  const violations = validatePeriod(period.start, period.end, importMode)
  const realBlocked =
    !draft?.name.trim() ||
    !draft?.background.trim() ||
    !draft?.tech_background.trim() ||
    !period.start ||
    !period.end ||
    violations.some((v) => v.severity === 'block') ||
    createPending
  const keywordsInvalid =
    keywords.length < KEYWORD_MIN || keywords.length > KEYWORD_MAX
  const mockBlocked =
    keywordsInvalid ||
    (!!period.start !== !!period.end) ||
    violations.some((v) => v.severity === 'block') ||
    mockPending

  const buildRealPayload = (): PrdImportRealPayload | null => {
    if (!draft || realBlocked) return null
    return {
      name: draft.name.trim(),
      background: draft.background.trim(),
      period_start: period.start,
      period_end: period.end,
      keywords,
      tech_background: draft.tech_background.trim(),
      tuning_process: draft.tuning_process.trim() || null,
      problems_solutions: draft.problems_solutions.trim() || null,
      my_role: draft.my_role.trim() || DEFAULT_MY_ROLE,
      prd_content: rawPrdContent || undefined,
      prd_filename: rawPrdFilename,
    }
  }

  const buildMockPayload = (): PrdImportMockPayload | null => {
    if (!draft || mockBlocked) return null
    const prdSeed: Record<string, string> = {}
    for (const field of NARRATIVE_FIELDS) {
      const value = draft[field].trim()
      if (value) prdSeed[field] = value
    }
    return {
      name: draft.name.trim(),
      keywords,
      industry,
      period_start: period.start,
      period_end: period.end,
      prd_seed: prdSeed,
      prd_content: rawPrdContent || undefined,
      prd_filename: rawPrdFilename,
    }
  }

  const confirmReal = () => {
    const payload = buildRealPayload()
    if (payload) onConfirmReal(payload)
  }

  const confirmMock = () => {
    const payload = buildMockPayload()
    if (payload) onConfirmMock(payload)
  }

  const generateReal = () => {
    const payload = buildRealPayload()
    if (payload) onGenerateReal?.(payload)
  }

  const generateMock = () => {
    const payload = buildMockPayload()
    if (payload) onGenerateMock?.(payload)
  }

  const omittedBadge = (field: string) =>
    omitted.has(field) ? (
      <span
        className="inline-flex items-center gap-1 rounded-sm bg-warn-tint/60 px-1.5 py-0.5 text-[11px] font-medium text-warn"
        data-testid={`prd-omitted-${field}`}
      >
        {t('projectEnvs.prdImport.omittedHint')}
      </span>
    ) : null

  return (
    <div className="space-y-5 py-1">
      {phase !== 'preview' && (
        <>
          {/* 模式选择：精致卡片式单选 */}
          <div className="space-y-2">
            <Label className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
              {t('projectEnvs.prdImport.modeLabel')}
            </Label>
            <div className="grid gap-3 sm:grid-cols-2">
              <button
                type="button"
                onClick={() => setImportMode('real')}
                data-testid="prd-mode-real"
                className={cn(
                  'group relative flex items-start gap-3 rounded-xl border p-3.5 text-left transition-all cursor-pointer',
                  importMode === 'real'
                    ? 'border-fern bg-fern-tint/30 ring-1 ring-fern/50 shadow-xs'
                    : 'border-border/80 hover:border-fern/50 hover:bg-muted/20 bg-card'
                )}
              >
                <div
                  className={cn(
                    'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-colors',
                    importMode === 'real'
                      ? 'bg-fern text-white shadow-xs'
                      : 'bg-muted text-muted-foreground group-hover:text-fern group-hover:bg-fern-tint/40'
                  )}
                >
                  <Building2 className="h-4 w-4" />
                </div>
                <div className="flex-1 min-w-0 pr-5">
                  <span className="font-semibold text-sm text-foreground block">
                    {t('projectEnvs.realModeTitle')}
                  </span>
                  <p className="mt-0.5 text-xs text-muted-foreground leading-normal line-clamp-2">
                    {t('projectEnvs.prdImport.modeReal')}
                  </p>
                </div>
                <div
                  className={cn(
                    'absolute top-3.5 right-3.5 flex h-4 w-4 items-center justify-center rounded-full border transition-all',
                    importMode === 'real'
                      ? 'border-fern bg-fern text-white'
                      : 'border-muted-foreground/30 bg-transparent'
                  )}
                >
                  {importMode === 'real' && <Check className="h-2.5 w-2.5 stroke-[3]" />}
                </div>
              </button>

              <button
                type="button"
                onClick={() => setImportMode('mock')}
                data-testid="prd-mode-mock"
                className={cn(
                  'group relative flex items-start gap-3 rounded-xl border p-3.5 text-left transition-all cursor-pointer',
                  importMode === 'mock'
                    ? 'border-teal bg-teal-tint/30 ring-1 ring-teal/50 shadow-xs'
                    : 'border-border/80 hover:border-teal/50 hover:bg-muted/20 bg-card'
                )}
              >
                <div
                  className={cn(
                    'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-colors',
                    importMode === 'mock'
                      ? 'bg-teal text-white shadow-xs'
                      : 'bg-muted text-muted-foreground group-hover:text-teal group-hover:bg-teal-tint/40'
                  )}
                >
                  <Bot className="h-4 w-4" />
                </div>
                <div className="flex-1 min-w-0 pr-5">
                  <span className="font-semibold text-sm text-foreground block">
                    {t('projectEnvs.mockModeTitle')}
                  </span>
                  <p className="mt-0.5 text-xs text-muted-foreground leading-normal line-clamp-2">
                    {t('projectEnvs.prdImport.modeMock')}
                  </p>
                </div>
                <div
                  className={cn(
                    'absolute top-3.5 right-3.5 flex h-4 w-4 items-center justify-center rounded-full border transition-all',
                    importMode === 'mock'
                      ? 'border-teal bg-teal text-white'
                      : 'border-muted-foreground/30 bg-transparent'
                  )}
                >
                  {importMode === 'mock' && <Check className="h-2.5 w-2.5 stroke-[3]" />}
                </div>
              </button>
            </div>
          </div>

          {/* 输入来源切换栏：上传文件 vs 粘贴文本 */}
          <div className="space-y-3">
            <div className="flex items-center justify-between border-b border-border/60 pb-2">
              <div className="flex gap-1 rounded-lg bg-muted/40 p-1">
                <button
                  type="button"
                  onClick={() => setInputTab('file')}
                  className={cn(
                    'flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-all cursor-pointer',
                    inputTab === 'file'
                      ? 'bg-card text-foreground shadow-xs'
                      : 'text-muted-foreground hover:text-foreground'
                  )}
                >
                  <UploadCloud className="h-3.5 w-3.5" />
                  <span>{t('projectEnvs.prdImport.fileLabel')}</span>
                  {file && <span className="h-1.5 w-1.5 rounded-full bg-teal" />}
                </button>
                <button
                  type="button"
                  onClick={() => setInputTab('text')}
                  className={cn(
                    'flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-all cursor-pointer',
                    inputTab === 'text'
                      ? 'bg-card text-foreground shadow-xs'
                      : 'text-muted-foreground hover:text-foreground'
                  )}
                >
                  <FileText className="h-3.5 w-3.5" />
                  <span>{t('projectEnvs.prdImport.textLabel')}</span>
                  {text.trim() && <span className="h-1.5 w-1.5 rounded-full bg-teal" />}
                </button>
              </div>
              <span className="text-[11px] text-muted-foreground">
                {t('projectEnvs.prdImport.inputSwitchHint')}
              </span>
            </div>

            {/* 文件上传面板 */}
            <div className={cn('space-y-2', inputTab !== 'file' && 'hidden')}>
              <Label htmlFor="prd-file" className="sr-only">
                {t('projectEnvs.prdImport.fileLabel')}
              </Label>
              {!file ? (
                <div
                  onDragOver={(event) => {
                    event.preventDefault()
                    setDragging(true)
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={handleFileDrop}
                  onClick={() => fileInputRef.current?.click()}
                  className={cn(
                    'group relative flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-7 text-center transition-all cursor-pointer',
                    dragging
                      ? 'border-primary bg-primary/5 ring-4 ring-primary/10'
                      : 'border-border/80 hover:border-primary/60 hover:bg-muted/30 bg-muted/10'
                  )}
                >
                  <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-muted/80 text-muted-foreground group-hover:scale-105 group-hover:text-primary group-hover:bg-primary/10 transition-all">
                    <UploadCloud className="h-6 w-6" />
                  </div>
                  <p className="mt-3 text-sm font-medium text-foreground">
                    {t('projectEnvs.prdImport.fileDropHint')}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {t('projectEnvs.prdImport.fileHint')}
                  </p>
                  <Input
                    id="prd-file"
                    ref={fileInputRef}
                    type="file"
                    accept=".txt,.md,.pdf,.docx"
                    disabled={phase === 'parsing'}
                    onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                    data-testid="prd-file-input"
                    className="sr-only"
                  />
                </div>
              ) : (
                <div className="flex items-center justify-between rounded-xl border border-border/80 bg-muted/30 p-4 transition-all">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-teal-tint/50 text-teal">
                      <FileText className="h-5 w-5" />
                    </div>
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-foreground truncate max-w-sm sm:max-w-md">
                        {file.name}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {formatFileSize(file.size)} · {t('projectEnvs.prdImport.fileReady')}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => fileInputRef.current?.click()}
                      className="h-8 text-xs"
                    >
                      {t('projectEnvs.prdImport.fileReplace')}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={handleRemoveFile}
                      className="h-8 w-8 p-0 text-muted-foreground hover:text-destructive"
                    >
                      <X className="h-4 w-4" />
                    </Button>
                  </div>
                  <Input
                    id="prd-file"
                    ref={fileInputRef}
                    type="file"
                    accept=".txt,.md,.pdf,.docx"
                    disabled={phase === 'parsing'}
                    onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                    data-testid="prd-file-input"
                    className="sr-only"
                  />
                </div>
              )}
            </div>

            {/* 文本粘贴面板 */}
            <div className={cn('space-y-1.5', inputTab !== 'text' && 'hidden')}>
              <Label htmlFor="prd-text" className="text-xs text-muted-foreground">
                {t('projectEnvs.prdImport.textLabel')}
              </Label>
              <Textarea
                id="prd-text"
                value={text}
                disabled={phase === 'parsing'}
                onChange={(event) => setText(event.target.value)}
                placeholder={t('projectEnvs.prdImport.textPlaceholder')}
                rows={7}
                maxLength={100000}
                className="font-mono text-xs leading-relaxed resize-y"
              />
              <div className="flex justify-end text-[11px] text-muted-foreground">
                {t('projectEnvs.prdImport.charCount', { count: text.length })}
              </div>
            </div>
          </div>

          {/* 状态与校验提示条 */}
          {(bothInputs || noInputs) && phase === 'input' && (
            <div
              className={cn(
                'flex items-center gap-2 rounded-lg px-3 py-2 text-xs transition-colors',
                bothInputs
                  ? 'bg-warn-tint/50 text-warn border border-warn/30'
                  : 'bg-muted/40 text-muted-foreground'
              )}
            >
              <Info className="h-3.5 w-3.5 shrink-0" />
              <span data-testid="prd-inputs-hint">
                {t(
                  bothInputs
                    ? 'projectEnvs.prdImport.bothInputsHint'
                    : 'projectEnvs.prdImport.emptyInputsHint'
                )}
              </span>
            </div>
          )}

          {errorInfo && phase === 'input' && (
            <div
              className="flex items-center gap-2 rounded-lg bg-warn-tint/50 border border-warn/30 px-3 py-2 text-xs text-warn"
              data-testid="prd-parse-error"
            >
              <Info className="h-3.5 w-3.5 shrink-0" />
              <span data-testid="prd-parse-error-reason" data-reason={errorInfo.reason}>
                {errorInfo.reason === 'model_timeout'
                  ? t('projectEnvs.prdImport.parseTimeout')
                  : errorInfo.reason === 'model_error'
                    ? t('projectEnvs.prdImport.parseModelError')
                    : errorInfo.reason === 'model_not_configured'
                      ? t('projectEnvs.prdImport.parseModelNotConfigured')
                      : errorInfo.reason === 'prompt_too_long'
                        ? t('projectEnvs.prdImport.parsePromptTooLong')
                        : errorInfo.reason === 'network'
                          ? t('projectEnvs.prdImport.parseFailed')
                          : (errorInfo.message ?? t('projectEnvs.prdImport.parseFailed'))}
              </span>
            </div>
          )}

          {/* 识别模型选择：哨兵=系统默认链路；仅影响本次识别 */}
          <div className="grid gap-1.5">
            <Label htmlFor="prd-parse-model" className="text-xs text-muted-foreground">
              {t('projectEnvs.prdImport.modelLabel')}
            </Label>
            <Select value={modelValue} onValueChange={setModelId}>
              <SelectTrigger
                id="prd-parse-model"
                size="sm"
                disabled={phase === 'parsing'}
                data-testid="prd-parse-model-select"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={PRD_MODEL_DEFAULT}>
                  {t('projectEnvs.prdImport.modelDefault')}
                </SelectItem>
                {languageModels.map((m) => (
                  <SelectItem key={m.id} value={m.id}>
                    {m.name || m.id}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-[11px] text-muted-foreground">
              {t('projectEnvs.prdImport.modelHint')}
            </p>
          </div>

          {/* 辅助提示词：随本次解析请求发送，方向性参考（会话内存态） */}
          <div className="grid gap-1.5">
            <Label htmlFor="prd-aux-prompt" className="text-xs text-muted-foreground">
              {t('projectEnvs.prdImport.prdAuxPromptLabel')}
            </Label>
            <Textarea
              id="prd-aux-prompt"
              value={auxPrompt}
              disabled={phase === 'parsing'}
              onChange={(event) => setAuxPrompt(event.target.value)}
              placeholder={t('projectEnvs.prdImport.prdAuxPromptPlaceholder')}
              rows={2}
              maxLength={2000}
              data-testid="prd-aux-prompt"
              className="bg-card text-xs leading-relaxed resize-y"
            />
            <p className="text-[11px] text-muted-foreground">
              {t('projectEnvs.prdImport.prdAuxPromptHint')}
            </p>
          </div>

          {/* 解析加载态：实时进度面板（秒表/tok/s/tokens/阶段）+ 取消 */}
          {phase === 'parsing' ? (
            <div className="space-y-2">
              <span data-testid="prd-parsing" className="hidden">
                {t('projectEnvs.prdImport.parsing')}
              </span>
              <LlmProgressPanel
                title={t('projectEnvs.prdImport.parsing')}
                metrics={progress.metrics}
                stage={progress.stage ?? 'preparing'}
                testId="prd-parse-progress"
                onStop={cancelParse}
                stopLabel={t('projectEnvs.prdImport.parseCancel')}
              />
              <p className="text-xs text-muted-foreground">
                {t('projectEnvs.prdImport.parsingDetail')}
              </p>
            </div>
          ) : (
            <div className="flex justify-between items-center gap-2 border-t border-border/60 pt-3">
              <Button variant="outline" size="sm" onClick={onBack}>
                {t('projectEnvs.prdImport.back')}
              </Button>
              <Button
                size="sm"
                onClick={handleParse}
                disabled={bothInputs || noInputs}
                data-testid="prd-parse-submit"
                className="gap-1.5"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {t('projectEnvs.prdImport.parse')}
              </Button>
            </div>
          )}
        </>
      )}

      {/* 阶段 3：解析结果预览与调整 */}
      {phase === 'preview' && draft && (
        <div className="space-y-4">
          <div className="flex items-center justify-between border-b border-border/60 pb-2">
            <div>
              <p className="text-sm font-semibold text-foreground">
                {t('projectEnvs.prdImport.previewTitle')}
              </p>
              <p className="text-xs text-muted-foreground mt-0.5">
                {t('projectEnvs.prdImport.previewHint')}
              </p>
            </div>
            {importMode === 'real' ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-fern-tint/40 px-2.5 py-0.5 text-xs font-medium text-fern">
                <Building2 className="h-3 w-3" />
                {t('projectEnvs.realModeTitle')}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-tint/40 px-2.5 py-0.5 text-xs font-medium text-teal">
                <Bot className="h-3 w-3" />
                {t('projectEnvs.mockModeTitle')}
              </span>
            )}
          </div>

          {truncated && (
            <div
              className="flex items-center gap-2 rounded-lg bg-warn-tint/50 border border-warn/30 p-2.5 text-xs text-warn"
              data-testid="prd-truncated-warning"
            >
              <Info className="h-3.5 w-3.5 shrink-0" />
              <span>{t('projectEnvs.prdImport.truncatedWarning')}</span>
            </div>
          )}

          {/* 区块 1：基本项目要素 */}
          <div className="rounded-xl border border-border/80 bg-muted/10 p-4 space-y-3.5">
            <h4 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
              {t('projectEnvs.prdImport.sectionBasics')}
            </h4>
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <Label htmlFor="prd-name" className="text-xs font-medium">
                  {t('projectEnvs.nameLabel')} *
                </Label>
                {omittedBadge('name')}
              </div>
              <Input
                id="prd-name"
                value={draft.name}
                onChange={(event) => setField('name', event.target.value)}
                maxLength={100}
                data-testid="prd-name-input"
                className="bg-card"
              />
              {nameExists && (
                <p className="text-xs text-warn" data-testid="prd-name-exists">
                  {t('projectEnvs.prdImport.nameExists')}
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <Label className="text-xs font-medium">
                  {t('projectEnvs.periodStart')} / {t('projectEnvs.periodEnd')}
                  {importMode === 'real' ? ' *' : ''}
                </Label>
                <div className="flex items-center gap-1">
                  {omittedBadge('period_start')}
                  {omittedBadge('period_end')}
                </div>
              </div>
              <TimeRangeField
                value={period}
                onChange={(next) => {
                  setPeriod(next)
                  setPeriodInferred(false)
                }}
                mode={importMode}
                idPrefix="prd-period"
              />
              {periodInferred && (
                <p
                  className="text-xs text-muted-foreground"
                  data-testid="prd-period-inferred-hint"
                >
                  {t('projectEnvs.prdImport.periodInferredHint')}
                </p>
              )}
            </div>

            {importMode === 'mock' && (
              <div className="grid gap-3 sm:grid-cols-2 pt-1">
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="prd-industry" className="text-xs font-medium">
                      {t('projectEnvs.mockIndustryLabel')}
                    </Label>
                    {omittedBadge('industry')}
                  </div>
                  <IndustryCombobox id="prd-industry" value={industry} onChange={setIndustry} />
                </div>
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <Label className="text-xs font-medium">
                      {t('projectEnvs.mockKeywordsLabel')} *
                    </Label>
                    {omittedBadge('keywords')}
                  </div>
                  <KeywordInput keywords={keywords} onChange={setKeywords} />
                </div>
              </div>
            )}
          </div>

          {/* 区块 2：核心叙述字段 */}
          <div className="rounded-xl border border-border/80 bg-muted/10 p-4 space-y-3.5">
            <h4 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
              {t('projectEnvs.prdImport.sectionNarrative')}
            </h4>
            {(
              [
                ['background', 'backgroundLabel', 4, true],
                ['tech_background', 'techBackgroundLabel', 3, true],
              ] as const
            ).map(([field, labelKey, rows, required]) => (
              <div key={field} className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <Label htmlFor={`prd-${field}`} className="text-xs font-medium">
                    {t(`projectEnvs.${labelKey}`)}
                    {required && importMode === 'real' ? ' *' : ''}
                  </Label>
                  {omittedBadge(field)}
                </div>
                <Textarea
                  id={`prd-${field}`}
                  value={draft[field]}
                  onChange={(event) => setField(field, event.target.value)}
                  rows={rows}
                  data-testid={`prd-field-${field}`}
                  className="bg-card leading-relaxed text-xs"
                />
              </div>
            ))}
          </div>

          {/* 区块 3：经验沉淀与角色 */}
          <div className="rounded-xl border border-border/80 bg-muted/10 p-4 space-y-3.5">
            <h4 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
              {t('projectEnvs.prdImport.sectionRole')}
            </h4>
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <Label htmlFor="prd-my_role" className="text-xs font-medium">
                  {t('projectEnvs.myRoleLabel')}
                </Label>
                {omittedBadge('my_role')}
              </div>
              <Textarea
                id="prd-my_role"
                value={draft.my_role}
                onChange={(event) => setField('my_role', event.target.value)}
                rows={2}
                data-testid="prd-field-my_role"
                className="bg-card text-xs"
              />
              {importMode === 'real' && !draft.my_role.trim() && (
                <p className="text-xs text-muted-foreground" data-testid="prd-role-default-hint">
                  {t('projectEnvs.prdImport.roleDefaultHint', { role: DEFAULT_MY_ROLE })}
                </p>
              )}
            </div>

            {(
              [
                ['tuning_process', 'tuningLabel', 2, false],
                ['problems_solutions', 'problemsLabel', 2, false],
              ] as const
            ).map(([field, labelKey, rows, required]) => (
              <div key={field} className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <Label htmlFor={`prd-${field}`} className="text-xs font-medium">
                    {t(`projectEnvs.${labelKey}`)}
                    {required && importMode === 'real' ? ' *' : ''}
                  </Label>
                  {omittedBadge(field)}
                </div>
                <Textarea
                  id={`prd-${field}`}
                  value={draft[field]}
                  onChange={(event) => setField(field, event.target.value)}
                  rows={rows}
                  data-testid={`prd-field-${field}`}
                  className="bg-card text-xs"
                />
              </div>
            ))}
          </div>

          {/* 底部操作条 */}
          <div className="flex justify-between items-center gap-2 border-t border-border/60 pt-3">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setPhase('input')
                setPeriodInferred(false)
                setParseError(null)
              }}
            >
              {t('projectEnvs.prdImport.back')}
            </Button>
            {importMode === 'real' ? (
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={realBlocked}
                  onClick={generateReal}
                  data-testid="prd-generate-real"
                >
                  {createPending && <Loader2 className="h-4 w-4 animate-spin" />}
                  {t('projectEnvs.generateMaterials')}
                </Button>
                <Button
                  size="sm"
                  disabled={realBlocked}
                  onClick={confirmReal}
                  data-testid="prd-confirm-real"
                  className="gap-1.5"
                >
                  {createPending && <Loader2 className="h-4 w-4 animate-spin" />}
                  {t('projectEnvs.prdImport.confirmReal')}
                </Button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={mockBlocked}
                  onClick={generateMock}
                  data-testid="prd-generate-mock"
                >
                  {mockPending && <Loader2 className="h-4 w-4 animate-spin" />}
                  {t('projectEnvs.generateMaterials')}
                </Button>
                <Button
                  size="sm"
                  disabled={mockBlocked}
                  onClick={confirmMock}
                  data-testid="prd-confirm-mock"
                  className="gap-1.5"
                >
                  {mockPending && <Loader2 className="h-4 w-4 animate-spin" />}
                  {t('projectEnvs.prdImport.confirmMock')}
                </Button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
