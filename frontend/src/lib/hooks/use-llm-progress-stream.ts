'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  LlmStreamEventError,
  LlmStreamHttpError,
  type LlmStreamEvent,
} from '@/lib/api/sse'
import {
  computeStreamMetrics,
  type StreamMetricsSample,
} from '@/lib/ruankao/stream-metrics'

// LLM 进度流 hook：秒表（本地 1Hz 独立走表）+ tok/s 3s 滑窗 + tokens
// （begin.tokens_so_far 基线 + 本连接 delta 数，attach 后覆盖全程）+ 阶段
// 状态机（最新事件获胜；tech_stack 双串行调用会 generating→waiting 回退，
// 属正常序列）。速度口径复用题库工作台 stream-metrics。

export type LlmProgressStage = 'preparing' | 'waiting' | 'thinking' | 'generating'

export type LlmProgressStatus =
  | 'idle'
  | 'running'
  | 'detached'
  | 'done'
  | 'error'

export interface LlmProgressState {
  status: LlmProgressStatus
  stage: LlmProgressStage | null
  metrics: StreamMetricsSample
  result: unknown
  errorReason: string | null
  errorMessage: string | null
}

export interface RunOptions {
  /** 素材类流=true：abort 只断开观察（后端任务续跑），状态转 detached 不报错 */
  detachOnAbort?: boolean
}

const IDLE_METRICS: StreamMetricsSample = {
  tokens: 0,
  chars: 0,
  tail: '',
  speedTps: 0,
  peakTps: 0,
  elapsedMs: 0,
}

export function useLlmProgressStream() {
  const [state, setState] = useState<LlmProgressState>({
    status: 'idle',
    stage: null,
    metrics: IDLE_METRICS,
    result: null,
    errorReason: null,
    errorMessage: null,
  })
  const abortRef = useRef<AbortController | null>(null)
  const tickerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const startedAtRef = useRef<number | null>(null)
  const deltaTimesRef = useRef<number[]>([])
  const baselineTokensRef = useRef(0)
  const charsRef = useRef(0)
  const tailRef = useRef('')
  const peakRef = useRef(0)
  const detachOnAbortRef = useRef(false)

  const stopTicker = useCallback(() => {
    if (tickerRef.current) {
      clearInterval(tickerRef.current)
      tickerRef.current = null
    }
  }, [])

  const refreshMetrics = useCallback(() => {
    const startedAt = startedAtRef.current
    if (startedAt == null) return
    const snapshot = computeStreamMetrics(
      deltaTimesRef.current,
      charsRef.current,
      tailRef.current,
      startedAt,
      Date.now(),
      peakRef.current,
    )
    peakRef.current = snapshot.peakTps
    setState((prev) => ({ ...prev, metrics: snapshot }))
  }, [])

  const handleEvent = useCallback(
    (event: LlmStreamEvent<unknown>) => {
      if (event.type === 'begin') {
        // attach 基线：秒表从服务端 started_at_ms 起算（覆盖全程），tokens
        // 以 begin.tokens_so_far 为底再计本连接 delta
        startedAtRef.current = event.started_at_ms
        baselineTokensRef.current = event.tokens_so_far
        deltaTimesRef.current = []
        charsRef.current = 0
        tailRef.current = ''
        return
      }
      if (event.type === 'stage') {
        const stage = event.stage as LlmProgressStage
        // 最新事件获胜：双串行调用的 waiting 回退照单全收
        if (
          stage === 'preparing' ||
          stage === 'waiting' ||
          stage === 'thinking' ||
          stage === 'generating'
        ) {
          setState((prev) => ({ ...prev, stage }))
        }
        return
      }
      if (event.type === 'delta') {
        deltaTimesRef.current.push(Date.now())
        charsRef.current += event.content.length
        tailRef.current += event.content
        return
      }
      if (event.type === 'complete') {
        setState((prev) => ({ ...prev, result: event.result }))
      }
    },
    [],
  )

  const finish = useCallback(
    (patch: Partial<LlmProgressState>) => {
      stopTicker()
      refreshMetrics()
      setState((prev) => ({ ...prev, ...patch }))
    },
    [refreshMetrics, stopTicker],
  )

  const abort = useCallback(() => {
    abortRef.current?.abort()
  }, [])

  const reset = useCallback(() => {
    abortRef.current?.abort()
    stopTicker()
    setState({
      status: 'idle',
      stage: null,
      metrics: { ...IDLE_METRICS },
      result: null,
      errorReason: null,
      errorMessage: null,
    })
  }, [stopTicker])

  const run = useCallback(
    async <T,>(
      fn: (
        onEvent: (event: LlmStreamEvent<unknown>) => void,
        signal: AbortSignal,
      ) => Promise<T>,
      { detachOnAbort = false }: RunOptions = {},
    ): Promise<T | null> => {
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      detachOnAbortRef.current = detachOnAbort
      deltaTimesRef.current = []
      charsRef.current = 0
      tailRef.current = ''
      peakRef.current = 0
      baselineTokensRef.current = 0
      startedAtRef.current = Date.now()
      setState({
        status: 'running',
        stage: 'preparing',
        metrics: { ...IDLE_METRICS },
        result: null,
        errorReason: null,
        errorMessage: null,
      })
      stopTicker()
      tickerRef.current = setInterval(refreshMetrics, 1000)
      try {
        const result = await fn(handleEvent, controller.signal)
        finish({ status: 'done' })
        return result
      } catch (error) {
        if (
          controller.signal.aborted &&
          detachOnAbortRef.current &&
          error instanceof Error &&
          error.name === 'AbortError'
        ) {
          finish({ status: 'detached' })
          return null
        }
        let reason = 'error'
        let message: string | null = null
        if (error instanceof LlmStreamEventError) {
          reason = error.reason
          message = error.message
        } else if (error instanceof LlmStreamHttpError) {
          reason = error.reason ?? `http_${error.status}`
          message = error.message
        }
        finish({ status: 'error', errorReason: reason, errorMessage: message })
        return null
      }
    },
    [finish, handleEvent, refreshMetrics, stopTicker],
  )

  // tokens 展示 = attach 基线 + 本连接 delta 数（metrics 只数后者）
  const metricsWithBaseline: StreamMetricsSample = {
    ...state.metrics,
    tokens: state.metrics.tokens + baselineTokensRef.current,
  }

  useEffect(() => stopTicker, [stopTicker])

  return {
    status: state.status,
    stage: state.stage,
    metrics: metricsWithBaseline,
    result: state.result,
    errorReason: state.errorReason,
    errorMessage: state.errorMessage,
    run,
    abort,
    reset,
  }
}
