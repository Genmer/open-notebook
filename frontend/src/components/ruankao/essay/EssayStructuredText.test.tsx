import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EssayStructuredText } from './EssayStructuredText'
import { ruankaoEssayStructureApi } from '@/lib/api/ruankao-essay-structure'

// 组装 7 段结构论文 + 分段元数据（与后端引擎口径一致的合成样本）
const FILLER = '本文围绕系统项目管理与实践展开论述，覆盖关键要点。'
function para(n: number, prefix = ''): string {
  let b = prefix + FILLER
  while (b.length < n) b += FILLER
  return b.slice(0, n)
}
const PARAS = [
  ('【摘要】' + para(230) + '关键词：进度').slice(0, 250),
  para(420, '针对第一问，'),
  para(200, '关于第二问的实践，'),
  para(450, '首先，'),
  para(450, '其次，'),
  para(450, '最后，'),
  para(380, '综上所述，'),
]
const FULL_TEXT = PARAS.join('\n')

function sectionsFromParas() {
  let cursor = 0
  return PARAS.map((p, i) => {
    const start = cursor
    const end = start + Array.from(p).length
    cursor = end + 1 // 跳过 \n
    return {
      type: (
        ['abstract', 'background', 'q2', 'arg1', 'arg2', 'arg3', 'closing'] as const
      )[i],
      start_offset: start,
      end_offset: end,
      char_count: end - start,
      confidence: 1,
    }
  })
}

function structureResponse(overrides: Partial<object> = {}) {
  return {
    source_id: 'source:s1',
    analyzed: true,
    is_essay: true,
    overall_confidence: 0.9,
    sections: sectionsFromParas(),
    created: '2026-10-01T00:00:00',
    updated: '2026-10-01T00:00:00',
    ...overrides,
  }
}

function renderStructured(sourceId = 'source:s1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <EssayStructuredText sourceId={sourceId} fullText={FULL_TEXT} />
    </QueryClientProvider>,
  )
}

const getMock = vi.spyOn(ruankaoEssayStructureApi, 'get')

describe('EssayStructuredText', () => {
  beforeEach(() => {
    getMock.mockReset()
  })

  it('有效结构 → 按分段卡渲染', async () => {
    getMock.mockResolvedValue(structureResponse())
    renderStructured()
    expect(await screen.findByTestId('ruankao-essay-structured')).toBeInTheDocument()
    expect(screen.getByTestId('essay-section-abstract')).toBeInTheDocument()
    expect(screen.getByTestId('essay-section-arg3')).toBeInTheDocument()
    expect(screen.getByTestId('essay-section-closing')).toBeInTheDocument()
    expect(screen.queryByTestId('ruankao-essay-read-text')).not.toBeInTheDocument()
  })

  it('分段卡按 data-essay-section 依序渲染（图例滚动依赖该属性）', async () => {
    getMock.mockResolvedValue(structureResponse())
    const { container } = renderStructured()
    await screen.findByTestId('essay-section-abstract')
    const cards = Array.from(
      container.querySelectorAll('[data-essay-section]'),
    ).map((el) => el.getAttribute('data-essay-section'))
    expect(cards).toEqual([
      'abstract',
      'background',
      'q2',
      'arg1',
      'arg2',
      'arg3',
      'closing',
    ])
  })

  it('查询 error → 回落纯文本整块', async () => {
    getMock.mockRejectedValue(new Error('boom'))
    renderStructured()
    await waitFor(() =>
      expect(screen.getByTestId('ruankao-essay-read-text')).toBeInTheDocument(),
    )
    expect(screen.queryByTestId('ruankao-essay-structured')).not.toBeInTheDocument()
  })

  it('analyzed:false / is_essay:false → 回落纯文本整块', async () => {
    getMock.mockResolvedValue(
      structureResponse({ analyzed: false, is_essay: false, sections: [] }),
    )
    renderStructured()
    await waitFor(() =>
      expect(screen.getByTestId('ruankao-essay-read-text')).toBeInTheDocument(),
    )
  })

  it('verify 校验失败（offset 与全文不符）→ 回落纯文本整块', async () => {
    const bad = structureResponse()
    bad.sections = bad.sections.map((s) => ({
      ...s,
      start_offset: s.start_offset + 3,
      end_offset: s.end_offset + 3,
    }))
    getMock.mockResolvedValue(bad)
    renderStructured()
    await waitFor(() =>
      expect(screen.getByTestId('ruankao-essay-read-text')).toBeInTheDocument(),
    )
    expect(screen.queryByTestId('ruankao-essay-structured')).not.toBeInTheDocument()
  })

  it('分段卡切片内容与全文一致（code point 口径）', async () => {
    getMock.mockResolvedValue(structureResponse())
    renderStructured()
    await screen.findByTestId('essay-section-abstract')
    const abstractCard = screen.getByTestId('essay-section-abstract')
    // 段正文 = 全文按 code point 切出的第一段（250 截断在组装前已发生）
    expect(abstractCard.textContent).toContain(PARAS[0])
    const arg1Card = screen.getByTestId('essay-section-arg1')
    expect(arg1Card.textContent).toContain(PARAS[3])
  })
})
