import apiClient from './client'
import { postSseStream, type LlmStreamEvent } from '@/lib/api/sse'
import {
  CreateProjectEnvRequest,
  CreationBoxSaveRequest,
  CreationCardsRegenerateRequest,
  CreationCardsRegenerateResponse,
  CreationGenerateResponse,
  CreationParagraphRequest,
  CreationParagraphResponse,
  CreationStatusResponse,
  FixedPartsResponse,
  GenericBackgroundResponse,
  GenericClosingResponse,
  GenericDualResponse,
  GenericParagraphResponse,
  MaterialsSubmitRequest,
  MockGenerateRequest,
  MockGenerateResponse,
  PolishBackgroundRequest,
  PolishBackgroundResponse,
  PrdParseResponse,
  ProjectEnv,
  ProjectEnvCreationStage,
  ProjectEnvDeleteResponse,
  ProjectEnvMaterialsStatus,
  ProjectEnvVerificationStatus,
  ReverifyAllResponse,
  ReverifyResponse,
  RewriteClaimRequest,
  RewriteClaimResponse,
  SuggestClaimRewriteResponse,
  UpdateProjectEnvRequest,
} from '@/lib/types/api'

export type ProjectEnvView = 'manage' | 'selectable'

export const projectEnvsApi = {
  list: async (view: ProjectEnvView = 'manage'): Promise<ProjectEnv[]> => {
    const response = await apiClient.get<ProjectEnv[]>('/project-envs', {
      params: { view },
    })
    return response.data
  },

  get: async (id: string): Promise<ProjectEnv> => {
    const response = await apiClient.get<ProjectEnv>(`/project-envs/${id}`)
    return response.data
  },

  create: async (data: CreateProjectEnvRequest): Promise<ProjectEnv> => {
    const response = await apiClient.post<ProjectEnv>('/project-envs', data)
    return response.data
  },

  update: async (id: string, data: UpdateProjectEnvRequest): Promise<ProjectEnv> => {
    const response = await apiClient.put<ProjectEnv>(`/project-envs/${id}`, data)
    return response.data
  },

  remove: async (id: string): Promise<ProjectEnvDeleteResponse> => {
    const response = await apiClient.delete<ProjectEnvDeleteResponse>(
      `/project-envs/${id}`
    )
    return response.data
  },

  mockGenerate: async (data: MockGenerateRequest): Promise<MockGenerateResponse> => {
    const response = await apiClient.post<MockGenerateResponse>(
      '/project-envs/mock-generate',
      data
    )
    return response.data
  },

  // FormData 走 multipart：拦截器剥 Content-Type，浏览器自动带 boundary
  parsePrd: async (form: FormData): Promise<PrdParseResponse> => {
    const response = await apiClient.post<PrdParseResponse>(
      '/project-envs/prd-parse',
      form
    )
    return response.data
  },

  polishBackground: async (
    data: PolishBackgroundRequest
  ): Promise<PolishBackgroundResponse> => {
    const response = await apiClient.post<PolishBackgroundResponse>(
      '/project-envs/polish-background',
      data
    )
    return response.data
  },

  getVerification: async (id: string): Promise<ProjectEnvVerificationStatus> => {
    const response = await apiClient.get<ProjectEnvVerificationStatus>(
      `/project-envs/${id}/verification`
    )
    return response.data
  },

  reverify: async (id: string): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/reverify`
    )
    return response.data
  },

  reverifyAll: async (): Promise<ReverifyAllResponse> => {
    const response = await apiClient.post<ReverifyAllResponse>(
      '/project-envs/reverify-all'
    )
    return response.data
  },

  regenerate: async (id: string): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/regenerate`
    )
    return response.data
  },

  regenerateFromPrd: async (id: string): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/regenerate-from-prd`
    )
    return response.data
  },

  regenerateTuning: async (id: string): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/regenerate-tuning`
    )
    return response.data
  },

  getMaterials: async (id: string): Promise<ProjectEnvMaterialsStatus> => {
    const response = await apiClient.get<ProjectEnvMaterialsStatus>(
      `/project-envs/${id}/materials`
    )
    return response.data
  },

  generateMaterials: async (id: string): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/materials/generate`
    )
    return response.data
  },

  submitMaterials: async (
    id: string,
    data: MaterialsSubmitRequest
  ): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/materials/submit`,
      data
    )
    return response.data
  },

  dismissClaim: async (
    envId: string,
    pointId: string
  ): Promise<ProjectEnv> => {
    const response = await apiClient.post<ProjectEnv>(
      `/project-envs/${envId}/claims/${pointId}/dismiss`
    )
    return response.data
  },

  rewriteClaim: async (
    envId: string,
    pointId: string,
    data: RewriteClaimRequest
  ): Promise<RewriteClaimResponse> => {
    const response = await apiClient.post<RewriteClaimResponse>(
      `/project-envs/${envId}/claims/${pointId}/rewrite`,
      data
    )
    return response.data
  },

  suggestClaimRewrite: async (
    envId: string,
    pointId: string
  ): Promise<SuggestClaimRewriteResponse> => {
    const response = await apiClient.post<SuggestClaimRewriteResponse>(
      `/project-envs/${envId}/claims/${pointId}/suggest`
    )
    return response.data
  },

  generateGenericParagraph: async (
    envId: string
  ): Promise<GenericParagraphResponse> => {
    const response = await apiClient.post<GenericParagraphResponse>(
      `/project-envs/${envId}/generic-paragraph/generate`
    )
    return response.data
  },

  generateGenericBackground: async (
    envId: string
  ): Promise<GenericBackgroundResponse> => {
    const response = await apiClient.post<GenericBackgroundResponse>(
      `/project-envs/${envId}/generic-background/generate`
    )
    return response.data
  },

  generateGenericClosing: async (
    envId: string
  ): Promise<GenericClosingResponse> => {
    const response = await apiClient.post<GenericClosingResponse>(
      `/project-envs/${envId}/generic-closing/generate`
    )
    return response.data
  },

  generateGenericDual: async (
    envId: string
  ): Promise<GenericDualResponse> => {
    const response = await apiClient.post<GenericDualResponse>(
      `/project-envs/${envId}/generic-dual/generate`
    )
    return response.data
  },

  generateFixedParts: async (envId: string): Promise<FixedPartsResponse> => {
    const response = await apiClient.post<FixedPartsResponse>(
      `/project-envs/${envId}/fixed-parts/generate`
    )
    return response.data
  },

  // --- 创造模式（生成素材流）：逐框生成/编辑/保存，收口进验证管线 ---

  getCreation: async (id: string): Promise<CreationStatusResponse> => {
    const response = await apiClient.get<CreationStatusResponse>(
      `/project-envs/${id}/creation`
    )
    return response.data
  },

  // Stateless 单框草稿（不落库），用户编辑后经 save 确认；prompt / target 可选
  generateCreationBox: async (
    id: string,
    stage: ProjectEnvCreationStage,
    prompt?: string,
    target?: 'all' | 'background' | 'closing'
  ): Promise<CreationGenerateResponse> => {
    const body = prompt || target ? { prompt, target } : undefined
    const response = await apiClient.post<CreationGenerateResponse>(
      `/project-envs/${id}/creation/${stage}/generate`,
      body
    )
    return response.data
  },

  // 增量补卡（more）/换血+新段落（polish）；已选卡基线在服务端
  regenerateCreationCards: async (
    id: string,
    data: CreationCardsRegenerateRequest
  ): Promise<CreationCardsRegenerateResponse> => {
    const response = await apiClient.post<CreationCardsRegenerateResponse>(
      `/project-envs/${id}/creation/tech_stack/regenerate`,
      data
    )
    return response.data
  },

  // 换选卡片后按选中集单独重出描述段落
  deriveCreationParagraph: async (
    id: string,
    data: CreationParagraphRequest
  ): Promise<CreationParagraphResponse> => {
    const response = await apiClient.post<CreationParagraphResponse>(
      `/project-envs/${id}/creation/tech_stack/paragraph`,
      data
    )
    return response.data
  },

  saveCreationBox: async (
    id: string,
    stage: ProjectEnvCreationStage,
    data: CreationBoxSaveRequest
  ): Promise<CreationStatusResponse> => {
    const response = await apiClient.post<CreationStatusResponse>(
      `/project-envs/${id}/creation/${stage}/save`,
      data
    )
    return response.data
  },

  finalizeCreation: async (
    id: string,
    myRole?: string
  ): Promise<ReverifyResponse> => {
    const response = await apiClient.post<ReverifyResponse>(
      `/project-envs/${id}/creation/finalize`,
      myRole !== undefined ? { my_role: myRole } : {}
    )
    return response.data
  },

  // --- LLM 实时进度流（SSE，与同步端点一一对应的孪生） ---
  // prd-parse/polish 无状态：断连即取消（abort 真取消）；creation 三端点由
  // 注册表持有任务：abort 仅断开观察（服务端跑完落库为已生成未确认）。

  parsePrdStream: async (
    form: FormData,
    onEvent: (event: LlmStreamEvent<PrdParseResponse>) => void,
    signal?: AbortSignal
  ): Promise<PrdParseResponse> =>
    postSseStream<PrdParseResponse>('/project-envs/prd-parse/stream', form, {
      onEvent,
      signal,
      isForm: true,
      parseComplete: (raw) => raw as PrdParseResponse,
    }),

  polishBackgroundStream: async (
    data: PolishBackgroundRequest,
    onEvent: (event: LlmStreamEvent<PolishBackgroundResponse>) => void,
    signal?: AbortSignal
  ): Promise<PolishBackgroundResponse> =>
    postSseStream<PolishBackgroundResponse>(
      '/project-envs/polish-background/stream',
      JSON.stringify(data),
      {
        onEvent,
        signal,
        parseComplete: (raw) => raw as PolishBackgroundResponse,
      }
    ),

  // 素材类三端点：query attach_only=true 时只重挂观察（无任务→409 not_running）
  generateCreationBoxStream: async (
    id: string,
    stage: ProjectEnvCreationStage,
    opts: {
      prompt?: string
      target?: 'all' | 'background' | 'closing'
      attachOnly?: boolean
      onEvent: (event: LlmStreamEvent<CreationGenerateResponse>) => void
      signal?: AbortSignal
    }
  ): Promise<CreationGenerateResponse> => {
    const query = opts.attachOnly ? '?attach_only=true' : ''
    const bodyObj: Record<string, unknown> = {}
    if (opts.prompt) bodyObj.prompt = opts.prompt
    if (opts.target) bodyObj.target = opts.target
    const body =
      Object.keys(bodyObj).length > 0 ? JSON.stringify(bodyObj) : undefined
    return postSseStream<CreationGenerateResponse>(
      `/project-envs/${id}/creation/${stage}/generate/stream${query}`,
      body,
      {
        onEvent: opts.onEvent,
        signal: opts.signal,
        parseComplete: (raw) => raw as CreationGenerateResponse,
      }
    )
  },

  regenerateCreationCardsStream: async (
    id: string,
    data: CreationCardsRegenerateRequest,
    opts: {
      attachOnly?: boolean
      onEvent: (event: LlmStreamEvent<CreationCardsRegenerateResponse>) => void
      signal?: AbortSignal
    }
  ): Promise<CreationCardsRegenerateResponse> => {
    const query = opts.attachOnly ? '?attach_only=true' : ''
    return postSseStream<CreationCardsRegenerateResponse>(
      `/project-envs/${id}/creation/tech_stack/regenerate/stream${query}`,
      JSON.stringify(data),
      {
        onEvent: opts.onEvent,
        signal: opts.signal,
        parseComplete: (raw) => raw as CreationCardsRegenerateResponse,
      }
    )
  },

  deriveCreationParagraphStream: async (
    id: string,
    data: CreationParagraphRequest,
    opts: {
      attachOnly?: boolean
      onEvent: (event: LlmStreamEvent<CreationParagraphResponse>) => void
      signal?: AbortSignal
    }
  ): Promise<CreationParagraphResponse> => {
    const query = opts.attachOnly ? '?attach_only=true' : ''
    return postSseStream<CreationParagraphResponse>(
      `/project-envs/${id}/creation/tech_stack/paragraph/stream${query}`,
      JSON.stringify(data),
      {
        onEvent: opts.onEvent,
        signal: opts.signal,
        parseComplete: (raw) => raw as CreationParagraphResponse,
      }
    )
  },
}
