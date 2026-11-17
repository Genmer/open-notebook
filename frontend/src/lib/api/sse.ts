import { getAuthToken } from '@/lib/auth-token'
import { getApiUrl } from '@/lib/config'

// 通用 SSE POST reader（业务无关）：直连 API base——next dev 会缓冲流式
// 代理路由，token 增量会被并成一块（ruankao-questions.ts 同款教训）。
// FormData 不手写 Content-Type（浏览器自动带 boundary）；AbortError 透传
// 交调用方分流（素材类=转为后台续看，无状态类=取消）。

/** 流前 HTTP 错误（422/409/5xx）：带服务端 detail.reason */
export class LlmStreamHttpError extends Error {
  readonly status: number
  readonly reason: string | null

  constructor(status: number, reason: string | null, message?: string) {
    super(message ?? `HTTP ${status}`)
    this.name = 'LlmStreamHttpError'
    this.status = status
    this.reason = reason
  }
}

/** 流内 error 事件：reason 由各端点事件语法给定 */
export class LlmStreamEventError extends Error {
  readonly reason: string

  constructor(reason: string, message?: string) {
    super(message ?? reason)
    this.name = 'LlmStreamEventError'
    this.reason = reason
  }
}

/** SSE 事件形状（begin/stage/delta 由通用层消费；complete 泛型载荷） */
export type LlmStreamEvent<T> =
  | { type: 'begin'; action: string; started_at_ms: number; replayed: boolean; tokens_so_far: number }
  | { type: 'stage'; stage: string }
  | { type: 'delta'; content: string }
  | { type: 'complete'; result: T }
  | { type: 'error'; reason: string; message?: string }

export interface PostSseStreamOptions<T> {
  /** 每个解析成功的事件都会回调（begin/stage/delta/complete/error 之外不含 ping） */
  onEvent: (event: LlmStreamEvent<T>) => void
  /** complete.result 的解析与校验（调用方给定形状） */
  parseComplete: (raw: unknown) => T
  /** 中止：无状态流=后端同步取消；素材类流=仅断开观察（任务后台续跑） */
  signal?: AbortSignal
  /** multipart（FormData）请求；默认 JSON body */
  isForm?: boolean
}

async function readErrorReason(response: Response): Promise<string | null> {
  try {
    const body = (await response.json()) as { detail?: { reason?: string } }
    const reason = body?.detail?.reason
    return typeof reason === 'string' ? reason : null
  } catch {
    return null
  }
}

/**
 * POST 一个 SSE 端点并逐事件回调；返回 complete.result。
 * 流断在 complete 之前 → 抛 network 语义的 LlmStreamEventError('network')；
 * 流内 error 事件 → LlmStreamEventError(reason)；非 2xx → LlmStreamHttpError。
 */
export async function postSseStream<T>(
  url: string,
  body: BodyInit | null | undefined,
  { onEvent, parseComplete, signal, isForm = false }: PostSseStreamOptions<T>,
): Promise<T> {
  const token = getAuthToken()
  const apiUrl = await getApiUrl()
  const headers: Record<string, string> = {
    ...(isForm ? {} : { 'Content-Type': 'application/json' }),
    ...(token && { Authorization: `Bearer ${token}` }),
  }
  let response: Response
  try {
    response = await fetch(`${apiUrl}/api${url}`, {
      method: 'POST',
      headers,
      body,
      signal,
    })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new LlmStreamEventError('network')
  }
  if (!response.ok) {
    const reason = await readErrorReason(response)
    throw new LlmStreamHttpError(response.status, reason)
  }
  if (!response.body) {
    throw new LlmStreamEventError('network', 'No response body')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let result: T | undefined
  outer: while (result === undefined) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const jsonStr = line.slice(6).trim()
      if (!jsonStr) continue
      let event: LlmStreamEvent<T>
      try {
        event = JSON.parse(jsonStr) as LlmStreamEvent<T>
      } catch (e) {
        if (e instanceof SyntaxError) {
          console.error('Error parsing LLM stream SSE data:', e)
          continue
        }
        throw e
      }
      if (event.type === 'complete') {
        result = parseComplete(event.result)
        onEvent(event)
        break outer
      }
      if (event.type === 'error') {
        onEvent(event)
        throw new LlmStreamEventError(event.reason, event.message)
      }
      onEvent(event)
    }
  }
  if (result === undefined) {
    // 流断在 complete 之前（网络中断/代理掐断）
    throw new LlmStreamEventError('network', 'Stream ended without complete')
  }
  return result
}
