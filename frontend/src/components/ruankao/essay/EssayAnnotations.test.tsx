import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AnnotationFloatingToolbar } from './AnnotationFloatingToolbar'
import { EssayAnnotatedText, locateAnnotation } from './EssayAnnotatedText'
import { EssayAnnotationPanel } from './EssayAnnotationPanel'
import {
  useCreateEssayAnnotation,
  useEssayAnnotations,
  useRemoveEssayAnnotation,
} from '@/lib/hooks/use-essay-annotations'
import { sourceAnnotationsApi, type SourceAnnotation } from '@/lib/api/source-annotations'
import type { RuankaoEssaySection } from '@/lib/api/ruankao-essay-structure'

const createSpy = vi.spyOn(sourceAnnotationsApi, 'create')
const listSpy = vi.spyOn(sourceAnnotationsApi, 'list')
const removeSpy = vi.spyOn(sourceAnnotationsApi, 'remove')

function annotation(overrides: Partial<SourceAnnotation> = {}): SourceAnnotation {
  return {
    id: 'source_annotation:a1',
    source: 'source:s1',
    color: 'gold',
    line_style: 'wavy',
    body: null,
    display_position: null,
    quote: '丙丁',
    text_anchor: { quote: '丙丁', start_offset: 2, end_offset: 4 },
    pdf_anchor: null,
    page: null,
    start_offset: 2,
    created: '2026-10-01T00:00:00',
    updated: '2026-10-01T00:00:00',
    ...overrides,
  }
}

const SECTION: RuankaoEssaySection = {
  type: 'abstract',
  start_offset: 0,
  end_offset: 10,
  char_count: 10,
  confidence: 1,
}
const SECTION_TEXT = '甲乙丙丁戊己庚辛壬癸'

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

function withClient(children: React.ReactNode) {
  const client = makeClient()
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

function clientWrapper({ children }: { children: React.ReactNode }) {
  return withClient(children)
}

describe('AnnotationFloatingToolbar', () => {
  const selection = { rect: { top: 100, left: 100, width: 50 } }

  it('渲染 3 线型 × 5 色并回调所选组合', () => {
    const onApply = vi.fn()
    render(
      <AnnotationFloatingToolbar
        mode="read"
        selection={selection}
        onApply={onApply}
        overlaps={[]}
      />,
    )
    expect(screen.getAllByRole('button').length).toBe(15)
    screen.getByTestId('annot-btn-wavy-gold').click()
    screen.getByTestId('annot-btn-straight-fern').click()
    screen.getByTestId('annot-btn-mark-plum').click()
    expect(onApply).toHaveBeenNthCalledWith(1, 'wavy', 'gold')
    expect(onApply).toHaveBeenNthCalledWith(2, 'straight', 'fern')
    expect(onApply).toHaveBeenNthCalledWith(3, 'mark', 'plum')
  })

  it('无重叠不显示清除；有重叠显示并可回调', () => {
    const onClear = vi.fn()
    const { rerender } = render(
      <AnnotationFloatingToolbar
        mode="read"
        selection={selection}
        onApply={() => {}}
        overlaps={[]}
        onClear={onClear}
      />,
    )
    expect(screen.queryByTestId('annot-clear-btn')).not.toBeInTheDocument()
    rerender(
      <AnnotationFloatingToolbar
        mode="read"
        selection={selection}
        onApply={() => {}}
        overlaps={['source_annotation:a1']}
        onClear={onClear}
      />,
    )
    screen.getByTestId('annot-clear-btn').click()
    expect(onClear).toHaveBeenCalledOnce()
  })
})

describe('useCreateEssayAnnotation', () => {
  beforeEach(() => {
    createSpy.mockReset().mockResolvedValue(annotation())
  })

  it('create 参数含 text_anchor（code point offset）与合法枚举', async () => {
    const { result } = renderHook(() => useCreateEssayAnnotation('source:s1'), {
      wrapper: clientWrapper,
    })
    await act(async () => {
      result.current.mutate({
        color: 'gold',
        line_style: 'wavy',
        quote: '丙丁',
        start_offset: 2,
        end_offset: 4,
      })
    })
    expect(createSpy).toHaveBeenCalledWith({
      source_id: 'source:s1',
      color: 'gold',
      line_style: 'wavy',
      text_anchor: {
        quote: '丙丁',
        prefix: '',
        suffix: '',
        start_offset: 2,
        end_offset: 4,
      },
    })
  })

  it('quote 超 5000 字不发请求', async () => {
    const { result } = renderHook(() => useCreateEssayAnnotation('source:s1'), {
      wrapper: clientWrapper,
    })
    await act(async () => {
      result.current.mutate({
        color: 'gold',
        line_style: 'wavy',
        quote: '字'.repeat(5001),
        start_offset: 0,
        end_offset: 5001,
      })
    })
    expect(createSpy).not.toHaveBeenCalled()
  })

  it('useEssayAnnotations 走 list 全量', async () => {
    listSpy.mockReset().mockResolvedValue([annotation()])
    const { result } = renderHook(() => useEssayAnnotations('source:s1'), {
      wrapper: clientWrapper,
    })
    await waitFor(() => expect(result.current.data).toHaveLength(1))
    expect(listSpy).toHaveBeenCalledWith('source:s1')
  })
})

describe('EssayAnnotatedText 重定位', () => {
  it('锚点命中 → span 渲染在锚点处', () => {
    render(
      <EssayAnnotatedText
        section={SECTION}
        sectionText={SECTION_TEXT}
        annotations={[annotation()]}
      />,
    )
    const span = screen.getByTestId('essay-anno-span-source_annotation:a1')
    expect(span.textContent).toBe('丙丁')
  })

  it('锚点未命中但 quote 在段内 → 首次出现处重定位', () => {
    const misplaced = annotation({
      text_anchor: { quote: '戊己', start_offset: 99, end_offset: 101 },
    })
    const located = locateAnnotation(SECTION, SECTION_TEXT, misplaced)
    expect(located).not.toBeNull()
    expect(located?.startOffset).toBe(4)
    render(
      <EssayAnnotatedText
        section={SECTION}
        sectionText={SECTION_TEXT}
        annotations={[misplaced]}
      />,
    )
    expect(screen.getByTestId('essay-anno-span-source_annotation:a1').textContent).toBe(
      '戊己',
    )
  })

  it('quote 不在段内 → 不渲染 span（孤儿由面板标示）', () => {
    render(
      <EssayAnnotatedText
        section={SECTION}
        sectionText={SECTION_TEXT}
        annotations={[
          annotation({
            quote: '不存在的文本',
            text_anchor: { quote: '不存在的文本' },
          }),
        ]}
      />,
    )
    expect(screen.queryByTestId('essay-anno-span-source_annotation:a1')).toBeNull()
    expect(screen.getByTestId('essay-annotated-abstract').textContent).toBe(
      SECTION_TEXT,
    )
  })
})

describe('EssayAnnotationPanel', () => {
  it('样式计数 chips + 定位/删除回调 + 孤儿标未定位', () => {
    const onLocate = vi.fn()
    const onRemove = vi.fn()
    const wavy = annotation()
    const mark = annotation({
      id: 'source_annotation:a2',
      line_style: 'mark',
      color: 'clay',
      quote: '壬癸',
    })
    const orphan = annotation({ id: 'source_annotation:a3', quote: '不存在' })
    render(
      withClient(
        <EssayAnnotationPanel
          annotations={[wavy, mark, orphan]}
          orphanIds={new Set(['source_annotation:a3'])}
          onLocate={onLocate}
          onRemove={onRemove}
        />,
      ),
    )
    // 面板与 list 一致：三条都列出
    expect(
      screen.getByTestId('ruankao-essay-annotation-item-source_annotation:a1'),
    ).toBeInTheDocument()
    expect(
      screen.getByTestId('ruankao-essay-annotation-item-source_annotation:a2'),
    ).toBeInTheDocument()
    expect(
      screen.getByTestId('ruankao-essay-annotation-orphan-source_annotation:a3'),
    ).toBeInTheDocument()
    screen.getByTestId('ruankao-essay-annotation-locate-source_annotation:a2').click()
    expect(onLocate).toHaveBeenCalledWith(mark)
    screen.getByTestId('ruankao-essay-annotation-remove-source_annotation:a1').click()
    expect(onRemove).toHaveBeenCalledWith(wavy)
  })

  it('删除后高亮消失（list 失效重取）', async () => {
    removeSpy.mockReset().mockResolvedValue(undefined)
    listSpy.mockReset()
      .mockResolvedValueOnce([annotation()])
      .mockResolvedValueOnce([])
    const client = makeClient()
    const { result } = renderHook(
      () => ({
        list: useEssayAnnotations('source:s1'),
        remove: useRemoveEssayAnnotation('source:s1'),
      }),
      {
        wrapper: ({ children }: { children: React.ReactNode }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      },
    )
    await waitFor(() => expect(result.current.list.data).toHaveLength(1))
    await act(async () => {
      result.current.remove.mutate('source_annotation:a1')
    })
    expect(removeSpy).toHaveBeenCalledWith('source_annotation:a1')
    await waitFor(() => expect(result.current.list.data).toHaveLength(0))
  })
})
