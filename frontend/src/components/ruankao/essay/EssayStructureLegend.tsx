'use client'

import { useTranslation } from '@/lib/hooks/use-translation'
import type { RuankaoEssaySection } from '@/lib/api/ruankao-essay-structure'
import { essaySectionNameKey } from '@/components/ruankao/essay/EssaySectionCard'

// 图例 chips：点击滚动到对应分段卡并闪一下（essay-flash 动画）
export function EssayStructureLegend({ sections }: { sections: RuankaoEssaySection[] }) {
  const { t } = useTranslation()
  if (!sections.length) return null

  const scrollTo = (type: string) => {
    const el = document.querySelector<HTMLElement>(`[data-essay-section="${type}"]`)
    if (!el) return
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    el.classList.remove('essay-flash')
    // 重排后重挂类名，连续点击同一段也能重放动画
    void el.offsetWidth
    el.classList.add('essay-flash')
  }

  return (
    <div
      className="flex flex-wrap items-center gap-1.5"
      data-testid="ruankao-essay-legend"
    >
      {sections.map((section) => (
        <button
          key={section.type}
          type="button"
          className={`essay-section-card essay-sec-${section.type} inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs transition-colors`}
          onClick={() => scrollTo(section.type)}
          data-testid={`ruankao-essay-legend-${section.type}`}
        >
          <span
            className="h-2 w-2 rounded-full"
            style={{ background: 'var(--sec)' }}
            aria-hidden
          />
          {t(essaySectionNameKey(section.type))}
        </button>
      ))}
    </div>
  )
}
