'use client'

import { useEffect, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Progress } from '@/components/ui/progress'
import { Textarea } from '@/components/ui/textarea'
import { ConfirmDialog } from '@/components/common/ConfirmDialog'
import { SuggestRewritePanel } from '@/components/project-envs/SuggestRewritePanel'
import { cn } from '@/lib/utils'
import { Check, ChevronDown, Loader2, RefreshCw, X, AlertTriangle, ShieldCheck, Sparkles } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { formatStreamElapsed } from '@/lib/ruankao/stream-metrics'
import {
  useDismissClaim,
  useProjectEnv,
  useProjectEnvVerification,
  useReverifyProjectEnv,
  useRewriteClaim,
  useSuggestClaimRewrite,
} from '@/lib/hooks/use-project-envs'
import { tasksApi } from '@/lib/api/tasks'
import type {
  ProjectEnvClaimPoint,
  ProjectEnvClaimRound,
  ProjectEnvLane,
  ProjectEnvLanes,
} from '@/lib/types/api'

const LANES: ProjectEnvLane[] = ['A', 'B', 'C']

// Static literals so the locale unused-key scanner sees the references.
const LANE_LABEL_KEYS: Record<ProjectEnvLane, string> = {
  A: 'projectEnvs.laneA',
  B: 'projectEnvs.laneB',
  C: 'projectEnvs.laneC',
}

// Lane semantics (verify_a/b/c.jinja): A=KB-evidence fact check, B=GA-vs-window
// time check, C=logic-coherence check. Static table for the scanner.
const LANE_HINT_KEYS: Record<ProjectEnvLane, string> = {
  A: 'projectEnvs.laneAHint',
  B: 'projectEnvs.laneBHint',
  C: 'projectEnvs.laneCHint',
}

// 验证历史 action/verdict 是后端枚举原值，直接渲染会中英混杂；映射为 locale
// 文案，未知值回退原串。error/off_table 复用 reason 语义键。
const VERIFY_ACTION_KEYS: Record<string, string> = {
  verify: 'projectEnvs.historyVerify',
  correct: 'projectEnvs.historyCorrect',
}
const VERDICT_KEYS: Record<string, string> = {
  pass: 'projectEnvs.historyPass',
  fail: 'projectEnvs.historyFail',
  corrected: 'projectEnvs.historyCorrected',
}

function historyActionLabel(action: string, t: (k: string) => string): string {
  const key = VERIFY_ACTION_KEYS[action]
  return key ? t(key) : action
}

function historyVerdictLabel(verdict: string, t: (k: string) => string): string {
  if (verdict === 'off_table') return t('projectEnvs.reasonOffTable')
  if (verdict === 'error') return t('projectEnvs.reasonLlmError')
  const key = VERDICT_KEYS[verdict]
  return key ? t(key) : verdict
}

function fieldLabel(field: string, t: (k: string) => string): string {
  switch (field) {
    case 'background': return t('projectEnvs.fieldBackground')
    case 'tech_background': return t('projectEnvs.fieldTechBackground')
    case 'tuning_process': return t('projectEnvs.fieldTuning')
    case 'problems_solutions': return t('projectEnvs.fieldProblems')
    case 'my_role': return t('projectEnvs.fieldMyRole')
    case 'scale': return t('projectEnvs.fieldScale')
    default: return t('projectEnvs.fieldOther')
  }
}

function reasonLabel(reason: string | undefined, t: (k: string) => string): string | null {
  switch (reason) {
    case 'off_table': return t('projectEnvs.reasonOffTable')
    case 'exhausted': return t('projectEnvs.reasonExhausted')
    case 'cost_cap': return t('projectEnvs.reasonCostCap')
    case 'uncovered': return t('projectEnvs.reasonUncovered')
    case 'lanes_failed': return t('projectEnvs.reasonLanesFailed')
    case 'llm_error': return t('projectEnvs.reasonLlmError')
    default: return null
  }
}

function stageLabel(stage: string | undefined, t: (k: string) => string): string {
  switch (stage) {
    case 'preparing': return t('projectEnvs.stagePreparing')
    case 'drafting': return t('projectEnvs.stageDrafting')
    case 'extracting': return t('projectEnvs.stageExtracting')
    case 'verifying': return t('projectEnvs.stageVerifying')
    case 'converging': return t('projectEnvs.stageConverging')
    default: return t('projectEnvs.stageVerifying')
  }
}

// Stage → coarse phase for the expand → verify → converge stepper. Mock runs
// draft first; material runs enter phase 1 right away (nothing to expand).
function phaseIndex(stage: string | undefined): number {
  switch (stage) {
    case 'drafting':
      return 0
    case 'converging':
      return 2
    default:
      // preparing / extracting / verifying (and unknown) all sit in phase 1
      return 1
  }
}

// Static literals so the locale unused-key scanner sees the references.
const REAL_PHASE_KEYS = [
  'projectEnvs.phaseDraft',
  'projectEnvs.phaseVerify',
  'projectEnvs.phaseConverge',
] as const
// Mock runs verify with lanes B+C only (no KB evidence lane), so the middle
// phase reads "two-lane" there.
const MOCK_PHASE_KEYS = [
  'projectEnvs.phaseDraft',
  'projectEnvs.phaseVerifyMock',
  'projectEnvs.phaseConverge',
] as const

// 中段验证胶囊（三路/双路）的 hover 解释；静态字面量表供扫描器识别引用。
const PHASE_HINT_KEYS: Record<string, string> = {
  'projectEnvs.phaseVerify': 'projectEnvs.modeThreeLaneHint',
  'projectEnvs.phaseVerifyMock': 'projectEnvs.modeDualLaneHint',
}

function LaneBadge({ lane, result }: { lane: ProjectEnvLane; result?: ProjectEnvLanes[ProjectEnvLane] }) {
  const { t } = useTranslation()
  const name = t(LANE_LABEL_KEYS[lane])
  const hint = t(LANE_HINT_KEYS[lane])
  const verdict = result?.verdict
  const issues = result?.issues ?? []
  return (
    <Badge
      variant="outline"
      className={cn(
        'gap-1 text-[10px]',
        verdict === 'pass' && 'border-fern/50 text-fern',
        verdict === 'fail' && 'border-destructive/50 text-destructive',
        (verdict === 'error' || verdict === 'off_table') && 'border-warn/60 text-warn',
        !verdict && 'text-muted-foreground'
      )}
      // 通道语义恒挂 title；已有 issues 时附在其后（更具体的信息优先展示）
      title={issues.length ? `${issues.join('\n')}\n${hint}` : hint}
    >
      {verdict === 'pass' && <Check className="h-3 w-3" />}
      {verdict === 'fail' && <X className="h-3 w-3" />}
      {verdict === 'error' && <AlertTriangle className="h-3 w-3" />}
      {name}
    </Badge>
  )
}

function RoundsHistory({ rounds }: { rounds: ProjectEnvClaimRound[] }) {
  const { t } = useTranslation()
  if (!rounds.length) return null
  return (
    <Collapsible>
      <CollapsibleTrigger className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        <ChevronDown className="h-3 w-3" />
        {t('projectEnvs.roundsHistory', { count: rounds.length })}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ol className="mt-1.5 space-y-2 border-l pl-3">
          {rounds.map((round) => (
            <li key={round.round} className="text-xs text-muted-foreground space-y-1">
              <div className="flex items-center gap-1.5">
                <span className="font-mono font-medium">#{round.round}</span>{' '}
                <span>{historyActionLabel(round.action, t)}</span>
                <span>·</span>
                <span className={round.verdict === 'pass' ? 'text-fern font-medium' : 'text-destructive font-medium'}>
                  {historyVerdictLabel(round.verdict, t)}
                </span>
              </div>
              {/* 各通道裁决与错误明细 */}
              {round.lane_results && (
                <div className="space-y-0.5 pl-2 border-l border-muted">
                  {Object.entries(round.lane_results).map(([laneKey, laneRes]) => {
                    const lRes = laneRes as { verdict?: string; issues?: string[] }
                    if (!lRes || lRes.verdict === 'pass') return null
                    const issues = lRes.issues || []
                    const laneLabelKey = LANE_LABEL_KEYS[laneKey as ProjectEnvLane]
                    const laneName = laneLabelKey ? t(laneLabelKey) : laneKey
                    return (
                      <div key={laneKey} className="text-[11px] text-destructive/90 leading-tight">
                        <span className="font-medium">[{laneName}]</span>{' '}
                        {issues.length > 0 ? issues.join('；') : lRes.verdict}
                      </div>
                    )
                  })}
                </div>
              )}
              {round.corrected_text && (
                <p className="mt-0.5 whitespace-pre-wrap break-all rounded bg-muted px-2 py-1 text-[11px]">
                  {round.corrected_text}
                </p>
              )}
            </li>
          ))}
        </ol>
      </CollapsibleContent>
    </Collapsible>
  )
}

const REWRITE_MAX_CHARS = 4000

// Only lanes_failed/exhausted points carry the failed-lane opinions the
// suggestion endpoint needs; other manual reasons are rejected server-side.
function isSuggestible(point: ProjectEnvClaimPoint): boolean {
  return (
    point.state === 'manual_review' &&
    (point.manual_reason === 'lanes_failed' || point.manual_reason === 'exhausted')
  )
}

function PointCard({
  envId,
  point,
  pending,
  lanes,
}: {
  envId: string
  point: ProjectEnvClaimPoint
  pending: boolean
  lanes: ProjectEnvLane[]
}) {
  const { t } = useTranslation()
  const [rewriteOpen, setRewriteOpen] = useState(false)
  const [rewriteText, setRewriteText] = useState('')
  const [suggestOpen, setSuggestOpen] = useState(false)
  const [confirmDismiss, setConfirmDismiss] = useState(false)
  const rewriteInputRef = useRef<HTMLTextAreaElement>(null)
  const dismissMutation = useDismissClaim()
  const rewriteMutation = useRewriteClaim()
  const suggestMutation = useSuggestClaimRewrite()

  const state = point.state
  const isManual = state === 'manual_review'
  const correctionRound =
    pending && (point.rounds?.length ?? 0) > 0 ? point.rounds!.length : null

  const stateBadge = (() => {
    if (state === 'passed')
      return <Badge className="gap-1 bg-fern-tint text-fern border-fern/40 hover:bg-fern-tint">{t('projectEnvs.statePassed')}</Badge>
    if (state === 'manual_review')
      return <Badge className="gap-1 bg-warn-tint text-warn border-warn/40 hover:bg-warn-tint">{t('projectEnvs.stateManual')}</Badge>
    if (state === 'dismissed')
      return <Badge variant="outline" className="text-muted-foreground">{t('projectEnvs.stateDismissed')}</Badge>
    if (state === 'rewritten')
      return <Badge variant="outline" className="border-fern/40 text-fern">{t('projectEnvs.stateRewritten')}</Badge>
    if (state === 'exempt')
      return <Badge variant="outline" className="text-muted-foreground">{t('projectEnvs.stateExempt')}</Badge>
    if (state === 'error')
      return <Badge variant="destructive">{t('projectEnvs.stateError')}</Badge>
    if (correctionRound !== null)
      return <Badge variant="outline" className="border-gold/50 text-gold">{t('projectEnvs.stateCorrecting', { round: correctionRound })}</Badge>
    return (
      <Badge variant="outline" className="gap-1 border-teal/50 text-teal">
        <Loader2 className="h-3 w-3 animate-spin" />
        {t('projectEnvs.statePending')}
      </Badge>
    )
  })()

  const rewriteResult = rewriteMutation.data

  return (
    <div
      className={cn(
        'rounded-lg border bg-card p-3 space-y-2',
        isManual && 'border-warn/50'
      )}
      data-testid={`claim-point-${point.point_id}`}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 flex-1 whitespace-pre-wrap break-all text-sm">{point.quote}</p>
        {stateBadge}
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <Badge variant="secondary" className="text-[10px] font-normal">
          {fieldLabel(point.field, t)}
        </Badge>
        {lanes.map((lane) => (
          <LaneBadge key={lane} lane={lane} result={point.lanes?.[lane]} />
        ))}
        {state === 'manual_review' && point.manual_reason === 'uncovered' && (
          <span>({t('projectEnvs.stateUncovered')})</span>
        )}
        {(isManual || state === 'error') && reasonLabel(point.manual_reason, t) && (
          <span className="text-warn">{reasonLabel(point.manual_reason, t)}</span>
        )}
      </div>

      {/* 显式渲染未通过通道的具体问题原因，彻底告别 hover title 黑盒 */}
      {state !== 'passed' &&
        (() => {
          const failureEntries = lanes
            .map((lane) => {
              const res = point.lanes?.[lane]
              const issues = res?.issues ?? []
              return { lane, verdict: res?.verdict, issues }
            })
            // pass 通道即使带备注 issues 也不算失败，避免误染红色警示框
            .filter(
              (e) =>
                e.verdict === 'fail' ||
                e.verdict === 'error' ||
                (e.issues.length > 0 && e.verdict !== 'pass')
            )

          if (!failureEntries.length) return null

          return (
            <div
              className="rounded-md border border-destructive/25 bg-destructive/5 p-2 text-xs text-destructive space-y-1"
              data-testid={`point-issues-${point.point_id}`}
            >
              <div className="flex items-center gap-1 font-semibold text-destructive">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                <span>
                  {point.manual_reason === 'exhausted'
                    ? t('projectEnvs.exhaustedIssuesTitle')
                    : t('projectEnvs.failedIssuesTitle')}
                </span>
              </div>
              <ul className="space-y-0.5 pl-4 list-disc">
                {failureEntries.map(({ lane, verdict, issues }) => (
                  <li key={lane} className="leading-relaxed">
                    <span className="font-medium">[{t(LANE_LABEL_KEYS[lane])}]</span>{' '}
                    {issues.length > 0
                      ? issues.join('；')
                      : verdict === 'fail'
                      ? t('projectEnvs.historyFail')
                      : t('projectEnvs.stateError')}
                  </li>
                ))}
              </ul>
            </div>
          )
        })()}

      <RoundsHistory rounds={point.rounds ?? []} />

      {isManual && !pending && (
        <div className="space-y-2 border-t pt-2">
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={dismissMutation.isPending}
              onClick={() => setConfirmDismiss(true)}
            >
              {dismissMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t('projectEnvs.dismissAction')}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setRewriteOpen((open) => !open)
                // Prefill with the original paragraph: rewrites usually touch a
                // fact or two, not the whole paragraph.
                setRewriteText(point.quote.slice(0, REWRITE_MAX_CHARS))
              }}
            >
              {t('projectEnvs.rewriteAction')}
            </Button>
            {isSuggestible(point) && (
              <Button
                size="sm"
                variant="outline"
                disabled={suggestMutation.isPending}
                onClick={() => {
                  setSuggestOpen(true)
                  suggestMutation.mutate({ envId, pointId: point.point_id })
                }}
                data-testid={`claim-suggest-${point.point_id}`}
              >
                {suggestMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {!suggestMutation.isPending && <Sparkles className="h-3.5 w-3.5" />}
                {t('projectEnvs.suggestAction')}
              </Button>
            )}
          </div>
          {suggestOpen && (
            <SuggestRewritePanel
              original={point.quote}
              suggestion={suggestMutation.data?.suggestion}
              explanation={suggestMutation.data?.explanation}
              loading={suggestMutation.isPending}
              failed={suggestMutation.isError}
              onAdopt={() => {
                if (!suggestMutation.data) return
                setRewriteOpen(true)
                setRewriteText(
                  suggestMutation.data.suggestion.slice(0, REWRITE_MAX_CHARS)
                )
                setSuggestOpen(false)
                // The textarea mounts with the open toggle above.
                requestAnimationFrame(() => rewriteInputRef.current?.focus())
              }}
              onDiscard={() => {
                setSuggestOpen(false)
                suggestMutation.reset()
              }}
              onRetry={() => suggestMutation.mutate({ envId, pointId: point.point_id })}
            />
          )}
          {rewriteOpen && (
            <div className="space-y-1.5">
              <Textarea
                ref={rewriteInputRef}
                value={rewriteText}
                onChange={(event) =>
                  setRewriteText(event.target.value.slice(0, REWRITE_MAX_CHARS))
                }
                maxLength={REWRITE_MAX_CHARS}
                placeholder={t('projectEnvs.rewritePlaceholder')}
                rows={6}
                data-testid={`claim-rewrite-input-${point.point_id}`}
              />
              <div className="flex items-center justify-between">
                <span className="text-[10px] text-muted-foreground">
                  {t('projectEnvs.rewriteCount', { count: rewriteText.length })}
                </span>
                <div className="flex gap-2">
                  <Button size="sm" variant="ghost" onClick={() => setRewriteOpen(false)}>
                    {t('projectEnvs.rewriteCancel')}
                  </Button>
                  <Button
                    size="sm"
                    disabled={!rewriteText.trim() || rewriteMutation.isPending}
                    onClick={() =>
                      rewriteMutation.mutate(
                        { envId, pointId: point.point_id, data: { text: rewriteText.trim() } },
                        // Reset local result state per submit so a retry after
                        // failure doesn't keep showing the previous outcome.
                        { onSuccess: () => setRewriteText('') }
                      )
                    }
                  >
                    {rewriteMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    {t('projectEnvs.rewriteSubmit')}
                  </Button>
                </div>
              </div>
            </div>
          )}
          {rewriteMutation.isSuccess && rewriteResult && (
            <p
              className={cn(
                'text-xs',
                rewriteResult.passed ? 'text-fern' : 'text-destructive'
              )}
              data-testid={`claim-rewrite-result-${point.point_id}`}
            >
              {rewriteResult.passed
                ? t('projectEnvs.rewritePassed')
                : t('projectEnvs.rewriteFailed')}
              {!rewriteResult.passed &&
                lanes.map((lane) =>
                  rewriteResult.lanes?.[lane]?.issues?.length ? (
                    <span key={lane} className="block break-all">
                      {lane}: {rewriteResult.lanes![lane]!.issues!.join('; ')}
                    </span>
                  ) : null
                )}
            </p>
          )}
        </div>
      )}

      <ConfirmDialog
        open={confirmDismiss}
        onOpenChange={setConfirmDismiss}
        title={t('projectEnvs.dismissTitle')}
        description={t('projectEnvs.dismissDesc')}
        confirmText={t('projectEnvs.dismissAction')}
        confirmVariant="destructive"
        isLoading={dismissMutation.isPending}
        onConfirm={() =>
          dismissMutation.mutate(
            { envId, pointId: point.point_id },
            {
              // Optimistic rollback lives in the query invalidation; on error
              // the panel refetch keeps the server truth.
              onSettled: () => setConfirmDismiss(false),
            }
          )
        }
      />
    </div>
  )
}

interface VerificationPanelProps {
  envId: string
  onCancel?: () => void
}

export function VerificationPanel({ envId, onCancel }: VerificationPanelProps) {
  const { t } = useTranslation()
  const [confirmCancel, setConfirmCancel] = useState(false)
  const { data, isLoading, refetch } = useProjectEnvVerification(envId)
  const reverifyMutation = useReverifyProjectEnv()
  // Lane A never runs for mock envs (no KB evidence), so its badge and the
  // "three-lane" copy would only confuse there. Cached from the list/wizard.
  const { data: envRow } = useProjectEnv(envId)
  const isMock = envRow?.source_type === 'mock'
  const lanes: ProjectEnvLane[] = isMock ? ['B', 'C'] : LANES
  const phaseKeys = isMock ? MOCK_PHASE_KEYS : REAL_PHASE_KEYS

  // mock 草稿=worker job 已有进度，仅补本地 1Hz 秒表（复用 common.llmStream.elapsed
  // 键）；pending 起算、离开 pending 清零，与流式面板同一展示口径
  const pendingStartedRef = useRef<number | null>(null)
  const [elapsedMs, setElapsedMs] = useState(0)
  const isPendingData = data?.status === 'pending'
  useEffect(() => {
    if (!isPendingData) {
      pendingStartedRef.current = null
      setElapsedMs(0)
      return
    }
    if (pendingStartedRef.current == null) pendingStartedRef.current = Date.now()
    const id = setInterval(() => {
      if (pendingStartedRef.current != null) {
        setElapsedMs(Date.now() - pendingStartedRef.current)
      }
    }, 1000)
    return () => clearInterval(id)
  }, [isPendingData])

  if (isLoading || !data) {
    return (
      <div className="flex items-center justify-center py-10 text-muted-foreground">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        {t('common.loading')}
      </div>
    )
  }

  const pending = data.status === 'pending'
  const summary = data.summary ?? {}
  const degraded = data.degraded ?? {}
  const progress = data.progress

  const handleCancel = async () => {
    if (data.job?.id) {
      try {
        await tasksApi.cancel(data.job.id)
      } catch {
        // Job may already be gone; the panel converges via polling anyway.
      }
    }
    await refetch()
    onCancel?.()
  }

  return (
    <div className="space-y-4" data-testid="verification-panel">
      {pending && (
        <div className="space-y-2 rounded-lg border border-teal/40 bg-teal-tint/40 p-3">
          <ol className="flex items-center gap-1.5 text-xs">
            {phaseKeys.map((key, i) => {
              const current = phaseIndex(progress?.stage)
              const done = i < current
              const active = i === current
              return (
                <li key={key} className="flex items-center gap-1.5 min-w-0">
                  {i > 0 && <span className="text-muted-foreground/50">→</span>}
                  <span
                    data-testid={`verification-phase-${i}`}
                    title={PHASE_HINT_KEYS[key] ? t(PHASE_HINT_KEYS[key]) : undefined}
                    className={cn(
                      'flex items-center gap-1 truncate rounded-full border px-2 py-0.5',
                      active && 'border-teal/60 bg-teal/10 font-medium text-teal',
                      done && 'border-teal/30 text-teal/70',
                      !active && !done && 'border-border text-muted-foreground/60'
                    )}
                  >
                    {done && <Check className="h-3 w-3 shrink-0" />}
                    {t(key)}
                  </span>
                </li>
              )
            })}
          </ol>
          <div className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 text-teal">
              <Loader2 className="h-4 w-4 animate-spin" />
              {stageLabel(progress?.stage, t)}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              {progress?.percent ?? 0}%
              {' · '}
              {t('common.llmStream.elapsed', {
                value: formatStreamElapsed(elapsedMs),
              })}
            </span>
          </div>
          <Progress value={progress?.percent ?? 0} />
          {progress?.message && (
            <p className="text-xs text-muted-foreground" data-testid="verification-progress-message">
              {progress.message}
            </p>
          )}
        </div>
      )}

      {data.status === 'verified' && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-fern/40 bg-fern-tint/50 p-3 text-sm text-fern" data-testid="verification-verified-banner">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4" />
            {t('projectEnvs.verifiedBanner')}
          </div>
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs border-fern/60 text-fern hover:bg-fern-tint"
            disabled={reverifyMutation.isPending}
            onClick={() => reverifyMutation.mutate(envId)}
            data-testid="panel-reverify-button"
          >
            <RefreshCw className={cn('mr-1.5 h-3 w-3', reverifyMutation.isPending && 'animate-spin')} />
            {t('projectEnvs.reverifyEnv')}
          </Button>
        </div>
      )}
      {data.status === 'needs_review' && (
        <div
          className="flex items-center justify-between gap-2 rounded-lg border border-warn/40 bg-warn-tint/60 p-3 text-sm text-warn"
          data-testid="verification-review-banner"
          title={t('projectEnvs.claimsConcept')}
        >
          <div>
            {t('projectEnvs.needsReviewBanner', {
              count: summary.manual ?? 0,
            })}
          </div>
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs border-warn/60 text-warn hover:bg-warn-tint"
            disabled={reverifyMutation.isPending}
            onClick={() => reverifyMutation.mutate(envId)}
            data-testid="panel-reverify-button"
          >
            <RefreshCw className={cn('mr-1.5 h-3 w-3', reverifyMutation.isPending && 'animate-spin')} />
            {t('projectEnvs.reverifyEnv')}
          </Button>
        </div>
      )}
      {data.status === 'failed' && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive" data-testid="verification-failed-banner">
          <div>
            {t('projectEnvs.failedBanner')}
            {progress?.error && <p className="mt-1 text-xs break-all">{progress.error}</p>}
            {data.job?.error_message && (
              <p className="mt-1 text-xs break-all">{data.job.error_message}</p>
            )}
          </div>
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs border-destructive/60 text-destructive hover:bg-destructive/10"
            disabled={reverifyMutation.isPending}
            onClick={() => reverifyMutation.mutate(envId)}
            data-testid="panel-reverify-button"
          >
            <RefreshCw className={cn('mr-1.5 h-3 w-3', reverifyMutation.isPending && 'animate-spin')} />
            {t('projectEnvs.reverifyEnv')}
          </Button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span title={t('projectEnvs.claimsConcept')}>
          {t('projectEnvs.summaryLine', {
            passed: summary.passed ?? 0,
            total: summary.total ?? 0,
            manual: summary.manual ?? 0,
            uncovered: summary.uncovered ?? 0,
          })}
        </span>
        {!!degraded.kb_empty && (
          <Badge
            variant="outline"
            className="border-warn/60 text-warn"
            title={t('projectEnvs.degradedKbEmptyHint')}
          >
            {t('projectEnvs.degradedKbEmpty')}
          </Badge>
        )}
        {!!degraded.single_model && (
          <Badge
            variant="outline"
            className="border-warn/60 text-warn"
            title={t('projectEnvs.degradedSingleModelHint')}
          >
            {t('projectEnvs.degradedSingleModel')}
          </Badge>
        )}
      </div>

      <div className="space-y-2">
        {data.points.map((point) => (
          <PointCard
            key={point.point_id}
            envId={envId}
            point={point}
            pending={pending}
            lanes={lanes}
          />
        ))}
        {!data.points.length && !pending && (
          <p className="py-6 text-center text-sm text-muted-foreground">
            {t('common.noResults')}
          </p>
        )}
      </div>

      {pending && onCancel && (
        <div className="space-y-1 border-t pt-3">
          <Button variant="ghost" size="sm" onClick={() => setConfirmCancel(true)}>
            {t('projectEnvs.cancelVerify')}
          </Button>
          <p className="text-[11px] text-muted-foreground">
            {t('projectEnvs.cancelVerifyHint')}
          </p>
          <ConfirmDialog
            open={confirmCancel}
            onOpenChange={setConfirmCancel}
            title={t('projectEnvs.cancelVerifyTitle')}
            description={t('projectEnvs.cancelVerifyDesc')}
            confirmText={t('projectEnvs.cancelVerify')}
            confirmVariant="destructive"
            onConfirm={() => {
              setConfirmCancel(false)
              void handleCancel()
            }}
          />
        </div>
      )}
    </div>
  )
}
