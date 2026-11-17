import { isAxiosError } from 'axios'
import { LlmStreamEventError, LlmStreamHttpError } from '@/lib/api/sse'

export interface CreationErrorInfo {
  reason: string
  message: string | null
}

// 创造模式端点的结构化错误 {message, reason}（先例 PrdImportPanel.parseErrorInfo）
// 流式端点的错误（LlmStreamEventError/LlmStreamHttpError）同样归一到 reason
export function creationErrorInfo(error: unknown): CreationErrorInfo {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (detail && typeof detail === 'object') {
      const typed = detail as { reason?: unknown; message?: unknown }
      return {
        reason: String(typed.reason ?? 'error'),
        message: typeof typed.message === 'string' ? typed.message : null,
      }
    }
  }
  if (error instanceof LlmStreamEventError) {
    return { reason: error.reason, message: error.message }
  }
  if (error instanceof LlmStreamHttpError) {
    return { reason: error.reason ?? `http_${error.status}`, message: error.message }
  }
  return { reason: 'error', message: null }
}

// reason → 分流文案 key（覆盖 creation 同步+流式端点全部 reason 值）
export function creationErrorKey(reason: string): string {
  switch (reason) {
    case 'model_timeout':
      return 'projectEnvs.creation.errorTimeout'
    case 'model_error':
      return 'projectEnvs.creation.errorModelError'
    case 'model_not_configured':
      return 'projectEnvs.creation.errorModelNotConfigured'
    case 'network':
      return 'projectEnvs.creation.errorNetwork'
    case 'not_in_creation':
      return 'projectEnvs.creation.errorNotInCreation'
    case 'no_keywords':
      return 'projectEnvs.creation.errorNoKeywords'
    case 'no_prd_seed':
      return 'projectEnvs.creation.errorNoPrdSeed'
    case 'no_source_text':
      return 'projectEnvs.creation.errorNoSourceText'
    case 'no_material':
      return 'projectEnvs.creation.errorNoMaterial'
    case 'regen_rounds_exceeded':
      return 'projectEnvs.creation.errorRoundsExceeded'
    case 'no_selected':
      return 'projectEnvs.creation.errorNoSelected'
    case 'empty_paragraph':
      return 'projectEnvs.creation.errorEmptyParagraph'
    case 'empty_text':
      return 'projectEnvs.creation.errorEmptyText'
    case 'text_too_long':
      return 'projectEnvs.creation.errorTextTooLong'
    case 'prompt_too_long':
      return 'projectEnvs.creation.errorPromptTooLong'
    case 'boxes_incomplete':
      return 'projectEnvs.creation.errorBoxesIncomplete'
    case 'no_cards':
      return 'projectEnvs.creation.errorNoCards'
    case 'generation_in_progress':
      return 'projectEnvs.creation.errorInProgress'
    case 'not_running':
      return 'projectEnvs.creation.errorNotRunning'
    case 'not_found':
      return 'projectEnvs.creation.errorNotFound'
    default:
      return 'projectEnvs.creation.errorFailed'
  }
}
