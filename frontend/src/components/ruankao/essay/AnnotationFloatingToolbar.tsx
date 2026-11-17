'use client'

import { Eraser } from 'lucide-react'

import { useTranslation } from '@/lib/hooks/use-translation'
import {
  ANNOTATION_COLORS,
  ANNOTATION_LINE_STYLES,
  type AnnotationColor,
  type AnnotationLineStyle,
} from '@/lib/api/source-annotations'
import { ESSAY_INK_HEX } from '@/components/ruankao/essay/EssayAnnotatedText'

// 线型展示名键（UI「直线」是 straight 的展示名）
const STYLE_LABEL_KEY: Record<AnnotationLineStyle, string> = {
  wavy: 'ruankao.essay.read.annot.styleWavy',
  straight: 'ruankao.essay.read.annot.styleStraight',
  mark: 'ruankao.essay.read.annot.styleMark',
}

export interface AnnotationToolbarSelection {
  /** 选区矩形（视口坐标），工具条定位用。 */
  rect: { top: number; left: number; width: number }
}

interface AnnotationFloatingToolbarProps {
  mode: 'read' | 'write'
  selection: AnnotationToolbarSelection
  onApply: (style: AnnotationLineStyle, color: AnnotationColor) => void
  /** 与选区重叠的既有批注 id 列表；非空时显示「清除」。 */
  overlaps: string[]
  onClear?: () => void
}

/** 划词浮工具：3 线型 × 5 色 + 重叠清除；读写两模式复用。 */
export function AnnotationFloatingToolbar({
  mode,
  selection,
  onApply,
  overlaps,
  onClear,
}: AnnotationFloatingToolbarProps) {
  const { t } = useTranslation()
  const top = Math.max(8, selection.rect.top - 44)
  const left = Math.max(8, selection.rect.left)

  return (
    <div
      className="fixed z-50 flex items-center gap-1 rounded-lg border bg-background px-1.5 py-1 shadow-lg"
      style={{ top, left }}
      data-testid="annotation-floating-toolbar"
      data-mode={mode}
      // 点工具条不丢选区（mouseup 冒泡会清空 selection）
      onMouseUp={(e) => e.stopPropagation()}
    >
      {ANNOTATION_LINE_STYLES.map((style) => (
        <div key={style} className="flex items-center gap-0.5 pr-1">
          {ANNOTATION_COLORS.map((color) => (
            <button
              key={style + color}
              type="button"
              className="h-5 w-5 rounded border border-border/60 transition-transform hover:scale-110"
              style={{
                background: `color-mix(in oklab, ${ESSAY_INK_HEX[color]} 55%, transparent)`,
                textDecorationLine:
                  style === 'wavy' || style === 'straight' ? 'underline' : undefined,
                textDecorationStyle: style === 'wavy' ? 'wavy' : undefined,
                textDecorationColor: style === 'mark' ? undefined : ESSAY_INK_HEX[color],
              }}
              title={`${t(STYLE_LABEL_KEY[style])} · ${color}`}
              aria-label={`${t(STYLE_LABEL_KEY[style])} ${color}`}
              data-style={style}
              data-color={color}
              data-testid={`annot-btn-${style}-${color}`}
              onClick={() => onApply(style, color)}
            />
          ))}
        </div>
      ))}
      {overlaps.length > 0 && onClear && (
        <button
          type="button"
          className="ml-1 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted"
          onClick={onClear}
          data-testid="annot-clear-btn"
        >
          <Eraser className="h-3.5 w-3.5" />
          {t('ruankao.essay.read.annot.clear')}
        </button>
      )}
    </div>
  )
}
