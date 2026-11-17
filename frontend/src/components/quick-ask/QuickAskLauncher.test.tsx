import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { QuickAskLauncher } from './QuickAskLauncher'

// jsdom 无 PointerEvent 构造器：fireEvent.pointer* 造出的是裸 Event（无坐
// 标）。用 MouseEvent 冒充 pointer 事件类型，pointerId 补在实例上。
function firePointer(
  el: Element,
  type: 'pointerdown' | 'pointermove' | 'pointerup' | 'pointercancel',
  { x, y, id = 1 }: { x: number; y: number; id?: number },
) {
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y })
  Object.defineProperty(ev, 'pointerId', { value: id })
  fireEvent(el, ev)
}

// jsdom 默认视口 1024x768；坐标断言依赖这两个值
const VW = 1024

function renderLauncher(onOpen = vi.fn()) {
  render(<QuickAskLauncher onOpen={onOpen} />)
  return screen.getByTestId('quick-ask-launcher') as HTMLButtonElement
}

function dragTo(
  el: HTMLButtonElement,
  from: { x: number; y: number },
  to: { x: number; y: number },
) {
  firePointer(el, 'pointerdown', from)
  firePointer(el, 'pointermove', to)
  firePointer(el, 'pointerup', to)
}

describe('QuickAskLauncher', () => {
  beforeEach(() => {
    localStorage.clear()
    expect(window.innerWidth).toBe(VW)
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('短按（click）打开面板', () => {
    const onOpen = vi.fn()
    const el = renderLauncher(onOpen)
    fireEvent.click(el)
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('短按 pointer 流程不误触多次开门', () => {
    const onOpen = vi.fn()
    const el = renderLauncher(onOpen)
    firePointer(el, 'pointerdown', { x: 900, y: 700 })
    firePointer(el, 'pointerup', { x: 900, y: 700 })
    fireEvent.click(el) // 浏览器在 pointerup 后补发的原生 click
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('位移超阈值立即转拖动并取消点击开门', () => {
    const onOpen = vi.fn()
    const el = renderLauncher(onOpen)
    firePointer(el, 'pointerdown', { x: 900, y: 700 })
    firePointer(el, 'pointermove', { x: 940, y: 700 })
    expect(el.dataset.dragging).toBe('true')
    firePointer(el, 'pointerup', { x: 940, y: 700 })
    fireEvent.click(el)
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('长按 300ms 进入拖动态', () => {
    vi.useFakeTimers()
    const onOpen = vi.fn()
    const el = renderLauncher(onOpen)
    firePointer(el, 'pointerdown', { x: 900, y: 700 })
    expect(el.dataset.dragging).toBeUndefined()
    act(() => {
      vi.advanceTimersByTime(300)
    })
    expect(el.dataset.dragging).toBe('true')
    firePointer(el, 'pointerup', { x: 900, y: 700 })
    fireEvent.click(el)
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('拖到左半屏松手吸附左缘并写入 LS', () => {
    const onOpen = vi.fn()
    const el = renderLauncher(onOpen)
    // jsdom 不做布局：rect 全 0 → offset = 按下点坐标
    dragTo(el, { x: 500, y: 300 }, { x: 200, y: 320 })
    fireEvent.click(el)
    expect(onOpen).not.toHaveBeenCalled()
    const saved = JSON.parse(
      localStorage.getItem('quickask:launcherPos') ?? '{}',
    ) as { x: number; y: number }
    expect(saved.x).toBe(8) // 吸附左缘
    expect(saved.y).toBeGreaterThanOrEqual(8)
    expect(saved.y).toBeLessThanOrEqual(768 - 8)
    expect(el.style.left).toBe(`${saved.x}px`)
    expect(el.style.top).toBe(`${saved.y}px`)
  })

  it('拖到右半屏松手吸附右缘', () => {
    const el = renderLauncher()
    // 按下点 300 → 卡片坐标 = 950-300 = 650（右半屏）
    dragTo(el, { x: 300, y: 300 }, { x: 950, y: 320 })
    const saved = JSON.parse(
      localStorage.getItem('quickask:launcherPos') ?? '{}',
    ) as { x: number; y: number }
    expect(saved.x).toBe(VW - 8) // offsetWidth=0 → 右缘=1016
  })

  it('拖动中 touch-action/user-select 生效', () => {
    const el = renderLauncher()
    firePointer(el, 'pointerdown', { x: 500, y: 300 })
    firePointer(el, 'pointermove', { x: 300, y: 300 })
    expect(el.className).toContain('touch-none')
    expect(el.className).toContain('select-none')
    firePointer(el, 'pointerup', { x: 300, y: 300 })
    expect(el.className).not.toContain('touch-none')
  })

  it('重挂载从 LS 恢复位置', () => {
    localStorage.setItem(
      'quickask:launcherPos',
      JSON.stringify({ x: 300, y: 400 }),
    )
    const el = renderLauncher()
    expect(el.style.left).toBe('300px')
    expect(el.style.top).toBe('400px')
  })

  it('LS 损坏回落右下默认', () => {
    localStorage.setItem('quickask:launcherPos', '{"x":"bad"')
    const el = renderLauncher()
    expect(el.style.left).toBe('')
    expect(el.style.right).toBe('1.5rem')
    expect(el.style.bottom).toBe('1.5rem')
  })

  it('LS 越界回落右下默认', () => {
    localStorage.setItem(
      'quickask:launcherPos',
      JSON.stringify({ x: 5000, y: 10 }),
    )
    const el = renderLauncher()
    expect(el.style.left).toBe('')
    expect(el.style.right).toBe('1.5rem')
  })

  it('resize 只夹紧内存坐标不写 LS', () => {
    localStorage.setItem(
      'quickask:launcherPos',
      JSON.stringify({ x: 1000, y: 700 }),
    )
    const el = renderLauncher()
    expect(el.style.left).toBe('1000px')
    fireEvent(window, new Event('resize'))
    expect(el.style.left).toBe('1000px') // 1024 视口内无需变化
    // 未拖动过：resize 不产生新写入
    expect(localStorage.getItem('quickask:launcherPos')).toBe(
      JSON.stringify({ x: 1000, y: 700 }),
    )
  })
})
