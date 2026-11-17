import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { projectEnvsApi, ProjectEnvView } from '@/lib/api/project-envs'
import { QUERY_KEYS } from '@/lib/api/query-client'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getApiErrorMessage } from '@/lib/utils/error-handler'
import {
  CreateProjectEnvRequest,
  CreationBoxSaveRequest,
  CreationCardsRegenerateRequest,
  MaterialsSubmitRequest,
  MockGenerateRequest,
  PolishBackgroundRequest,
  ProjectEnvCreationStage,
  ProjectEnvTechCard,
  RewriteClaimRequest,
  UpdateProjectEnvRequest,
} from '@/lib/types/api'

function useInvalidateProjectEnvs() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: ['project-envs'] })
}

export function useProjectEnvs(view: ProjectEnvView = 'manage') {
  return useQuery({
    queryKey: QUERY_KEYS.projectEnvs(view),
    queryFn: () => projectEnvsApi.list(view),
    // Rows flip pending -> verified/needs_review server-side; poll only
    // while at least one verification or materials generation is running.
    refetchInterval: (query) =>
      query.state.data?.some(
        (env) => env.status === 'pending' || env.status === 'material_pending'
      )
        ? 5000
        : false,
  })
}

export function useProjectEnv(id: string | null | undefined) {
  return useQuery({
    queryKey: QUERY_KEYS.projectEnv(id ?? ''),
    queryFn: () => projectEnvsApi.get(id as string),
    enabled: !!id,
  })
}

export function useProjectEnvVerification(id: string | null | undefined) {
  return useQuery({
    queryKey: QUERY_KEYS.projectEnvVerification(id ?? ''),
    queryFn: () => projectEnvsApi.getVerification(id as string),
    enabled: !!id,
    refetchInterval: (query) =>
      query.state.data?.status === 'pending' ? 3000 : false,
  })
}

export function useProjectEnvMaterials(id: string | null | undefined) {
  return useQuery({
    queryKey: QUERY_KEYS.projectEnvMaterials(id ?? ''),
    queryFn: () => projectEnvsApi.getMaterials(id as string),
    enabled: !!id,
    refetchInterval: (query) =>
      query.state.data?.status === 'material_pending' ? 3000 : false,
  })
}

// 创造模式（creation_pending）：素材框生成无后台任务可轮询，但流式端点的
// 注册表任务在途时 running_stages 非空——此时 3s 轮询驱动"框列表小转圈"
// 与挂载重挂（attach_only）
export function useProjectEnvCreation(id: string | null | undefined) {
  return useQuery({
    queryKey: QUERY_KEYS.projectEnvCreation(id ?? ''),
    queryFn: () => projectEnvsApi.getCreation(id as string),
    enabled: !!id,
    refetchInterval: (query) =>
      query.state.data?.running_stages?.length ? 3000 : false,
  })
}

export function useCreateProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (data: CreateProjectEnvRequest) => projectEnvsApi.create(data),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.toastCreated'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)), {
        description: t('projectEnvs.toastCreateFailed'),
      })
    },
  })
}

export function useUpdateProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: ({ id, data }: { id: string; data: UpdateProjectEnvRequest }) =>
      projectEnvsApi.update(id, data),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.toastUpdated'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)), {
        description: t('projectEnvs.toastUpdateFailed'),
      })
    },
  })
}

export function useDeleteProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (id: string) => projectEnvsApi.remove(id),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.toastDeleted'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)), {
        description: t('projectEnvs.toastDeleteFailed'),
      })
    },
  })
}

// Full rebuild of an existing env under a " (copy)" name (decision ①).
export function useDuplicateProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (data: CreateProjectEnvRequest) => projectEnvsApi.create(data),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.toastCopied'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)), {
        description: t('projectEnvs.toastCopyFailed'),
      })
    },
  })
}

export function useMockGenerateProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (data: MockGenerateRequest) => projectEnvsApi.mockGenerate(data),
    onSuccess: () => {
      invalidate()
    },
    onError: (error: unknown) => {
      // 422 knowledge_base_empty carries structured guidance text
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.mockGenerateFailed'))
    },
  })
}

export function usePolishBackground() {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (data: PolishBackgroundRequest) =>
      projectEnvsApi.polishBackground(data),
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.polishFailed'))
    },
  })
}

export function useReverifyProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (id: string) => projectEnvsApi.reverify(id),
    onSuccess: () => {
      toast.success(t('projectEnvs.reverifyStarted'))
      invalidate()
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.reverifyFailed'))
    },
  })
}

// Mock envs only: discard the draft and rebuild everything from the keywords.
export function useRegenerateProjectEnv() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (id: string) => projectEnvsApi.regenerate(id),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.regenerateStarted'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.regenerateFailed'))
    },
  })
}

// Regenerate from stored PRD original text (real or mock)
export function useRegenerateFromPrd() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (id: string) => projectEnvsApi.regenerateFromPrd(id),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.regenerateFromPrdStarted'))
    },
    onError: (error: unknown) => {
      toast.error(
        getApiErrorMessage(error, (k) => t(k)) ||
          t('projectEnvs.regenerateFailed')
      )
    },
  })
}

// Structure-only rewrite of tuning_process into the flowchart form (no PRD needed)
export function useRegenerateTuning() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (id: string) => projectEnvsApi.regenerateTuning(id),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.regenerateTuningStarted'))
    },
    onError: (error: unknown) => {
      toast.error(
        getApiErrorMessage(error, (k) => t(k)) ||
          t('projectEnvs.regenerateFailed')
      )
    },
  })
}

// Mock envs only: (re)run the materials/routes candidate generation job.
export function useGenerateProjectEnvMaterials() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (id: string) => projectEnvsApi.generateMaterials(id),
    onSuccess: () => {
      invalidate()
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.materialGenerateFailed'))
    },
  })
}

// Submit the user's material/route selection; the env moves to pending and
// the drafting+verification pipeline takes over.
export function useSubmitProjectEnvMaterials() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: ({ envId, data }: { envId: string; data: MaterialsSubmitRequest }) =>
      projectEnvsApi.submitMaterials(envId, data),
    onSuccess: () => {
      invalidate()
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.materialSubmitFailed'))
    },
  })
}

export function useDismissClaim() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: ({ envId, pointId }: { envId: string; pointId: string }) =>
      projectEnvsApi.dismissClaim(envId, pointId),
    onSuccess: () => {
      invalidate()
      toast.success(t('projectEnvs.claimDismissed'))
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.claimDismissFailed'))
    },
  })
}

export function useRewriteClaim() {
  const invalidate = useInvalidateProjectEnvs()
  const { t } = useTranslation()
  return useMutation({
    mutationFn: ({
      envId,
      pointId,
      data,
    }: {
      envId: string
      pointId: string
      data: RewriteClaimRequest
    }) => projectEnvsApi.rewriteClaim(envId, pointId, data),
    onSuccess: () => {
      invalidate()
    },
    onError: (error: unknown) => {
      toast.error(getApiErrorMessage(error, (k) => t(k)) || t('projectEnvs.claimRewriteFailed'))
    },
  })
}

// Stateless AI suggestion; the caller renders loading/failed states, so this
// hook deliberately has no toasts of its own.
export function useSuggestClaimRewrite() {
  return useMutation({
    mutationFn: ({ envId, pointId }: { envId: string; pointId: string }) =>
      projectEnvsApi.suggestClaimRewrite(envId, pointId),
  })
}

export function useGenerateGenericParagraph() {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (envId: string) =>
      projectEnvsApi.generateGenericParagraph(envId),
    onError: (error: unknown) => {
      toast.error(
        getApiErrorMessage(error, (k) => t(k)) ||
          t('projectEnvs.genericParagraphGenerateFailed')
      )
    },
  })
}

export function useGenerateGenericBackground() {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (envId: string) =>
      projectEnvsApi.generateGenericBackground(envId),
    onError: (error: unknown) => {
      toast.error(
        getApiErrorMessage(error, (k) => t(k)) ||
          t('projectEnvs.genericBackgroundGenerateFailed')
      )
    },
  })
}

export function useGenerateGenericClosing() {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (envId: string) =>
      projectEnvsApi.generateGenericClosing(envId),
    onError: (error: unknown) => {
      toast.error(
        getApiErrorMessage(error, (k) => t(k)) ||
          t('projectEnvs.genericClosingGenerateFailed')
      )
    },
  })
}

export function useGenerateGenericDual() {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: (envId: string) =>
      projectEnvsApi.generateGenericDual(envId),
    onError: (error: unknown) => {
      toast.error(
        getApiErrorMessage(error, (k) => t(k)) ||
          t('projectEnvs.genericDualGenerateFailed')
      )
    },
  })
}

// 写作台固定件生成（批次4）：无自身 toast——422/502/504 分支文案由写作台
// 按 detail.reason 分流（generateNoMaterial/generateFailed/generateTimeout），
// 成功后的覆盖确认与落桶也全在调用方。
export function useGenerateFixedParts() {
  return useMutation({
    mutationFn: (envId: string) => projectEnvsApi.generateFixedParts(envId),
  })
}

// PRD 导入解析（prd-parse）：无自身 toast——面板按 detail.reason 渲染
// 422/502/504 分支文案（先例 useGenerateFixedParts）。
export function useParsePrd() {
  return useMutation({
    mutationFn: (form: FormData) => projectEnvsApi.parsePrd(form),
  })
}

// --- 创造模式（生成素材流）hooks ---
// 五个端点全为同步请求且组件按 detail.reason 渲染失败分支（先例
// useGenerateFixedParts），故不带自身 toast；成功后统一失效
// ['project-envs']（覆盖列表/详情/creation 查询）。

export function useGenerateCreationBox() {
  const invalidate = useInvalidateProjectEnvs()
  return useMutation({
    mutationFn: ({
      envId,
      stage,
      prompt,
      target,
    }: {
      envId: string
      stage: ProjectEnvCreationStage
      prompt?: string
      target?: 'all' | 'background' | 'closing'
    }) => projectEnvsApi.generateCreationBox(envId, stage, prompt, target),
    onSuccess: () => {
      invalidate()
    },
  })
}

export function useRegenerateCreationCards() {
  const invalidate = useInvalidateProjectEnvs()
  return useMutation({
    mutationFn: ({
      envId,
      mode,
      prompt,
    }: {
      envId: string
      mode: CreationCardsRegenerateRequest['mode']
      prompt?: string
    }) =>
      projectEnvsApi.regenerateCreationCards(envId, {
        mode,
        ...(prompt ? { prompt } : {}),
      }),
    onSuccess: () => {
      invalidate()
    },
  })
}

export function useDeriveCreationParagraph() {
  const invalidate = useInvalidateProjectEnvs()
  return useMutation({
    mutationFn: ({
      envId,
      cards,
      prompt,
    }: {
      envId: string
      cards: ProjectEnvTechCard[]
      prompt?: string
    }) =>
      projectEnvsApi.deriveCreationParagraph(envId, {
        cards,
        ...(prompt ? { prompt } : {}),
      }),
    onSuccess: () => {
      invalidate()
    },
  })
}

export function useSaveCreationBox() {
  const invalidate = useInvalidateProjectEnvs()
  return useMutation({
    mutationFn: ({
      envId,
      stage,
      data,
    }: {
      envId: string
      stage: ProjectEnvCreationStage
      data: CreationBoxSaveRequest
    }) => projectEnvsApi.saveCreationBox(envId, stage, data),
    onSuccess: () => {
      invalidate()
    },
  })
}

// 收口：五框齐 → 写主字段/draft_content + tech_cards，进既有验证管线
export function useFinalizeCreation() {
  const invalidate = useInvalidateProjectEnvs()
  return useMutation({
    mutationFn: ({ envId, myRole }: { envId: string; myRole?: string }) =>
      projectEnvsApi.finalizeCreation(envId, myRole),
    onSuccess: () => {
      invalidate()
    },
  })
}
