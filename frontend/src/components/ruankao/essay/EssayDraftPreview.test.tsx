import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  EssayDraftPreview,
  locateDraftAnnotation,
} from '@/components/ruankao/essay/EssayDraftPreview'
import { EssayAnnotationPanel } from '@/components/ruankao/essay/EssayAnnotationPanel'
import {
  createDraftAnnotation,
  type DraftAnnotation,
} from '@/lib/ruankao/essay-drafts'

const ARG_TEXT =
  '论点一围绕进度失控展开论述。\n\n论点二围绕成本失控展开论述。\n\n论点三围绕范围蔓延展开论述。'

let seq = 0
function draftAnnot(overrides: Partial<DraftAnnotation> = {}): DraftAnnotation {
  seq += 1
  return {
    ...createDraftAnnotation('wavy', 'gold', '论点一', 'arguments', 0),
    id: `draft_annot:a${seq}`,
    ...overrides,
  }
}

describe('locateDraftAnnotation', () => {
  it('offset 命中（code point 口径，emoji 占 1 位）', () => {
    const text = '😀乙丙丁'
    expect(
      locateDraftAnnotation(text, draftAnnot({ quote: '丙丁', offset: 2 })),
    ).toEqual({ start: 2, end: 4 })
  })

  it('offset 未命中退回首次出现处', () => {
    expect(
      locateDraftAnnotation('甲乙甲乙', draftAnnot({ quote: '乙', offset: 99 })),
    ).toEqual({ start: 1, end: 2 })
  })

  it('quote 不在段内 → 孤儿', () => {
    expect(locateDraftAnnotation('甲乙', draftAnnot({ quote: '不存在', offset: 0 }))).toBeNull()
  })
})

describe('EssayDraftPreview', () => {
  it('非论点段整块渲染批注 span', () => {
    const annot = draftAnnot({ quote: '第一句', sectionKey: 'abstract', offset: 2 })
    render(
      <EssayDraftPreview
        sectionKey="abstract"
        text="摘要第一句。摘要第二句。"
        annotations={[annot]}
      />,
    )
    expect(screen.getByTestId(`essay-anno-span-${annot.id}`).textContent).toBe('第一句')
    expect(screen.getByTestId('essay-draft-preview-abstract').textContent).toBe(
      '摘要第一句。摘要第二句。',
    )
  })

  it('论点段按空行拆段并给色阶；批注跨段按整段 offset 裁剪渲染', () => {
    const first = draftAnnot({ quote: '论点一围绕', offset: 0 })
    const orphanFallback = draftAnnot({ quote: '范围蔓延', offset: 99, style: 'mark', color: 'clay' })
    render(
      <EssayDraftPreview
        sectionKey="arguments"
        text={ARG_TEXT}
        annotations={[first, orphanFallback]}
      />,
    )
    const paras = [
      screen.getByTestId('essay-draft-arg-0'),
      screen.getByTestId('essay-draft-arg-1'),
      screen.getByTestId('essay-draft-arg-2'),
    ]
    expect(paras.map((p) => p.textContent)).toEqual([
      '论点一围绕进度失控展开论述。',
      '论点二围绕成本失控展开论述。',
      '论点三围绕范围蔓延展开论述。',
    ])
    // 色阶三档互不相同（#d97706/#ea580c/#e11d48，具体值见组件常量）
    const borderColors = paras.map((p) => p.style.borderColor)
    expect(borderColors[0]).not.toBe('')
    expect(new Set(borderColors).size).toBe(3)
    expect(screen.getByTestId(`essay-anno-span-${first.id}`).textContent).toBe('论点一围绕')
    const spanInThird = screen.getByTestId(`essay-anno-span-${orphanFallback.id}`)
    expect(spanInThird.textContent).toBe('范围蔓延')
    expect(paras[2].contains(spanInThird)).toBe(true)
  })

  it('孤儿批注不渲染 span；空段整体不渲染', () => {
    const { container, rerender } = render(
      <EssayDraftPreview
        sectionKey="closing"
        text="结尾句。"
        annotations={[draftAnnot({ quote: '查无此句', sectionKey: 'closing', offset: 0 })]}
      />,
    )
    expect(container.querySelector('[data-testid^="essay-anno-span-"]')).toBeNull()

    rerender(<EssayDraftPreview sectionKey="closing" text="   " annotations={[]} />)
    expect(container.firstChild).toBeNull()
  })
})

describe('EssayAnnotationPanel write 模式', () => {
  it('映射草稿批注后复用面板（data-mode=write）', () => {
    const a = draftAnnot({ quote: '论点一围绕', offset: 0 })
    const mapped = [{ id: a.id, quote: a.quote, color: a.color, line_style: a.style }]
    render(
      <EssayAnnotationPanel
        mode="write"
        annotations={mapped}
        orphanIds={new Set()}
        onRemove={() => {}}
      />,
    )
    expect(screen.getByTestId('ruankao-essay-annotation-panel').dataset.mode).toBe('write')
    expect(
      screen.getByTestId(`ruankao-essay-annotation-item-${a.id}`).textContent,
    ).toContain('论点一围绕')
  })
})
