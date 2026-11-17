'use client'

import { Trash2 } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { useTranslation } from '@/lib/hooks/use-translation'
import { ESSAY_INK_HEX } from '@/components/ruankao/essay/EssayAnnotatedText'

// 全字面量映射（未用键检测靠源码文本扫描，模板串会漏报）
const STYLE_COUNT_KEY: Record<string, string> = {
  wavy: 'ruankao.essay.read.annot.styleCount.wavy',
  straight: 'ruankao.essay.read.annot.styleCount.straight',
  mark: 'ruankao.essay.read.annot.styleCount.mark',
}

// 面板只消费这四个字段；读模式 SourceAnnotation 天然满足，写模式草稿批注映射后传入
export interface EssayPanelAnnotation {
  id: string
  quote: string | null
  color: string
  line_style: string
}

interface EssayAnnotationPanelProps<T extends EssayPanelAnnotation> {
  annotations: T[]
  /** 定位失败的批注 id 集合（渲染层重定位后的孤儿）。 */
  orphanIds: Set<string>
  /** 定位：滚动到批注 span 并闪一下。 */
  onLocate?: (annotation: T) => void
  onRemove?: (annotation: T) => void
  /** 仅作 data-mode 标注（读写复用同一面板）。 */
  mode?: 'read' | 'write'
}

/** 批注面板：样式计数 chips + 列表（定位 / 删除 / 孤儿标未定位）。 */
export function EssayAnnotationPanel<T extends EssayPanelAnnotation>({
  annotations,
  orphanIds,
  onLocate,
  onRemove,
  mode = 'read',
}: EssayAnnotationPanelProps<T>) {
  const { t } = useTranslation()
  if (!annotations.length) return null

  const byStyle = new Map<string, number>()
  for (const a of annotations) {
    byStyle.set(a.line_style, (byStyle.get(a.line_style) ?? 0) + 1)
  }

  return (
    <section
      className="rounded-lg border p-3"
      data-testid="ruankao-essay-annotation-panel"
      data-mode={mode}
    >
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        <span className="text-xs font-medium text-muted-foreground">
          {t('ruankao.essay.read.annot.panelTitle')}
        </span>
        {[...byStyle.entries()].map(([style, count]) => (
          <Badge key={style} variant="outline" className="text-xs">
            {t(STYLE_COUNT_KEY[style] ?? STYLE_COUNT_KEY.wavy, { count })}
          </Badge>
        ))}
      </div>
      <ul className="space-y-1">
        {annotations.map((annotation) => {
          const orphan = orphanIds.has(annotation.id)
          return (
            <li
              key={annotation.id}
              className="flex items-center gap-2 rounded px-1.5 py-1 text-xs hover:bg-muted/60"
              data-testid={`ruankao-essay-annotation-item-${annotation.id}`}
            >
              <span
                className="h-2.5 w-2.5 shrink-0 rounded-full"
                style={{ background: ESSAY_INK_HEX[annotation.color] }}
                aria-hidden
              />
              <button
                type="button"
                className="min-w-0 flex-1 truncate text-left"
                title={annotation.quote ?? ''}
                onClick={() => onLocate?.(annotation)}
                data-testid={`ruankao-essay-annotation-locate-${annotation.id}`}
              >
                {annotation.quote}
              </button>
              {orphan && (
                <span
                  className="shrink-0 text-warn"
                  data-testid={`ruankao-essay-annotation-orphan-${annotation.id}`}
                >
                  {t('ruankao.essay.read.annot.orphan')}
                </span>
              )}
              <button
                type="button"
                className="shrink-0 rounded p-1 text-muted-foreground hover:text-destructive"
                aria-label={t('ruankao.essay.read.annot.remove')}
                onClick={() => onRemove?.(annotation)}
                data-testid={`ruankao-essay-annotation-remove-${annotation.id}`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
