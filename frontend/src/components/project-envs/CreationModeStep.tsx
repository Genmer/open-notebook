'use client'

import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import { Check, ChevronRight, Info, Loader2, PenLine } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  useFinalizeCreation,
  useProjectEnvCreation,
} from '@/lib/hooks/use-project-envs'
import {
  CREATION_STAGES,
  type ProjectEnvCreationStage,
} from '@/lib/types/api'
import { creationErrorInfo, creationErrorKey } from './creation-error'
import { CreationBoxEditor } from './CreationBoxEditor'
import { CreationDualGenericBoxEditor } from './CreationDualGenericBoxEditor'
import { TechCardsSelector } from './TechCardsSelector'

interface CreationModeStepProps {
  envId: string
  // 收口后由向导切进既有验证轮询步
  onFinalized: () => void
  onClose: () => void
}

// 五框固定标题 key（顺序即 CREATION_STAGES 顺序）
const STAGE_TITLE_KEYS: Record<ProjectEnvCreationStage, string> = {
  background: 'projectEnvs.creation.boxBackground',
  tech_stack: 'projectEnvs.creation.boxTechStack',
  tuning_process: 'projectEnvs.creation.boxTuning',
  problems_solutions: 'projectEnvs.creation.boxProblems',
  generic_paragraph: 'projectEnvs.creation.boxGeneric',
}

const SUMMARY_LIMIT = 120

function snippetOf(text: string | undefined): string {
  const plain = (text ?? '').trim()
  return plain.length > SUMMARY_LIMIT ? `${plain.slice(0, SUMMARY_LIMIT)}…` : plain
}

// 创造模式五框容器：逐框生成/编辑/保存（服务端逐框持久化、断点续作），
// 五框全确认出最终确认页，收口进既有验证管线。
export function CreationModeStep({ envId, onFinalized, onClose }: CreationModeStepProps) {
  const { t } = useTranslation()
  const { data, isLoading } = useProjectEnvCreation(envId)
  const [revisitStage, setRevisitStage] = useState<ProjectEnvCreationStage | null>(null)
  const [myRole, setMyRole] = useState<string | null>(null)
  const [finalizeError, setFinalizeError] = useState<unknown>(null)
  const finalizeMutation = useFinalizeCreation()

  if (isLoading || !data) {
    return (
      <div className="flex items-center justify-center py-10 text-muted-foreground">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        {t('common.loading')}
      </div>
    )
  }

  const boxes = data.creation_draft?.boxes ?? {}
  const runningStages = data.running_stages ?? []
  const confirmed = (stage: ProjectEnvCreationStage) =>
    Boolean(boxes[stage]?.confirmed_at)
  const firstUnconfirmed =
    CREATION_STAGES.find((stage) => !confirmed(stage)) ?? null
  const allConfirmed = firstUnconfirmed === null
  // 当前编辑框：显式「返回修改」目标 > 第一个未确认框；全确认且无返回目标 → 最终确认页
  const activeStage = revisitStage ?? firstUnconfirmed
  const draftMyRole = data.creation_draft?.my_role ?? ''
  const myRoleValue = myRole ?? draftMyRole

  const boxSummary = (stage: ProjectEnvCreationStage): string => {
    const box = boxes[stage]
    if (stage === 'tech_stack') {
      const cards = box?.cards ?? []
      const selected = cards.filter((card) => card.selected !== false)
      return `${t('projectEnvs.creation.cardsSelectedCount', {
        count: selected.length,
      })} · ${snippetOf(box?.paragraph)}`
    }
    if (stage === 'generic_paragraph') {
      const bg = box?.generic_background?.trim()
      const cl = box?.generic_closing?.trim()
      if (bg && cl) {
        return `【${t('projectEnvs.dualGeneric.backgroundCardTitle')}】${snippetOf(bg)} · 【${t('projectEnvs.dualGeneric.closingCardTitle')}】${snippetOf(cl)}`
      }
      return snippetOf(box?.text)
    }
    return snippetOf(box?.text)
  }


  const handleFinalize = () => {
    setFinalizeError(null)
    finalizeMutation.mutate(
      { envId, myRole: myRoleValue },
      {
        onSuccess: () => onFinalized(),
        onError: (error) => setFinalizeError(error),
      }
    )
  }

  const stageRow = (stage: ProjectEnvCreationStage, index: number) => {
    const isConfirmed = confirmed(stage)
    const isActive = stage === activeStage
    const isRunning = runningStages.includes(stage)
    const title = t(STAGE_TITLE_KEYS[stage])
    const savedToken = boxes[stage]?.confirmed_at ?? 'draft'

    return (
      <div
        key={stage}
        data-testid={`creation-box-${stage}`}
        className={cn(
          'rounded-lg border transition-colors',
          isActive
            ? 'border-teal/50 bg-teal-tint/20'
            : isConfirmed
              ? 'border-fern/30 bg-card'
              : 'border-border bg-card'
        )}
      >
        <div className="flex items-center gap-2 border-b border-border/60 p-2.5">
          <span
            aria-hidden
            className={cn(
              'flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold',
              isConfirmed
                ? 'bg-fern text-white'
                : isActive
                  ? 'bg-teal text-white'
                  : 'bg-muted text-muted-foreground'
            )}
          >
            {isConfirmed ? <Check className="size-3 stroke-[3]" /> : index + 1}
          </span>
          <span className="min-w-0 flex-1 truncate text-sm font-medium">{title}</span>
          {/* 后台生成在途小转圈（切框/关向导后续跑的素材框） */}
          {isRunning && (
            <Loader2
              className="h-3.5 w-3.5 shrink-0 animate-spin text-teal"
              data-testid={`creation-box-running-${stage}`}
              aria-label={t('projectEnvs.creation.generating')}
            />
          )}
          {isConfirmed && (
            <Badge variant="outline" className="border-fern/50 text-fern">
              {t('projectEnvs.creation.confirmedBadge')}
            </Badge>
          )}
          {isConfirmed && !isActive && (
            <Button
              variant="ghost"
              size="sm"
              className="h-6 gap-1 text-xs"
              onClick={() => setRevisitStage(stage)}
              data-testid={`creation-revisit-${stage}`}
            >
              <PenLine className="h-3 w-3" />
              {t('projectEnvs.creation.revisit')}
            </Button>
          )}
          {!isConfirmed && !isActive && (
            <Button
              variant="ghost"
              size="sm"
              className="h-6 gap-1 text-xs text-muted-foreground"
              onClick={() => setRevisitStage(stage)}
              data-testid={`creation-jump-${stage}`}
            >
              <ChevronRight className="h-3 w-3" />
              {t('projectEnvs.creation.jumpTo')}
            </Button>
          )}
        </div>
        {isActive ? (
          <div className="p-3">
            {stage === 'tech_stack' ? (
              <TechCardsSelector
                key={`tech_stack-${savedToken}`}
                envId={envId}
                title={title}
                initialCards={boxes.tech_stack?.cards ?? []}
                initialParagraph={boxes.tech_stack?.paragraph ?? ''}
                initialPrompt={boxes.tech_stack?.prompt}
                initiallyRunning={runningStages.includes('tech_stack')}
                onSaved={() => setRevisitStage(null)}
              />
            ) : stage === 'generic_paragraph' ? (
              <CreationDualGenericBoxEditor
                key={`generic_paragraph-${savedToken}`}
                envId={envId}
                title={title}
                initialBackground={boxes.generic_paragraph?.generic_background ?? ''}
                initialClosing={boxes.generic_paragraph?.generic_closing ?? ''}
                initialText={boxes.generic_paragraph?.text ?? ''}
                initialPrompt={boxes.generic_paragraph?.prompt}
                initiallyRunning={runningStages.includes('generic_paragraph')}
                onSaved={() => setRevisitStage(null)}
              />
            ) : (
              <CreationBoxEditor
                key={`${stage}-${savedToken}`}
                envId={envId}
                stage={stage}
                title={title}
                initialText={boxes[stage]?.text}
                initialPrompt={boxes[stage]?.prompt}
                initialMyRole={stage === 'background' ? draftMyRole : ''}
                withMyRole={stage === 'background'}
                initiallyRunning={runningStages.includes(stage)}
                onSaved={() => setRevisitStage(null)}
              />
            )}
          </div>
        ) : (
          <p className="p-2.5 text-xs leading-relaxed text-muted-foreground">
            {isConfirmed ? boxSummary(stage) : t('projectEnvs.creation.waitingHint')}
          </p>
        )}
      </div>
    )
  }

  const showFinalPage = allConfirmed && revisitStage === null

  return (
    <div className="space-y-3 py-2" data-testid="creation-mode-step">
      <div>
        <p className="text-sm font-medium">{t('projectEnvs.creation.stepTitle')}</p>
        <p className="text-xs text-muted-foreground">
          {t('projectEnvs.creation.stepDesc')}
        </p>
      </div>

      {showFinalPage ? (
        <div className="space-y-3" data-testid="creation-final">
          <p className="text-sm font-medium">
            {t('projectEnvs.creation.finalTitle')}
          </p>
          <p className="text-xs text-muted-foreground">
            {t('projectEnvs.creation.finalDesc')}
          </p>
          <div className="space-y-2">
            {CREATION_STAGES.map((stage) => (
              <div
                key={stage}
                data-testid={`creation-summary-${stage}`}
                className="rounded-lg border bg-card p-2.5"
              >
                <p className="text-xs font-medium text-muted-foreground">
                  {t(STAGE_TITLE_KEYS[stage])}
                </p>
                <p className="mt-0.5 whitespace-pre-wrap text-xs leading-relaxed">
                  {boxSummary(stage)}
                </p>
              </div>
            ))}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="creation-final-my-role" className="text-xs font-medium">
              {t('projectEnvs.creation.myRoleLabel')}
            </Label>
            <Input
              id="creation-final-my-role"
              value={myRoleValue}
              onChange={(event) => setMyRole(event.target.value)}
              maxLength={4000}
              data-testid="creation-my-role"
            />
          </div>
          {finalizeError != null && (
            <div
              className="flex items-center gap-2 rounded-lg border border-warn/30 bg-warn-tint/50 px-3 py-2 text-xs text-warn"
              data-testid="creation-finalize-error"
            >
              <Info className="h-3.5 w-3.5 shrink-0" />
              <span>{t(creationErrorKey(creationErrorInfo(finalizeError).reason))}</span>
            </div>
          )}
          <div className="flex items-center justify-between border-t pt-3">
            <Button
              variant="ghost"
              size="sm"
              className="text-xs text-muted-foreground"
              onClick={() => setRevisitStage(CREATION_STAGES[0])}
            >
              <PenLine className="h-3.5 w-3.5" />
              {t('projectEnvs.creation.revisit')}
            </Button>
            <Button
              disabled={finalizeMutation.isPending}
              onClick={handleFinalize}
              data-testid="creation-finalize"
            >
              {finalizeMutation.isPending && (
                <Loader2 className="h-4 w-4 animate-spin" />
              )}
              {t('projectEnvs.creation.finalize')}
            </Button>
          </div>
        </div>
      ) : (
        CREATION_STAGES.map((stage, index) => stageRow(stage, index))
      )}

      <div className="flex justify-end border-t pt-3">
        <Button variant="outline" size="sm" onClick={onClose}>
          {t('projectEnvs.creation.backToList')}
        </Button>
      </div>
    </div>
  )
}
