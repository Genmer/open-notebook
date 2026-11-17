'use client'

import { AlertTriangle, Check } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import type { ProblemPair } from '@/lib/utils/env-structure'
import { accentOf } from './env-accent'

export interface ProblemSolutionCardsProps {
  pairs: ProblemPair[]
  intro: string
  accent: ReturnType<typeof accentOf>
}

// 双色配对咬合卡片：问题侧蓝色徽标，对策侧绿色徽标。
export function ProblemSolutionCards({ pairs, intro, accent }: ProblemSolutionCardsProps) {
  const { t } = useTranslation()
  if (pairs.length < 1) return null

  return (
    <section data-testid="env-detail-pairs" className="space-y-2">
      <h4 className="text-xs font-medium text-muted-foreground">
        {t('projectEnvs.fieldProblems')}
      </h4>
      {intro && (
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{intro}</p>
      )}
      <ul className="mt-2 space-y-3">
        {pairs.map((pair, i) => (
          <li
            key={i}
            className="relative overflow-hidden rounded-xl border bg-card/60 p-3 shadow-2xs"
            data-testid={`env-detail-pair-${i}`}
          >
            <span
              aria-hidden
              className="env-accent-ribbon absolute inset-y-0 left-0 w-[3px]"
              style={{ backgroundImage: accent.ribbon }}
            />
            {pair.solution ? (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 items-stretch pl-1">
                {/* 挑战/问题卡片（蓝色徽标 Challenge/Q） */}
                <div
                  className="flex flex-col justify-between rounded-lg border border-blue-500/30 bg-blue-500/5 p-3.5 dark:border-blue-500/20 dark:bg-blue-950/20"
                  data-testid={`env-detail-pair-problem-${i}`}
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-500/30 bg-blue-500/10 px-2.5 py-0.5 text-xs font-semibold text-blue-600 dark:text-blue-400">
                        <AlertTriangle className="size-3.5" aria-hidden />
                        <span>Challenge / Q{i + 1}</span>
                      </span>
                      <span className="text-[11px] font-medium text-blue-600/70 dark:text-blue-400/70">
                        {t('projectEnvs.detailProblem')}
                      </span>
                    </div>
                    <p className="mt-2.5 text-sm leading-relaxed whitespace-pre-wrap break-words text-foreground">
                      {pair.problem}
                    </p>
                  </div>
                </div>

                {/* 架构方案/对策卡片（青色/绿色徽标 Solution/A） */}
                <div
                  className="flex flex-col justify-between rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3.5 dark:border-emerald-500/20 dark:bg-emerald-950/20"
                  data-testid={`env-detail-pair-solution-${i}`}
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-xs font-semibold text-emerald-600 dark:text-emerald-400">
                        <Check className="size-3.5" aria-hidden />
                        <span>Solution / A{i + 1}</span>
                      </span>
                      <span className="text-[11px] font-medium text-emerald-600/80 dark:text-emerald-400/80">
                        {t('projectEnvs.detailSolution')}
                      </span>
                    </div>
                    <p className="mt-2.5 text-sm leading-relaxed whitespace-pre-wrap break-words text-foreground">
                      {pair.solution}
                    </p>
                  </div>
                </div>
              </div>
            ) : (
              <div
                className="rounded-lg border px-3 py-2 text-sm leading-relaxed whitespace-pre-wrap break-words text-foreground pl-2"
                data-testid={`env-detail-pair-problem-${i}`}
              >
                {pair.problem}
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
