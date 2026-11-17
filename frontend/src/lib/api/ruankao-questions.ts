import apiClient from './client'
import {
  LlmStreamEventError,
  LlmStreamHttpError,
  postSseStream,
} from '@/lib/api/sse'
import {
  QuestionEssayGenerateRequest,
  QuestionGenerateRequest,
  QuestionGenerateResult,
} from '@/lib/types/api'

// 软考题目工作台生成 API client（无状态端点，题目数据来自请求体）。
// 红线（ADR-017）：请求只含考试元数据（标题/年份/技术域/三问）+ 用户备注，
// 没有 source_id——范文在构造上不可达。整篇生成额外携带 env_id（考生自己
// 的项目环境，服务端经 chat 同一条 verified-snapshot 通道解析）。

/** 生成流端点的失败原因（与端点 422/502/504 及网络层一一对应；
 * no_env 仅整篇生成端点会产生（env 解析失败/验证门未开） */
export type QuestionStreamErrorReason =
  | 'no_title'
  | 'no_env'
  | 'model_timeout'
  | 'model_error'
  | 'network'

export class QuestionStreamError extends Error {
  readonly reason: QuestionStreamErrorReason

  constructor(reason: QuestionStreamErrorReason, message?: string) {
    super(message ?? reason)
    this.name = 'QuestionStreamError'
    this.reason = reason
  }
}

function reasonFromEvent(reason: string | undefined): QuestionStreamErrorReason {
  if (reason === 'no_title') return 'no_title'
  if (reason === 'model_timeout') return 'model_timeout'
  return 'model_error'
}

// 整篇生成的事件语法与工作台流一致，唯 complete 携带纯文本草稿本体
// （content，无 JSON result 包装）；error 多一个 no_env 分支。
function essayReasonFromEvent(
  reason: string | undefined,
): QuestionStreamErrorReason {
  if (reason === 'no_title') return 'no_title'
  if (reason === 'no_env') return 'no_env'
  if (reason === 'model_timeout') return 'model_timeout'
  return 'model_error'
}

// 通用 SSE reader（sse.ts）之上的错误类型映射：HTTP 流前错误按既有 reason
// 分流，流内/网络错误沿用 reasonFromEvent（network 原样透传）
function toQuestionStreamError(
  error: unknown,
  mapper: (reason: string | undefined) => QuestionStreamErrorReason,
): QuestionStreamError {
  if (error instanceof LlmStreamHttpError) {
    return new QuestionStreamError(
      mapper(error.reason ?? undefined),
      `HTTP ${error.status}`,
    )
  }
  if (error instanceof LlmStreamEventError) {
    const reason: QuestionStreamErrorReason =
      error.reason === 'network' ? 'network' : mapper(error.reason)
    return new QuestionStreamError(reason, error.message)
  }
  if (error instanceof QuestionStreamError) return error
  return new QuestionStreamError('model_error')
}

export const ruankaoQuestionsApi = {
  generate: async (
    data: QuestionGenerateRequest,
  ): Promise<QuestionGenerateResult> => {
    const response = await apiClient.post<QuestionGenerateResult>(
      '/ruankao/questions/generate',
      data,
    )
    return response.data
  },

  // SSE 孪生端点：直连 API base（sse.ts reader 统一处理）；complete 事件的
  // result 与同步端点响应同形；error 事件→QuestionStreamError；signal 之后的
  // 尾部可选回调与 chat.ts streamRun（onEvent, signal?, onChunk?）同款。
  generateStream: async (
    data: QuestionGenerateRequest,
    onDelta: (delta: string) => void,
    signal?: AbortSignal,
    onStage?: (stage: string) => void,
  ): Promise<QuestionGenerateResult> => {
    try {
      return await postSseStream<QuestionGenerateResult>(
        '/ruankao/questions/generate/stream',
        JSON.stringify(data),
        {
          signal,
          parseComplete: (raw) => raw as QuestionGenerateResult,
          onEvent: (event) => {
            if (event.type === 'delta') onDelta(event.content)
            else if (event.type === 'stage') onStage?.(event.stage)
          },
        },
      )
    } catch (error) {
      if (signal?.aborted) throw error // AbortError 透传（停止生成语义）
      throw toQuestionStreamError(error, reasonFromEvent)
    }
  },

  // 整篇生成 SSE（generateStream 同款骨架）：complete 携带纯文本草稿作为
  // 返回值；error 事件与流前 422（no_title/no_env）→ 类型化 reason。
  // 断连取消：signal 中止后端同步取消在途模型调用。
  essayGenerateStream: async (
    data: QuestionEssayGenerateRequest,
    onDelta: (delta: string) => void,
    signal?: AbortSignal,
    onStage?: (stage: string) => void,
  ): Promise<string> => {
    let content: string | undefined
    const collect = (raw: unknown): string => {
      // 整篇生成的 complete 载荷在 content 键（无 result 包装）
      const parsed = raw as { content?: string }
      content = typeof parsed?.content === 'string' ? parsed.content : ''
      return content
    }
    try {
      await postSseStream<string>(
        '/ruankao/questions/essay/generate/stream',
        JSON.stringify(data),
        {
          signal,
          parseComplete: collect,
          onEvent: (event) => {
            if (event.type === 'delta') onDelta(event.content)
            else if (event.type === 'stage') onStage?.(event.stage)
          },
        },
      )
    } catch (error) {
      if (signal?.aborted) throw error // AbortError 透传（停止生成语义）
      throw toQuestionStreamError(error, essayReasonFromEvent)
    }
    return content ?? ''
  },
}
