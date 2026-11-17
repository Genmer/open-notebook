import type { LlmStreamEvent } from '@/lib/api/sse'

// LLM 流客户端的脚本化替身：组件测试里 mock projectEnvsApi.*Stream 用，
// 事件序列/结果/失败由用例给定，不真开 fetch。

type Emit<T> = (event: LlmStreamEvent<T>) => void

export type ScriptedRun<T> = (onEvent: Emit<T>) => Promise<T>

/** 事件全量放完即 resolve(result)——正常完成的流 */
export function scriptedStream<T>(
  events: LlmStreamEvent<T>[],
  result: T,
): ScriptedRun<T> {
  return async (onEvent) => {
    for (const event of events) onEvent(event)
    return result
  }
}

/** 一开场就抛错——对应流前 HTTP 错误或流内 error 事件（错误对象由用例构造） */
export function scriptedStreamError<T>(error: unknown): ScriptedRun<T> {
  return async () => {
    throw error
  }
}

export interface HeldStream<T> {
  /** 作为流实现传入 mock：先放 initial 事件，其余由用例驱动 */
  run: ScriptedRun<T>
  /** 在途补发事件（进度面板断言用） */
  emit: (event: LlmStreamEvent<T>) => void
  resolve: (result: T) => void
  reject: (error: unknown) => void
}

/** 挂起的流：完成时机由用例掌控（取消竞态/token fence 等时序用例） */
export function heldStream<T>(initial: LlmStreamEvent<T>[] = []): HeldStream<T> {
  let emit: Emit<T> = () => {}
  let resolveFn!: (value: T) => void
  let rejectFn!: (reason: unknown) => void
  const promise = new Promise<T>((resolve, reject) => {
    resolveFn = resolve
    rejectFn = reject
  })
  return {
    run: (onEvent) => {
      emit = onEvent
      for (const event of initial) onEvent(event)
      return promise
    },
    emit: (event) => emit(event),
    resolve: (result) => resolveFn(result),
    reject: (error) => rejectFn(error),
  }
}

/** 便捷事件构造：begin（带 attach 基线）+ 若干 stage/delta */
export function streamEvents(
  stages: string[],
  options: {
    action?: string
    startedAtMs?: number
    tokensSoFar?: number
    deltas?: string[]
  } = {},
): LlmStreamEvent<never>[] {
  const { action = 'test', startedAtMs = Date.now(), tokensSoFar = 0, deltas = [] } = options
  return [
    {
      type: 'begin',
      action,
      started_at_ms: startedAtMs,
      replayed: false,
      tokens_so_far: tokensSoFar,
    },
    ...stages.map((stage) => ({ type: 'stage', stage }) as LlmStreamEvent<never>),
    ...deltas.map((content) => ({ type: 'delta', content }) as LlmStreamEvent<never>),
  ]
}
