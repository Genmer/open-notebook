'use client'

import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { Info, Loader2, Sparkles } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import { useQueryClient } from '@tanstack/react-query'
import { QUERY_KEYS } from '@/lib/api/query-client'
import { projectEnvsApi } from '@/lib/api/project-envs'
import { LlmStreamEventError } from '@/lib/api/sse'
import { useLlmProgressStream } from '@/lib/hooks/use-llm-progress-stream'
import { useSaveCreationBox } from '@/lib/hooks/use-project-envs'
import type { ProjectEnvCreationStage } from '@/lib/types/api'
import { creationErrorInfo, creationErrorKey } from './creation-error'
import { CreationPromptInput } from './CreationPromptInput'
import { LlmProgressPanel } from '@/components/common/LlmProgressPanel'

interface CreationBoxEditorProps {
  envId: string
  stage: Exclude<ProjectEnvCreationStage, 'tech_stack'>
  title: string
  // 已确认框「返回修改」时的回填内容
  initialText?: string
  // 随框 save 持久化的提示词回填
  initialPrompt?: string
  // background 框附带的本人角色（keywords/prd 通道生成时随框返回）
  initialMyRole?: string
  withMyRole?: boolean
  // 挂载时该框已有后台生成在途（running_stages 命中）→ attach_only 续看
  initiallyRunning?: boolean
  onSaved: () => void
}

// 创造模式单文本框编辑器：流式生成（实时进度面板）→ 编辑 → 保存确认。
// 停止=转为后台继续（注册表持有任务，服务端跑完落库为已生成未确认）。
export function CreationBoxEditor({
  envId,
  stage,
  title,
  initialText = '',
  initialPrompt = '',
  initialMyRole = '',
  withMyRole = false,
  initiallyRunning = false,
  onSaved,
}: CreationBoxEditorProps) {
  const { t } = useTranslation()
  const [text, setText] = useState(initialText)
  const [prompt, setPrompt] = useState(initialPrompt)
  const [myRole, setMyRole] = useState(initialMyRole)
  const [generateError, setGenerateError] = useState<unknown>(null)
  const [saveError, setSaveError] = useState<unknown>(null)
  const promptTrimmed = prompt.trim()

  const progress = useLlmProgressStream()
  const saveMutation = useSaveCreationBox()
  const queryClient = useQueryClient()
  const busy = progress.status === 'running' || saveMutation.isPending

  const refreshCreation = () => {
    queryClient.invalidateQueries({ queryKey: QUERY_KEYS.projectEnvCreation(envId) })
    queryClient.invalidateQueries({ queryKey: ['project-envs'] })
  }

  const startGenerate = (attachOnly: boolean) => {
    setGenerateError(null)
    progress
      .run(
        (onEvent, signal) =>
          projectEnvsApi.generateCreationBoxStream(envId, stage, {
            ...(attachOnly
              ? { attachOnly: true }
              : promptTrimmed
                ? { prompt: promptTrimmed }
                : {}),
            onEvent,
            signal,
          }),
        { detachOnAbort: true },
      )
      .then((result) => {
        // null = 失败或转为后台；失败细节经 status=error 副作用进 banner
        if (!result) return
        setText(result.text ?? '')
        if (result.my_role) setMyRole(result.my_role)
        refreshCreation()
      })
  }

  // 挂载时该框在途（切框/重开向导）→ attach_only 重挂续看（忽略 body）
  const attachedOnceRef = useRef(false)
  useEffect(() => {
    if (!initiallyRunning || attachedOnceRef.current) return
    attachedOnceRef.current = true
    startGenerate(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 流失败 → 错误 banner（协议同同步端点：reason 分流文案）
  useEffect(() => {
    if (progress.status !== 'error') return
    setGenerateError(
      new LlmStreamEventError(
        progress.errorReason ?? 'error',
        progress.errorMessage ?? undefined,
      ),
    )
  }, [progress.status, progress.errorReason, progress.errorMessage])

  const handleGenerate = () => startGenerate(false)

  const handleSave = () => {
    if (!text.trim() || busy) return
    setSaveError(null)
    saveMutation.mutate(
      {
        envId,
        stage,
        data: {
          text: text.trim(),
          ...(withMyRole ? { my_role: myRole.trim() || undefined } : {}),
          ...(promptTrimmed ? { prompt: promptTrimmed } : {}),
        },
      },
      {
        onSuccess: () => onSaved(),
        onError: (error) => setSaveError(error),
      }
    )
  }

  const errorBanner = (error: unknown, testid: string) => {
    if (!error) return null
    const info = creationErrorInfo(error)
    const key = creationErrorKey(info.reason)
    return (
      <div
        className="flex items-center gap-2 rounded-lg border border-warn/30 bg-warn-tint/50 px-3 py-2 text-xs text-warn"
        data-testid={testid}
      >
        <Info className="h-3.5 w-3.5 shrink-0" />
        <span>{t(key)}</span>
        {(info.reason === 'model_timeout' || info.reason === 'model_error') && (
          <Button
            variant="ghost"
            size="sm"
            className="h-6 text-xs"
            onClick={handleGenerate}
          >
            {t('projectEnvs.creation.generate')}
          </Button>
        )}
      </div>
    )
  }

  return (
    <div className="space-y-3" data-testid={`creation-editor-${stage}`}>
      <div className="flex items-center justify-between">
        <Label htmlFor={`creation-text-${stage}`}>{title}</Label>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 gap-1 text-xs text-teal"
          disabled={busy}
          onClick={handleGenerate}
          data-testid={`creation-generate-${stage}`}
        >
          {progress.status === 'running' ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          {t('projectEnvs.creation.generate')}
        </Button>
      </div>
      {progress.status === 'running' && (
        <LlmProgressPanel
          title={t('projectEnvs.creation.generating')}
          metrics={progress.metrics}
          stage={progress.stage ?? 'preparing'}
          testId={`creation-progress-${stage}`}
          onStop={progress.abort}
          stopLabel={t('common.llmStream.detach')}
        />
      )}
      <CreationPromptInput
        idPrefix={`creation-prompt-${stage}`}
        value={prompt}
        onChange={setPrompt}
        disabled={busy}
      />
      <Textarea
        id={`creation-text-${stage}`}
        value={text}
        onChange={(event) => setText(event.target.value)}
        rows={7}
        // 后端分框上限：generic_paragraph 5000，其余文本框 8000
        maxLength={stage === 'generic_paragraph' ? 5000 : 8000}
        data-testid={`creation-text-${stage}`}
        placeholder={t('projectEnvs.creation.generateHint')}
        className="text-xs leading-relaxed"
      />
      {withMyRole && (
        <div className="space-y-1.5">
          <Label htmlFor={`creation-my-role-${stage}`} className="text-xs">
            {t('projectEnvs.creation.myRoleLabel')}
          </Label>
          <Input
            id={`creation-my-role-${stage}`}
            value={myRole}
            onChange={(event) => setMyRole(event.target.value)}
            maxLength={4000}
            data-testid={`creation-my-role-${stage}`}
          />
        </div>
      )}
      {errorBanner(generateError, `creation-generate-error-${stage}`)}
      {errorBanner(saveError, `creation-save-error-${stage}`)}
      <div className="flex justify-end">
        <Button
          size="sm"
          disabled={!text.trim() || busy}
          onClick={handleSave}
          data-testid={`creation-save-${stage}`}
        >
          {saveMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          {t('projectEnvs.creation.save')}
        </Button>
      </div>
    </div>
  )
}
