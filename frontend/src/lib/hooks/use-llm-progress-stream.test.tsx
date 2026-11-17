import { renderHook, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type { LlmStreamEvent } from '@/lib/api/sse'
import { LlmStreamEventError, LlmStreamHttpError } from '@/lib/api/sse'
import { useLlmProgressStream } from './use-llm-progress-stream'

// run(fn) 的 fn 形状：(onEvent, signal) => Promise<T>——测试里手动放事件，
// 模拟真实客户端「先放 complete 事件再 resolve」的时序。

type Emit = (event: LlmStreamEvent<unknown>) => void

function begin(overrides: Partial<Extract<LlmStreamEvent<unknown>, { type: 'begin' }>> = {}) {
  return {
    type: 'begin',
    action: 'generate',
    started_at_ms: Date.now(),
    replayed: false,
    tokens_so_far: 0,
    ...overrides,
  } as LlmStreamEvent<unknown>
}

describe('useLlmProgressStream', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('tracks the happy path: running → stage events → done with result', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    let settle!: (value: unknown) => void
    const fn = (onEvent: Emit) =>
      new Promise((resolve) => {
        settle = resolve
        onEvent(begin())
        onEvent({ type: 'stage', stage: 'waiting' })
        onEvent({ type: 'stage', stage: 'thinking' })
        onEvent({ type: 'delta', content: '第一' })
        onEvent({ type: 'stage', stage: 'generating' })
        onEvent({ type: 'delta', content: '段' })
        onEvent({ type: 'complete', result: { stage: 'done' } })
      })

    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(fn)
    })
    expect(result.current.status).toBe('running')
    // 最新事件获胜：thinking 已被 generating 覆盖
    expect(result.current.stage).toBe('generating')

    await act(async () => {
      settle(undefined)
      await promise
    })
    expect(result.current.status).toBe('done')
    expect(result.current.result).toEqual({ stage: 'done' })
    // 两个 delta：本连接 tokens=2
    expect(result.current.metrics.tokens).toBe(2)
    expect(result.current.metrics.chars).toBe(3)
    expect(result.current.metrics.tail).toBe('第一段')
  })

  it('ignores stage values outside the whitelist', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    let settle!: (value: unknown) => void
    const fn = (onEvent: Emit) =>
      new Promise((resolve) => {
        settle = resolve
        onEvent({ type: 'stage', stage: 'generating' })
        onEvent({ type: 'stage', stage: 'weird_stage' })
        onEvent({ type: 'complete', result: null })
      })

    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(fn)
    })
    expect(result.current.stage).toBe('generating')
    await act(async () => {
      settle(undefined)
      await promise
    })
  })

  it('tolerates generating→waiting fallback (tech_stack 双串行调用序列)', () => {
    const { result } = renderHook(() => useLlmProgressStream())
    let settle!: (value: unknown) => void
    const fn = (onEvent: Emit) =>
      new Promise((resolve) => {
        settle = resolve
        onEvent({ type: 'stage', stage: 'generating' })
        onEvent({ type: 'stage', stage: 'waiting' })
        onEvent({ type: 'stage', stage: 'generating' })
      })
    act(() => {
      result.current.run(fn)
    })
    expect(result.current.stage).toBe('generating')
    act(() => settle(undefined))
  })

  it('adds the attach baseline tokens to the display metrics', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    let settle!: (value: unknown) => void
    const fn = (onEvent: Emit) =>
      new Promise((resolve) => {
        settle = resolve
        // attach：tokens 以服务端已产出为基线，本连接 delta 续计在其上
        onEvent(begin({ replayed: true, tokens_so_far: 5 }))
        onEvent({ type: 'delta', content: '补' })
        onEvent({ type: 'delta', content: '发' })
        onEvent({ type: 'complete', result: null })
      })

    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(fn)
    })
    // 在途快照：本连接 delta 尚未入快照，先见基线
    expect(result.current.metrics.tokens).toBe(5)
    await act(async () => {
      settle(undefined)
      await promise
    })
    // 完成刷新后：展示口径 = 基线 5 + 本连接 2
    expect(result.current.metrics.tokens).toBe(7)
  })

  it('detaches on abort when detachOnAbort is set (素材类停止=转后台)', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    const fn = (_onEvent: Emit, signal: AbortSignal) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => {
          const error = new Error('aborted')
          error.name = 'AbortError'
          reject(error)
        })
      })

    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(fn, { detachOnAbort: true })
    })
    expect(result.current.status).toBe('running')
    await act(async () => {
      result.current.abort()
      await promise
    })
    expect(result.current.status).toBe('detached')
    expect(await promise).toBeNull()
    expect(result.current.errorReason).toBeNull()
  })

  it('reports an error when aborted without detachOnAbort (无状态流=取消)', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    const fn = (_onEvent: Emit, signal: AbortSignal) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => {
          const error = new Error('aborted')
          error.name = 'AbortError'
          reject(error)
        })
      })

    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(fn)
    })
    await act(async () => {
      result.current.abort()
      await promise
    })
    expect(result.current.status).toBe('error')
  })

  it('carries the reason from LlmStreamEventError / LlmStreamHttpError', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(() =>
        Promise.reject(new LlmStreamEventError('model_timeout', '超时')),
      )
    })
    await act(async () => {
      await promise
    })
    expect(result.current.status).toBe('error')
    expect(result.current.errorReason).toBe('model_timeout')
    expect(result.current.errorMessage).toBe('超时')

    let httpPromise!: Promise<unknown>
    act(() => {
      httpPromise = result.current.run(() =>
        Promise.reject(new LlmStreamHttpError(409, 'generation_in_progress')),
      )
    })
    await act(async () => {
      await httpPromise
    })
    expect(result.current.errorReason).toBe('generation_in_progress')
  })

  it('runs a local 1Hz stopwatch from the server started_at_ms', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    const startedAt = Date.now()
    let settle!: (value: unknown) => void
    const fn = (onEvent: Emit) =>
      new Promise((resolve) => {
        settle = resolve
        onEvent(begin({ started_at_ms: startedAt }))
      })

    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(fn)
    })
    act(() => {
      vi.advanceTimersByTime(2100)
    })
    // 秒表随 begin 的服务端起点走表（attach 覆盖全程口径）
    expect(result.current.metrics.elapsedMs).toBeGreaterThanOrEqual(2000)
    await act(async () => {
      settle(undefined)
      await promise
    })
  })

  it('reset() returns to idle and clears errors', async () => {
    const { result } = renderHook(() => useLlmProgressStream())
    let promise!: Promise<unknown>
    act(() => {
      promise = result.current.run(() =>
        Promise.reject(new LlmStreamEventError('model_error')),
      )
    })
    await act(async () => {
      await promise
    })
    expect(result.current.status).toBe('error')

    act(() => {
      result.current.reset()
    })
    expect(result.current.status).toBe('idle')
    expect(result.current.stage).toBeNull()
    expect(result.current.errorReason).toBeNull()
  })
})
