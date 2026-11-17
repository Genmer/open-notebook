import { render, screen, cleanup } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { EssayStructureLegend } from './EssayStructureLegend'
import type { RuankaoEssaySection } from '@/lib/api/ruankao-essay-structure'

// jsdom 没有 scrollIntoView：替换成 spy 观察滚动目标
const scrollIntoView = vi.fn()

beforeEach(() => {
  Element.prototype.scrollIntoView = scrollIntoView
})

afterEach(() => {
  cleanup()
  scrollIntoView.mockClear()
  delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView
  // 防失败用例泄漏的分段卡污染后续用例
  document
    .querySelectorAll('[data-essay-section]')
    .forEach((el) => el.remove())
})

const SECTIONS: RuankaoEssaySection[] = [
  { type: 'abstract', start_offset: 0, end_offset: 10, char_count: 10, confidence: 1 },
  { type: 'arg1', start_offset: 11, end_offset: 20, char_count: 9, confidence: 1 },
]

// 分段卡目标：图例按 [data-essay-section] 定位滚动
function mountSectionTargets() {
  const host = document.createElement('div')
  for (const s of SECTIONS) {
    const el = document.createElement('section')
    el.setAttribute('data-essay-section', s.type)
    host.append(el)
  }
  document.body.append(host)
}

describe('EssayStructureLegend', () => {
  it('空分段不渲染图例', () => {
    const { container } = render(<EssayStructureLegend sections={[]} />)
    expect(screen.queryByTestId('ruankao-essay-legend')).not.toBeInTheDocument()
    expect(container.firstChild).toBeNull()
  })

  it('点击图例 chip 滚动到对应分段卡并闪一下', () => {
    mountSectionTargets()
    render(<EssayStructureLegend sections={SECTIONS} />)

    screen.getByTestId('ruankao-essay-legend-arg1').click()
    const arg1 = document.querySelector(
      '[data-essay-section="arg1"]',
    ) as HTMLElement
    expect(scrollIntoView).toHaveBeenCalledTimes(1)
    expect(scrollIntoView.mock.contexts[0]).toBe(arg1)
    expect(scrollIntoView.mock.calls[0][0]).toEqual({
      behavior: 'smooth',
      block: 'center',
    })
    expect(arg1.classList.contains('essay-flash')).toBe(true)
  })

  it('连续点击同一段重放动画（类名先移除再加回）', () => {
    mountSectionTargets()
    render(<EssayStructureLegend sections={SECTIONS} />)
    const arg1 = document.querySelector(
      '[data-essay-section="arg1"]',
    ) as HTMLElement

    screen.getByTestId('ruankao-essay-legend-arg1').click()
    expect(arg1.classList.contains('essay-flash')).toBe(true)
    screen.getByTestId('ruankao-essay-legend-arg1').click()
    // 重放不抛错且动画类仍在（remove + 强制重排 + add 的路径真实执行）
    expect(arg1.classList.contains('essay-flash')).toBe(true)
    expect(scrollIntoView).toHaveBeenCalledTimes(2)
  })

  it('目标段不存在时静默不滚动', () => {
    render(<EssayStructureLegend sections={SECTIONS} />) // 页面上没有分段卡
    screen.getByTestId('ruankao-essay-legend-abstract').click()
    expect(scrollIntoView).not.toHaveBeenCalled()
  })
})
