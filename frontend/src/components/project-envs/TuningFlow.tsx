'use client'

import { Fragment } from 'react'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import { cn } from '@/lib/utils'
import { ArrowDown, Check, ChevronDown, TrendingDown, TrendingUp } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import type { FlowStep, TrendChip } from '@/lib/utils/env-structure'
import { accentOf } from './env-accent'

export interface TuningFlowProps {
  steps: FlowStep[]
  accent: ReturnType<typeof accentOf>
  original: string
}

function OutcomeChip({ chip }: { chip: TrendChip }) {
  const Icon = chip.direction === 'up' ? TrendingUp : TrendingDown
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/50 bg-emerald-100/70 px-2.5 py-0.5 font-mono text-xs font-medium tabular-nums text-emerald-800 shadow-2xs dark:border-emerald-600/50 dark:bg-emerald-900/40 dark:text-emerald-200"
      title={chip.context}
    >
      <Icon className="size-3 shrink-0" aria-hidden />
      {chip.label && <span className="font-sans font-semibold text-foreground/80">{chip.label}</span>}
      <span className="text-muted-foreground line-through decoration-muted-foreground/60">{chip.from}</span>
      <span aria-hidden className="font-bold text-emerald-600 dark:text-emerald-400">→</span>
      <span className="font-semibold text-emerald-700 dark:text-emerald-300">{chip.to}</span>
    </span>
  )
}

export function TuningFlow({ steps, original }: TuningFlowProps) {
  const { t } = useTranslation()
  if (steps.length < 2) return null

  let actionNo = 0
  return (
    <section data-testid="env-detail-tuning-flow" className="space-y-2.5">
      <h4 className="text-xs font-medium text-muted-foreground">
        {t('projectEnvs.fieldTuning')}
      </h4>

      <div className="relative flex flex-col gap-3 w-full rounded-xl border border-teal-200/60 bg-teal-50/15 p-4 shadow-2xs dark:border-teal-900/40 dark:bg-teal-950/10 bg-[linear-gradient(to_right,rgba(13,148,136,0.06)_1px,transparent_1px),linear-gradient(to_bottom,rgba(13,148,136,0.06)_1px,transparent_1px)] bg-[size:16px_16px]">
        <div
          aria-hidden
          className="pointer-events-none absolute inset-y-6 left-1/2 -translate-x-1/2 border-l-2 border-dashed border-teal-400/50 dark:border-teal-500/40"
        />

        {steps.map((node, i) => {
          const isAction = node.kind === 'action'
          if (isAction) actionNo += 1
          const testid =
            node.kind === 'outcome'
              ? 'env-detail-tuning-outcome'
              : node.kind === 'lead'
                ? 'env-detail-tuning-lead'
                : `env-detail-step-${actionNo}`

          const stageNumber = isAction
            ? String(actionNo).padStart(2, '0')
            : node.kind === 'lead'
              ? '00'
              : null

          return (
            <Fragment key={i}>
              <div
                className={cn(
                  'relative z-10 flex w-full flex-col justify-between rounded-lg p-3.5 shadow-2xs transition-all',
                  node.kind === 'outcome'
                    ? 'border-2 border-emerald-400 bg-emerald-50/90 dark:border-emerald-700 dark:bg-emerald-950/90'
                    : node.kind === 'lead'
                      ? 'border-2 border-sky-300 bg-sky-50/90 dark:border-sky-800 dark:bg-sky-950/90'
                      : 'border-2 border-teal-300 bg-teal-50/80 dark:border-teal-800 dark:bg-teal-950/90'
                )}
                data-testid={testid}
              >
                <div>
                  <div className="flex items-center gap-2">
                    {node.kind === 'lead' && (
                      <span
                        className="flex size-6 shrink-0 -rotate-1 items-center justify-center rounded-md border border-sky-400/80 bg-sky-100/90 font-mono text-xs font-bold tabular-nums text-sky-900 shadow-2xs dark:border-sky-600 dark:bg-sky-900/60 dark:text-sky-100"
                        title="00 / Baseline"
                      >
                        00
                      </span>
                    )}
                    {isAction && (
                      <span
                        className={cn(
                          'flex size-6 shrink-0 items-center justify-center rounded-md border border-amber-300/90 bg-amber-100/95 font-mono text-xs font-bold tabular-nums text-amber-950 shadow-2xs dark:border-amber-600 dark:bg-amber-950/60 dark:text-amber-100',
                          actionNo % 2 === 1 ? 'rotate-1' : '-rotate-1'
                        )}
                      >
                        {stageNumber}
                      </span>
                    )}
                    {node.kind === 'outcome' && (
                      <span
                        aria-hidden
                        className="flex size-6 shrink-0 rotate-1 items-center justify-center rounded-md border border-emerald-400/80 bg-emerald-100/90 text-emerald-800 shadow-2xs dark:border-emerald-600 dark:bg-emerald-900/60 dark:text-emerald-100"
                      >
                        <Check className="size-3.5" strokeWidth={2.5} />
                      </span>
                    )}
                    <div className="min-w-0 flex-1">
                      {node.kind === 'outcome' ? (
                        <p className="text-xs font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-300">
                          {t('projectEnvs.detailOutcome')}
                        </p>
                      ) : (
                        node.title && (
                          <p
                            title={node.title}
                            className={cn(
                              'line-clamp-2 text-xs font-semibold leading-snug break-words',
                              node.kind === 'lead' ? 'text-sky-950 dark:text-sky-100' : 'text-teal-950 dark:text-teal-100'
                            )}
                          >
                            {node.title}
                          </p>
                        )
                      )}
                    </div>
                  </div>

                  {node.body && (
                    <p
                      title={node.body}
                      className="mt-2 text-xs leading-relaxed text-muted-foreground break-words"
                    >
                      {node.body}
                    </p>
                  )}
                </div>

                {node.kind === 'outcome' && !!node.metrics?.length && (
                  <div className="mt-3 flex flex-wrap gap-1.5 border-t border-emerald-300/40 pt-2 dark:border-emerald-700/40">
                    {node.metrics.slice(0, 3).map((chip, j) => (
                      <OutcomeChip key={j} chip={chip} />
                    ))}
                  </div>
                )}
              </div>

              {i < steps.length - 1 && (
                <div
                  className="relative z-10 flex shrink-0 items-center justify-center self-center rounded-full border border-teal-300/80 bg-teal-50 p-1 text-teal-600 shadow-2xs dark:border-teal-700 dark:bg-teal-950 dark:text-teal-300"
                  aria-hidden
                >
                  <ArrowDown className="size-3.5" />
                </div>
              )}
            </Fragment>
          )
        })}
      </div>

      <Collapsible className="group mt-2">
        <CollapsibleTrigger className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
          <ChevronDown
            className="h-3 w-3 transition-transform group-data-[state=open]:rotate-180"
            aria-hidden
          />
          {t('projectEnvs.detailOriginalText')}
        </CollapsibleTrigger>
        <CollapsibleContent>
          <p className="mt-1 text-xs leading-relaxed whitespace-pre-wrap break-words text-muted-foreground">
            {original}
          </p>
        </CollapsibleContent>
      </Collapsible>
    </section>
  )
}
