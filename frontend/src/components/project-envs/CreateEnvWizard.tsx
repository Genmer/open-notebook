'use client'

import { useEffect, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { WizardContainer, type WizardStep } from '@/components/ui/wizard-container'
import { cn } from '@/lib/utils'
import { Building2, Bot, FileText, Loader2, Plus, Sparkles } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  useCreateProjectEnv,
  useMockGenerateProjectEnv,
  useProjectEnv,
} from '@/lib/hooks/use-project-envs'
import { useLlmProgressStream } from '@/lib/hooks/use-llm-progress-stream'
import { projectEnvsApi } from '@/lib/api/project-envs'
import { LlmProgressPanel } from '@/components/common/LlmProgressPanel'
import { KeywordInput, KEYWORD_MAX, KEYWORD_MIN } from './KeywordInput'
import { CreationModeStep } from './CreationModeStep'
import { MaterialSelectionStep, type MaterialTab } from './MaterialSelectionStep'
import { PrdImportPanel, DEFAULT_MY_ROLE } from './PrdImportPanel'
import type {
  PrdImportMockPayload,
  PrdImportRealPayload,
} from './PrdImportPanel'
import { TimeRangeField } from './TimeRangeField'
import { VerificationPanel } from './VerificationPanel'
import { IndustryCombobox } from '@/components/ruankao/IndustryCombobox'
import { IndustryContextCard } from '@/components/ruankao/IndustryContextCard'
import {
  DEFAULT_INDUSTRY,
  INDUSTRY_POOL_NAMES,
  INDUSTRY_STORAGE_KEY,
} from '@/lib/ruankao/industry-pool'
import type { RuankaoWizardSeed } from '@/lib/ruankao/wizard-seed'
import { validatePeriod, parseMonthsFromText, type ProjectEnvMode } from '@/lib/utils/project-env-time'

type PolishState =
  | { phase: 'idle' }
  | { phase: 'loading' }
  | { phase: 'preview'; polished: string }
  | { phase: 'error' }

interface CreateEnvWizardProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  // Reopen an existing env straight at the verification step (list row click
  // on a pending / needs_review environment).
  initialEnvId?: string | null
  // 一次性种子（wizardSeed 通道）：打开时以 mock 模式落到第 2 步并条件式
  // 带值（存在才落值——keywords/name-only 种子不触碰 industry 受控输入），
  // 优先级 preset > localStorage > 默认；父层在关闭时清空
  preset?: RuankaoWizardSeed | null
}

export function CreateEnvWizard({ open, onOpenChange, initialEnvId, preset }: CreateEnvWizardProps) {
  const { t } = useTranslation()
  const [step, setStep] = useState(1)
  const [mode, setMode] = useState<ProjectEnvMode | null>(null)
  // PRD 导入：点击第三卡后 step 仍为 1，用本地开关替换卡片区为导入面板
  const [importActive, setImportActive] = useState(false)

  // Real-project form
  const [name, setName] = useState('')
  const [period, setPeriod] = useState({ start: '', end: '' })
  const [background, setBackground] = useState('')
  const [techBackground, setTechBackground] = useState('')
  const [tuning, setTuning] = useState('')
  const [problems, setProblems] = useState('')
  // 软考论文作者默认身份：预填不用手敲，可改（PRD real 通道同款默认见 PrdImportPanel）
  const [myRole, setMyRole] = useState(DEFAULT_MY_ROLE)
  // scale 输入已移除（人员/规模/资金三层禁令）：关闭用户手填规模的入口
  const [polish, setPolish] = useState<PolishState>({ phase: 'idle' })
  const [polishAdopted, setPolishAdopted] = useState(false)
  // Token fence: a canceled polish may still resolve later; the stale
  // response must not overwrite the returned-to-idle UI.
  const polishTokenRef = useRef(0)

  // Mock form
  const [mockName, setMockName] = useState('')
  const [industry, setIndustry] = useState(
    () =>
      (typeof window !== 'undefined' &&
        localStorage.getItem(INDUSTRY_STORAGE_KEY)) ||
      DEFAULT_INDUSTRY
  )
  const [keywords, setKeywords] = useState<string[]>([])
  const [mockPeriod, setMockPeriod] = useState({ start: '', end: '' })
  const [mockPeriodTouched, setMockPeriodTouched] = useState(false)

  const [envId, setEnvId] = useState<string | null>(null)

  // Materials step (mock only): selection state lives here so switching
  // wizard steps or tabs never drops what the user already picked.
  const [materialTab, setMaterialTab] = useState<MaterialTab>('materials')
  const [selectedMaterialIds, setSelectedMaterialIds] = useState<Set<string>>(new Set())
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null)
  const [reopenPending, setReopenPending] = useState(false)
  // 生成素材（创造模式）：三通道入口或 creation_pending 重开时插入创造模式步，
  // 收口（finalize）后留在第 4 步进既有验证轮询
  const [creationActive, setCreationActive] = useState(false)

  const createMutation = useCreateProjectEnv()
  const mockMutation = useMockGenerateProjectEnv()
  const mockMaterialsMutation = useMockGenerateProjectEnv()
  // 背景润色走流式（断连即取消）+ 实时进度面板
  const polishProgress = useLlmProgressStream()

  // mock-generate always creates a NEW env row, so a second submit from
  // step 2 while the current row is still mid-flight would silently fork
  // the work — block it instead.
  const { data: currentEnv } = useProjectEnv(envId)
  const envInFlight =
    !!envId &&
    !!currentEnv &&
    !['verified', 'needs_review', 'failed'].includes(String(currentEnv.status))

  // Reopen routing needs the row (source_type + status) before the target
  // step is known; keep the indicator steady with a loading body meanwhile.
  const { data: reopenedEnv, isError: reopenError } = useProjectEnv(
    open && initialEnvId ? initialEnvId : null
  )

  // 生成素材步（创造模式）与素材挑选步共用第 3 步槽位；真实通道平时只有
  // 三步，进入创造模式后验证步后移到第 4 步
  const showMidStep = mode === 'mock' || creationActive
  const lastStep = showMidStep ? 4 : 3
  const steps: WizardStep[] = [
    { number: 1, title: t('projectEnvs.stepMode'), description: '' },
    { number: 2, title: t('projectEnvs.stepDetails'), description: '' },
    ...(showMidStep
      ? [
          {
            number: 3,
            title: creationActive
              ? t('projectEnvs.stepCreation')
              : t('projectEnvs.stepMaterials'),
            description: '',
          },
        ]
      : []),
    { number: lastStep, title: t('projectEnvs.stepVerify'), description: '' },
  ]

  useEffect(() => {
    if (!open) {
      // Dialog state is parent-cleared by design; reset everything on close.
      setStep(1)
      setMode(null)
      setImportActive(false)
      setName('')
      setPeriod({ start: '', end: '' })
      setBackground('')
      setTechBackground('')
      setTuning('')
      setProblems('')
      setMyRole(DEFAULT_MY_ROLE)
      setPolish({ phase: 'idle' })
      setPolishAdopted(false)
      setMockName('')
      setKeywords([])
      setMockPeriod({ start: '', end: '' })
      setMockPeriodTouched(false)
      setEnvId(null)
      setMaterialTab('materials')
      setSelectedMaterialIds(new Set())
      setSelectedRouteId(null)
      setReopenPending(false)
      setCreationActive(false)
    } else if (initialEnvId) {
      setEnvId(initialEnvId)
      setReopenPending(true)
    } else if (preset) {
      // 行业池点条目 / 题库「生成整篇练习文」：直接进入 mock 第 2 步并带值
      // （一次性种子）。条件式落值：字段存在才写对应 state，keywords-only
      // 种子不得把 industry 受控输入打成 undefined
      setMode('mock')
      setStep(2)
      if (preset.industry) setIndustry(preset.industry)
      if (preset.keywords) setKeywords(preset.keywords)
      if (preset.name) setMockName(preset.name)
    }
  }, [open, initialEnvId, preset])

  useEffect(() => {
    if (!open || !initialEnvId || !reopenPending) return
    if (reopenedEnv) {
      setMode(reopenedEnv.source_type)
      const reopenStatus = String(reopenedEnv.status)
      if (reopenStatus === 'creation_pending') {
        // 创造模式断点续作：落创造模式步（对齐 pending 落验证步的模式）
        setCreationActive(true)
        setStep(3)
      } else {
        // Mock envs land on the materials step whenever the candidate store
        // matters: mid-generation, awaiting a pick, or failed (failed lets the
        // user re-pick from the stored batch or retry/skip from the banner).
        setStep(
          reopenedEnv.source_type === 'mock' &&
            ['material_pending', 'material_ready', 'failed'].includes(
              reopenStatus
            )
            ? 3
            : reopenedEnv.source_type === 'mock'
              ? 4
              : 3
        )
      }
      setReopenPending(false)
    } else if (reopenError) {
      // Row vanished (deleted elsewhere): land on verify like before; the
      // panel surfaces the missing env.
      setStep(3)
      setReopenPending(false)
    }
  }, [open, initialEnvId, reopenPending, reopenedEnv, reopenError])

  // Real form: R1 blocks, R2/R3 only warn (decision ②).
  const realViolations = validatePeriod(period.start, period.end, 'real')
  const realBlocked =
    realViolations.some((v) => v.severity === 'block') ||
    !name.trim() ||
    !background.trim() ||
    !techBackground.trim() ||
    !period.start ||
    !period.end ||
    polish.phase === 'loading' ||
    createMutation.isPending

  // Mock form: every violation blocks (decision ②).
  const mockViolations = validatePeriod(mockPeriod.start, mockPeriod.end, 'mock')
  const mockKeywordsInvalid =
    keywords.length < KEYWORD_MIN || keywords.length > KEYWORD_MAX
  const mockBlocked =
    mockKeywordsInvalid ||
    (!!mockPeriod.start !== !!mockPeriod.end) ||
    mockViolations.some((v) => v.severity === 'block') ||
    mockMutation.isPending ||
    mockMaterialsMutation.isPending ||
    envInFlight

  const handlePolish = () => {
    if (!background.trim()) return
    const token = ++polishTokenRef.current
    setPolish({ phase: 'loading' })
    polishProgress
      .run((onEvent, signal) =>
        projectEnvsApi.polishBackgroundStream(
          {
            background: background.trim(),
            name: name.trim() || undefined,
            tech_background: techBackground.trim() || undefined,
          },
          onEvent,
          signal,
        ),
      )
      .then((result) => {
        if (!result || polishTokenRef.current !== token) return
        setPolish({ phase: 'preview', polished: result.polished })
      })
  }

  // 流失败 → error 态（取消后的迟到错误由 token fence 吞掉）
  useEffect(() => {
    if (polishProgress.status === 'error' && polish.phase === 'loading') {
      setPolish({ phase: 'error' })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [polishProgress.status])

  const cancelPolish = () => {
    polishTokenRef.current++
    polishProgress.abort()
    setPolish({ phase: 'idle' })
  }

  const adoptPolish = () => {
    if (polish.phase !== 'preview') return
    setBackground(polish.polished)
    setPolishAdopted(true)
    setPolish({ phase: 'idle' })
  }

  const submitReal = () => {
    createMutation.mutate(
      {
        name: name.trim(),
        background: background.trim(),
        period_start: period.start,
        period_end: period.end,
        source_type: 'real',
        tech_background: techBackground.trim(),
        tuning_process: tuning.trim() || null,
        problems_solutions: problems.trim() || null,
        my_role: myRole.trim() || null,
        background_ai_polished: polishAdopted,
      },
      {
        onSuccess: (env) => {
          setEnvId(env.id)
          setStep(3)
        },
      }
    )
  }

  // 生成素材（真实通道）：建行不验证（defer_verification），进创造模式步
  const submitRealCreation = () => {
    createMutation.mutate(
      {
        name: name.trim(),
        background: background.trim(),
        period_start: period.start,
        period_end: period.end,
        source_type: 'real',
        tech_background: techBackground.trim(),
        tuning_process: tuning.trim() || null,
        problems_solutions: problems.trim() || null,
        my_role: myRole.trim() || null,
        background_ai_polished: polishAdopted,
        defer_verification: true,
      },
      {
        onSuccess: (env) => {
          setCreationActive(true)
          setEnvId(env.id)
          setStep(3)
        },
      }
    )
  }

  // 行业偏好随提交持久化（不在每次击键时写），下次打开向导时回填
  const persistIndustry = () => {
    if (typeof window !== 'undefined') {
      localStorage.setItem('project-env-industry', industry.trim())
    }
  }

  // flow='creation'（生成素材）：不提交后台任务，落创造模式步逐框把关；
  // flow='direct'（创建并验证）跑既有 draft+verify 管线
  const submitMockCreation = () => {
    persistIndustry()
    mockMaterialsMutation.mutate(
      {
        name: mockName.trim() || undefined,
        keywords,
        industry: industry.trim() || undefined,
        period_start: mockPeriod.start || undefined,
        period_end: mockPeriod.end || undefined,
        flow: 'creation',
      },
      {
        onSuccess: (result) => {
          setCreationActive(true)
          setEnvId(result.id)
          setStep(3)
        },
      }
    )
  }

  const submitMock = () => {
    persistIndustry()
    mockMutation.mutate(
      {
        name: mockName.trim() || undefined,
        keywords,
        industry: industry.trim() || undefined,
        period_start: mockPeriod.start || undefined,
        period_end: mockPeriod.end || undefined,
        flow: 'direct',
      },
      {
        onSuccess: (result) => {
          setEnvId(result.id)
          setStep(lastStep)
        },
      }
    )
  }

  // PRD 导入 real 通道：解析结果经预览确认后走既有 create 端点（+prd_imported）；
  // keywords 必须随行（库 schema 非空 array<string>，缺省会被后端折叠成 []）
  const submitImportReal = (payload: PrdImportRealPayload) => {
    createMutation.mutate(
      {
        name: payload.name,
        background: payload.background,
        period_start: payload.period_start,
        period_end: payload.period_end,
        source_type: 'real',
        keywords: payload.keywords,
        tech_background: payload.tech_background,
        tuning_process: payload.tuning_process,
        problems_solutions: payload.problems_solutions,
        my_role: payload.my_role,
        prd_imported: true,
        background_ai_polished: false,
        prd_content: payload.prd_content,
        prd_filename: payload.prd_filename,
      },
      {
        onSuccess: (env) => {
          setMode('real')
          setEnvId(env.id)
          setStep(3)
        },
      }
    )
  }

  // PRD 导入 mock 通道：PRD 即信息源，flow=direct 跳过素材步直接进验证
  const submitImportMock = (payload: PrdImportMockPayload) => {
    if (typeof window !== 'undefined') {
      localStorage.setItem('project-env-industry', payload.industry.trim())
    }
    mockMutation.mutate(
      {
        name: payload.name || undefined,
        keywords: payload.keywords,
        industry: payload.industry.trim() || undefined,
        period_start: payload.period_start || undefined,
        period_end: payload.period_end || undefined,
        flow: 'direct',
        prd_seed: payload.prd_seed,
        prd_content: payload.prd_content,
        prd_filename: payload.prd_filename,
      },
      {
        onSuccess: (result) => {
          setMode('mock')
          setEnvId(result.id)
          setStep(4)
        },
      }
    )
  }

  // PRD 导入生成素材（real 通道）：同 confirmReal 的建行字段 + defer_verification
  const submitImportRealCreation = (payload: PrdImportRealPayload) => {
    createMutation.mutate(
      {
        name: payload.name,
        background: payload.background,
        period_start: payload.period_start,
        period_end: payload.period_end,
        source_type: 'real',
        keywords: payload.keywords,
        tech_background: payload.tech_background,
        tuning_process: payload.tuning_process,
        problems_solutions: payload.problems_solutions,
        my_role: payload.my_role,
        prd_imported: true,
        background_ai_polished: false,
        prd_content: payload.prd_content,
        prd_filename: payload.prd_filename,
        defer_verification: true,
      },
      {
        onSuccess: (env) => {
          setMode('real')
          setCreationActive(true)
          setEnvId(env.id)
          setStep(3)
        },
      }
    )
  }

  // PRD 导入生成素材（mock 通道）：flow=creation + prd_seed，落创造模式步
  const submitImportMockCreation = (payload: PrdImportMockPayload) => {
    if (typeof window !== 'undefined') {
      localStorage.setItem('project-env-industry', payload.industry.trim())
    }
    mockMutation.mutate(
      {
        name: payload.name || undefined,
        keywords: payload.keywords,
        industry: payload.industry.trim() || undefined,
        period_start: payload.period_start || undefined,
        period_end: payload.period_end || undefined,
        flow: 'creation',
        prd_seed: payload.prd_seed,
        prd_content: payload.prd_content,
        prd_filename: payload.prd_filename,
      },
      {
        onSuccess: (result) => {
          setMode('mock')
          setCreationActive(true)
          setEnvId(result.id)
          setStep(3)
        },
      }
    )
  }

  // Keyword text may carry explicit YYYY.MM hints; prefill the pickers until
  // the user touches them (after that the pickers win, per decision ③).
  const handleKeywordsChange = (next: string[]) => {
    setKeywords(next)
    if (mockPeriodTouched) return
    const months = parseMonthsFromText(next.join(' '))
    if (months.length >= 2 && months[0] !== months[1]) {
      const [start, end] = [...months].sort()
      setMockPeriod({ start, end })
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-hidden p-0 sm:max-w-3xl flex flex-col">
        <DialogHeader className="px-6 pt-5 pb-3 border-b border-border/60">
          <DialogTitle className="flex items-center gap-2.5 text-base font-semibold">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Building2 className="h-4 w-4" />
            </div>
            {t('projectEnvs.wizardTitle')}
          </DialogTitle>
        </DialogHeader>
        <div className="flex-1 min-w-0 overflow-hidden flex flex-col">
          <WizardContainer
            currentStep={step}
            steps={steps}
            onStepClick={setStep}
            className="border-0 rounded-none shadow-none flex-1 max-h-[calc(90vh-4.5rem)]"
          >
            {open && initialEnvId && reopenPending ? (
              <div className="flex items-center justify-center py-10 text-muted-foreground">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                {t('common.loading')}
              </div>
            ) : (
              <>
            {step === 1 && importActive && (
              <PrdImportPanel
                createPending={createMutation.isPending}
                mockPending={mockMutation.isPending}
                onConfirmReal={submitImportReal}
                onConfirmMock={submitImportMock}
                onGenerateReal={submitImportRealCreation}
                onGenerateMock={submitImportMockCreation}
                onBack={() => setImportActive(false)}
              />
            )}

            {step === 1 && !importActive && (
              <div className="space-y-4 py-2">
                <p className="text-xs text-muted-foreground">
                  {t('projectEnvs.sharedNote')}
                </p>
                <div className="grid gap-3 sm:grid-cols-3">
                  <button
                    type="button"
                    onClick={() => {
                      setMode('real')
                      setStep(2)
                    }}
                    className={cn(
                      'group relative flex flex-col justify-between rounded-xl border p-4 text-left transition-all cursor-pointer',
                      'border-border/80 hover:border-fern/60 hover:bg-muted/20 bg-card hover:shadow-xs',
                      mode === 'real' && 'border-fern bg-fern-tint/30 ring-1 ring-fern/50'
                    )}
                    data-testid="env-mode-real"
                  >
                    <div>
                      <div className="mb-2.5 flex h-9 w-9 items-center justify-center rounded-lg bg-fern-tint/50 text-fern transition-transform group-hover:scale-105">
                        <Building2 className="h-4.5 w-4.5" />
                      </div>
                      <div className="font-semibold text-sm text-foreground">
                        {t('projectEnvs.realModeTitle')}
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground leading-relaxed line-clamp-3">
                        {t('projectEnvs.realModeDesc')}
                      </p>
                    </div>
                  </button>

                  <button
                    type="button"
                    onClick={() => {
                      setMode('mock')
                      setStep(2)
                    }}
                    className={cn(
                      'group relative flex flex-col justify-between rounded-xl border p-4 text-left transition-all cursor-pointer',
                      'border-border/80 hover:border-teal/60 hover:bg-muted/20 bg-card hover:shadow-xs',
                      mode === 'mock' && 'border-teal bg-teal-tint/30 ring-1 ring-teal/50'
                    )}
                    data-testid="env-mode-mock"
                  >
                    <div>
                      <div className="mb-2.5 flex h-9 w-9 items-center justify-center rounded-lg bg-teal-tint/50 text-teal transition-transform group-hover:scale-105">
                        <Bot className="h-4.5 w-4.5" />
                      </div>
                      <div className="font-semibold text-sm text-foreground">
                        {t('projectEnvs.mockModeTitle')}
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground leading-relaxed line-clamp-3">
                        {t('projectEnvs.mockModeDesc')}
                      </p>
                    </div>
                  </button>

                  <button
                    type="button"
                    onClick={() => setImportActive(true)}
                    className="group relative flex flex-col justify-between rounded-xl border border-border/80 p-4 text-left transition-all cursor-pointer hover:border-warn/60 hover:bg-muted/20 bg-card hover:shadow-xs"
                    data-testid="env-mode-import"
                  >
                    <div>
                      <div className="mb-2.5 flex items-center justify-between">
                        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-warn-tint/50 text-warn transition-transform group-hover:scale-105">
                          <FileText className="h-4.5 w-4.5" />
                        </div>
                      </div>
                      <div className="font-semibold text-sm text-foreground">
                        {t('projectEnvs.prdImport.cardTitle')}
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground leading-relaxed line-clamp-3">
                        {t('projectEnvs.prdImport.cardDesc')}
                      </p>
                    </div>
                  </button>
                </div>
              </div>
            )}

            {step === 2 && mode === 'real' && (
              <div className="space-y-4 py-2">
                <div className="space-y-1.5">
                  <Label htmlFor="env-name">{t('projectEnvs.nameLabel')} *</Label>
                  <Input
                    id="env-name"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder={t('projectEnvs.namePlaceholder')}
                    maxLength={100}
                  />
                </div>

                <div className="space-y-1.5">
                  <Label>{t('projectEnvs.periodStart')} / {t('projectEnvs.periodEnd')} *</Label>
                  <TimeRangeField
                    value={period}
                    onChange={setPeriod}
                    mode="real"
                    idPrefix="env-period"
                  />
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="env-background">
                      {t('projectEnvs.backgroundLabel')} *
                    </Label>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 gap-1 text-xs text-teal"
                      disabled={!background.trim() || polish.phase === 'loading'}
                      onClick={handlePolish}
                    >
                      {polish.phase === 'loading' ? (
                        <>
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          {t('projectEnvs.polishing')}
                        </>
                      ) : (
                        <>
                          <Sparkles className="h-3.5 w-3.5" />
                          {t('projectEnvs.polish')}
                        </>
                      )}
                    </Button>
                  </div>
                  <Textarea
                    id="env-background"
                    value={background}
                    onChange={(event) => {
                      setBackground(event.target.value)
                      setPolishAdopted(false)
                    }}
                    placeholder={t('projectEnvs.backgroundPlaceholder')}
                    rows={4}
                  />
                  {polish.phase === 'loading' && (
                    <div className="space-y-1.5">
                      <LlmProgressPanel
                        title={t('projectEnvs.polishing')}
                        metrics={polishProgress.metrics}
                        stage={polishProgress.stage ?? 'preparing'}
                        testId="polish-progress"
                        onStop={cancelPolish}
                        stopLabel={t('projectEnvs.polishCancel')}
                      />
                    </div>
                  )}
                  {polish.phase === 'preview' && (
                    <div className="space-y-2 rounded-md border p-2" data-testid="polish-preview">
                      <div className="grid gap-2 sm:grid-cols-2">
                        <div>
                          <p className="mb-1 text-xs font-medium text-muted-foreground">
                            {t('projectEnvs.polishOriginal')}
                          </p>
                          <p className="whitespace-pre-wrap break-all rounded bg-muted p-2 text-xs">
                            {background}
                          </p>
                        </div>
                        <div>
                          <p className="mb-1 text-xs font-medium text-teal">
                            {t('projectEnvs.polishPolished')}
                          </p>
                          <p className="whitespace-pre-wrap break-all rounded bg-teal-tint/50 p-2 text-xs">
                            {polish.polished}
                          </p>
                        </div>
                      </div>
                      <div className="flex gap-2">
                        <Button size="sm" onClick={adoptPolish}>
                          {t('projectEnvs.polishAdopt')}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setPolish({ phase: 'idle' })}
                        >
                          {t('projectEnvs.polishUndo')}
                        </Button>
                      </div>
                    </div>
                  )}
                  {polish.phase === 'error' && (
                    <div className="flex items-center gap-2 text-xs text-warn">
                      <span>{t('projectEnvs.polishFailed')}</span>
                      <Button variant="ghost" size="sm" className="h-6 text-xs" onClick={handlePolish}>
                        {t('projectEnvs.polishRetry')}
                      </Button>
                    </div>
                  )}
                  {polishAdopted && (
                    <Badge variant="outline" className="border-teal/50 text-teal">
                      <Sparkles className="h-3 w-3" />
                      {t('projectEnvs.aiPolished')}
                    </Badge>
                  )}
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="env-tech">
                    {t('projectEnvs.techBackgroundLabel')} *
                  </Label>
                  <Textarea
                    id="env-tech"
                    value={techBackground}
                    onChange={(event) => setTechBackground(event.target.value)}
                    placeholder={t('projectEnvs.techBackgroundPlaceholder')}
                    rows={3}
                  />
                </div>

                <details className="space-y-3">
                  <summary className="cursor-pointer text-xs text-muted-foreground">
                    {t('common.optional')}
                  </summary>
                  <div className="space-y-3 pt-2">
                    <div className="space-y-1.5">
                      <Label htmlFor="env-tuning">{t('projectEnvs.tuningLabel')}</Label>
                      <Textarea
                        id="env-tuning"
                        value={tuning}
                        onChange={(event) => setTuning(event.target.value)}
                        placeholder={t('projectEnvs.tuningPlaceholder')}
                        rows={2}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="env-problems">{t('projectEnvs.problemsLabel')}</Label>
                      <Textarea
                        id="env-problems"
                        value={problems}
                        onChange={(event) => setProblems(event.target.value)}
                        placeholder={t('projectEnvs.problemsPlaceholder')}
                        rows={2}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="env-role">{t('projectEnvs.myRoleLabel')}</Label>
                      <Textarea
                        id="env-role"
                        value={myRole}
                        onChange={(event) => setMyRole(event.target.value)}
                        placeholder={t('projectEnvs.myRolePlaceholder')}
                        rows={2}
                      />
                    </div>
                  </div>
                </details>

                <div className="flex justify-end gap-2 border-t pt-3">
                  <Button variant="outline" onClick={() => setStep(1)}>
                    {t('common.back')}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={realBlocked}
                    onClick={submitRealCreation}
                    data-testid="env-create-defer-submit"
                  >
                    {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                    {t('projectEnvs.generateMaterials')}
                  </Button>
                  <Button disabled={realBlocked} onClick={submitReal} data-testid="env-create-submit">
                    {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                    {t('projectEnvs.createAndVerify')}
                  </Button>
                </div>
              </div>
            )}

            {step === 2 && mode === 'mock' && (
              <div className="space-y-4 py-2">
                <div className="space-y-1.5">
                  <Label htmlFor="env-mock-industry">
                    {t('projectEnvs.mockIndustryLabel')}
                  </Label>
                  <IndustryCombobox
                    id="env-mock-industry"
                    value={industry}
                    onChange={setIndustry}
                  />
                  {/* 池内行业：hint+画像就地展示（所见即所注入）；池外自定义行业回落静态 helper */}
                  <IndustryContextCard industry={industry} />
                  {INDUSTRY_POOL_NAMES.has(industry) === false && (
                    <p className="text-xs text-muted-foreground">
                      {t('projectEnvs.mockIndustryHelper')}
                    </p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="env-mock-name">{t('projectEnvs.mockNameLabel')}</Label>
                  <Input
                    id="env-mock-name"
                    value={mockName}
                    onChange={(event) => setMockName(event.target.value)}
                    placeholder={t('projectEnvs.mockNamePlaceholder')}
                    maxLength={100}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>{t('projectEnvs.mockKeywordsLabel')} *</Label>
                  <KeywordInput keywords={keywords} onChange={handleKeywordsChange} />
                  <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                    <span>{t('projectEnvs.mockExampleLabel')}</span>
                    {[
                      t('projectEnvs.mockExample1'),
                      t('projectEnvs.mockExample2'),
                      t('projectEnvs.mockExample3'),
                    ].map((example) => (
                      <button
                        key={example}
                        type="button"
                        className="rounded-full border px-2 py-0.5 hover:border-teal/60 hover:text-teal"
                        onClick={() =>
                          handleKeywordsChange(
                            example.split(/[,，、]/).map((item) => item.trim()).filter(Boolean)
                          )
                        }
                      >
                        <Plus className="mr-0.5 inline h-3 w-3" />
                        {example}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label>{t('projectEnvs.periodStart')} / {t('projectEnvs.periodEnd')}</Label>
                  <TimeRangeField
                    value={mockPeriod}
                    onChange={(next) => {
                      setMockPeriod(next)
                      setMockPeriodTouched(true)
                    }}
                    mode="mock"
                    idPrefix="env-mock-period"
                  />
                </div>
                <p className="rounded-md bg-muted p-2 text-xs text-muted-foreground">
                  {t('projectEnvs.mockCostHint')}
                </p>
                <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-3">
                  <Button variant="outline" onClick={() => setStep(1)}>
                    {t('common.back')}
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={mockBlocked}
                    onClick={submitMock}
                    data-testid="env-mock-submit"
                  >
                    {mockMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                    {t('projectEnvs.createAndVerify')}
                  </Button>
                  <Button
                    disabled={mockBlocked}
                    onClick={submitMockCreation}
                    data-testid="env-mock-materials-submit"
                  >
                    {mockMaterialsMutation.isPending && (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    )}
                    {t('projectEnvs.generateMaterials')}
                  </Button>
                </div>
              </div>
            )}

            {step === 3 && creationActive && envId && (
              <CreationModeStep
                envId={envId}
                onFinalized={() => setStep(lastStep)}
                onClose={() => onOpenChange(false)}
              />
            )}

            {step === 3 && !creationActive && mode === 'mock' && envId && (
              <MaterialSelectionStep
                envId={envId}
                keywords={keywords.length ? keywords : (reopenedEnv?.keywords ?? [])}
                tab={materialTab}
                selectedIds={selectedMaterialIds}
                selectedRouteId={selectedRouteId}
                onTabChange={setMaterialTab}
                onSelectedIdsChange={setSelectedMaterialIds}
                onSelectedRouteChange={setSelectedRouteId}
                onSubmitted={() => setStep(lastStep)}
                onBack={() => setStep(2)}
                onClose={() => onOpenChange(false)}
              />
            )}

            {step === lastStep && envId && (
              <div className="space-y-3 py-2">
                <p className="text-sm font-medium">{t('projectEnvs.verifyingTitle')}</p>
                <VerificationPanel envId={envId} onCancel={() => onOpenChange(false)} />
                <div className="flex justify-end border-t pt-3">
                  <Button variant="outline" onClick={() => onOpenChange(false)}>
                    {t('projectEnvs.backToList')}
                  </Button>
                </div>
              </div>
            )}
              </>
            )}
          </WizardContainer>
        </div>
      </DialogContent>
    </Dialog>
  )
}
