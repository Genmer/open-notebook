import { render, screen, fireEvent, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { CreationModeStep } from './CreationModeStep'
import {
  useProjectEnvCreation,
  useSaveCreationBox,
  useFinalizeCreation,
} from '@/lib/hooks/use-project-envs'
import type { LlmStreamEvent } from '@/lib/api/sse'
import { LlmStreamEventError } from '@/lib/api/sse'
import { projectEnvsApi } from '@/lib/api/project-envs'
import { heldStream, scriptedStream, scriptedStreamError } from '@/test/scripted-stream'
import type {
  CreationStatusResponse,
  ProjectEnvCreationBox,
} from '@/lib/types/api'

// t() is mocked globally in setup.ts (returns the key string)

vi.mock('@/lib/hooks/use-project-envs', () => ({
  useProjectEnvCreation: vi.fn(),
  useSaveCreationBox: vi.fn(),
  useFinalizeCreation: vi.fn(),
}))

// 生成动作直连流客户端（保存/收口仍走 mutation）；整体 mock 不真开 fetch
vi.mock('@/lib/api/project-envs', () => ({
  projectEnvsApi: {
    generateCreationBoxStream: vi.fn(),
    regenerateCreationCardsStream: vi.fn(),
    deriveCreationParagraphStream: vi.fn(),
  },
}))

// refreshCreation 经 useQueryClient 失效查询；无 Provider 环境给桩（其余导出保留）
vi.mock('@tanstack/react-query', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    useQueryClient: () => ({ invalidateQueries: vi.fn() }),
  }
})

const mockCreationQuery = vi.mocked(useProjectEnvCreation)
const mockSave = vi.mocked(useSaveCreationBox)
const mockFinalize = vi.mocked(useFinalizeCreation)
const mockGenerateStream = vi.mocked(projectEnvsApi.generateCreationBoxStream)

function mutationStub() {
  return { mutate: vi.fn(), isPending: false, reset: vi.fn() }
}

// 末参是 { onEvent, signal }：流实现统一从末参取 onEvent
function replyWith<T>(
  mock: ReturnType<typeof vi.fn>,
  events: LlmStreamEvent<never>[],
  result: T,
) {
  mock.mockImplementation((...args: unknown[]) => {
    const opts = args[args.length - 1] as { onEvent: (e: LlmStreamEvent<T>) => void }
    return scriptedStream(events, result)(opts.onEvent)
  })
}

function rejectWith(mock: ReturnType<typeof vi.fn>, error: unknown) {
  mock.mockImplementation((...args: unknown[]) => {
    const opts = args[args.length - 1] as { onEvent: (e: LlmStreamEvent<never>) => void }
    return scriptedStreamError<never>(error)(opts.onEvent)
  })
}

interface DraftState {
  data: CreationStatusResponse
}

function draftWith(
  confirmed: Partial<Record<string, Partial<ProjectEnvCreationBox>>>,
  runningStages: string[] = []
): DraftState {
  const boxes: CreationStatusResponse['creation_draft'] extends null
    ? never
    : NonNullable<CreationStatusResponse['creation_draft']>['boxes'] = {}
  for (const [stage, box] of Object.entries(confirmed)) {
    boxes[stage as keyof typeof boxes] = { ...box, confirmed_at: '2026-10-01T00:00:00Z' }
  }
  return {
    data: {
      status: 'creation_pending',
      running_stages: runningStages,
      creation_draft: {
        boxes,
        my_role: '系统架构师',
        input_source: { kind: 'keywords' },
        regen_rounds: 0,
      },
    },
  }
}

function setup(state: DraftState) {
  const mutations = {
    save: mutationStub(),
    finalize: mutationStub(),
  }
  mockCreationQuery.mockReturnValue({
    data: state.data,
    isLoading: false,
  } as unknown as ReturnType<typeof useProjectEnvCreation>)
  mockSave.mockReturnValue(mutations.save as never)
  mockFinalize.mockReturnValue(mutations.finalize as never)

  // 模拟服务端逐框持久化：save 成功即写回共享 draft 对象（组件持有同一引用）
  mutations.save.mutate.mockImplementation(
    ({ stage, data }: { stage: string; data: Record<string, unknown> }, options?: { onSuccess?: () => void }) => {
      const draft = state.data.creation_draft
      if (draft) {
        draft.boxes[stage as keyof typeof draft.boxes] = {
          ...(data as Partial<ProjectEnvCreationBox>),
          confirmed_at: '2026-10-01T00:00:00Z',
        }
      }
      options?.onSuccess?.()
    }
  )

  const onFinalized = vi.fn()
  const onClose = vi.fn()
  const view = render(
    <CreationModeStep envId="project_env:c1" onFinalized={onFinalized} onClose={onClose} />
  )
  // save 成功后真实世界由 query 失效拉回新 draft；测试里用 rerender 模拟该回流
  const rerenderWithDraft = () =>
    view.rerender(
      <CreationModeStep envId="project_env:c1" onFinalized={onFinalized} onClose={onClose} />
    )
  return { mutations, onFinalized, onClose, state, rerenderWithDraft }
}

describe('CreationModeStep', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockSave.mockReturnValue(mutationStub() as never)
    mockFinalize.mockReturnValue(mutationStub() as never)
  })

  it('starts at the first unconfirmed box and advances after each save', async () => {
    const { mutations, rerenderWithDraft } = setup(draftWith({}))

    // 第 1 框（项目背景）为当前编辑框
    expect(screen.getByTestId('creation-editor-background')).toBeInTheDocument()
    expect(screen.queryByTestId('creation-editor-tech_stack')).not.toBeInTheDocument()

    // 生成 → 流完成回填文本
    replyWith(
      mockGenerateStream,
      [{ type: 'stage', stage: 'generating' }],
      { stage: 'background', text: 'AI 生成的背景。', my_role: '技术负责人' },
    )
    fireEvent.click(screen.getByTestId('creation-generate-background'))
    await act(async () => {})
    expect(
      (screen.getByTestId('creation-text-background') as HTMLTextAreaElement).value
    ).toBe('AI 生成的背景。')
    expect(
      (screen.getByTestId('creation-my-role-background') as HTMLInputElement).value
    ).toBe('技术负责人')

    fireEvent.click(screen.getByTestId('creation-save-background'))
    expect(mutations.save.mutate).toHaveBeenCalledWith(
      {
        envId: 'project_env:c1',
        stage: 'background',
        data: { text: 'AI 生成的背景。', my_role: '技术负责人' },
      },
      expect.any(Object)
    )

    // 保存成功（draft 已写回）→ 推进到第 2 框（技术栈）
    rerenderWithDraft()
    expect(screen.getByTestId('creation-editor-tech_stack')).toBeInTheDocument()
    expect(screen.getByTestId('creation-revisit-background')).toBeInTheDocument()
  })

  it('resumes at the third box when two boxes are already confirmed (断点续作)', () => {
    setup(
      draftWith({
        background: { text: '已确认背景。' },
        tech_stack: { cards: [], paragraph: '已确认技术背景段落。' },
      })
    )

    expect(screen.getByTestId('creation-editor-tuning_process')).toBeInTheDocument()
    expect(screen.queryByTestId('creation-editor-background')).not.toBeInTheDocument()
    expect(screen.getByTestId('creation-revisit-background')).toBeInTheDocument()
    expect(screen.getByTestId('creation-revisit-tech_stack')).toBeInTheDocument()
  })

  it('a failed generate shows the reason-mapped error without dropping confirmed boxes', async () => {
    setup(draftWith({ background: { text: '已确认背景。' } }))
    // 空技术栈框挂载会自动发起一次生成，等它收尾再编排失败流
    await act(async () => {})
    mockGenerateStream.mockClear()

    rejectWith(mockGenerateStream, new LlmStreamEventError('model_timeout'))
    fireEvent.click(screen.getByTestId('creation-generate-tech_stack'))
    await act(async () => {})

    expect(screen.getByTestId('creation-tech-error').textContent).toContain(
      'projectEnvs.creation.errorTimeout'
    )
    // 已确认框原样保留
    expect(screen.getByTestId('creation-revisit-background')).toBeInTheDocument()
  })

  it('revisit reopens a confirmed box with its saved text', () => {
    setup(draftWith({ background: { text: '已确认背景。' }, tech_stack: { paragraph: '段落。' } }))

    fireEvent.click(screen.getByTestId('creation-revisit-background'))
    expect(screen.getByTestId('creation-editor-background')).toBeInTheDocument()
    expect(
      (screen.getByTestId('creation-text-background') as HTMLTextAreaElement).value
    ).toBe('已确认背景。')
    // 其他未确认框仍可自由跳转
    expect(screen.getByTestId('creation-jump-problems_solutions')).toBeInTheDocument()
  })

  it('caps the text box input per stage: 5000 for generic_paragraph, 8000 otherwise', () => {
    // 第 1 框（background）为普通文本框
    setup(draftWith({}))
    expect(
      (screen.getByTestId('creation-text-background') as HTMLTextAreaElement).getAttribute(
        'maxlength'
      )
    ).toBe('8000')

    // 四框已确认 → 第五框（通用开头结尾）上限 5000（后端分框字符上限）
    vi.clearAllMocks()
    setup(
      draftWith({
        background: { text: '背景。' },
        tech_stack: { paragraph: '段落。' },
        tuning_process: { text: '调优。' },
        problems_solutions: { text: '问题。' },
      })
    )
    expect(
      (
        screen.getByTestId('creation-text-generic_paragraph') as HTMLTextAreaElement
      ).getAttribute('maxlength')
    ).toBe('5000')
  })

  it('flags a box with an in-flight background generate and reattaches on mount', () => {
    const held = heldStream<never>([
      { type: 'begin', action: 'generate', started_at_ms: Date.now(), replayed: true, tokens_so_far: 3 },
    ])
    mockGenerateStream.mockImplementation((...args: unknown[]) => {
      const opts = args[args.length - 1] as { onEvent: (e: LlmStreamEvent<never>) => void }
      return held.run(opts.onEvent)
    })
    setup(draftWith({}, ['background']))

    // 行内「后台在途」转圈 + 挂载即 attach_only 续看
    expect(screen.getByTestId('creation-box-running-background')).toBeInTheDocument()
    expect(mockGenerateStream).toHaveBeenCalledWith(
      'project_env:c1',
      'background',
      expect.objectContaining({ attachOnly: true }),
    )
    expect(screen.getByTestId('creation-progress-background')).toBeInTheDocument()
  })

  it('shows the final page with five-box summary when all boxes are confirmed', () => {
    setup(
      draftWith({
        background: { text: '背景。' },
        tech_stack: {
          paragraph: '技术背景段落。',
          cards: [{ name: 'Redis', kind: 'cache', selected: true }],
        },
        tuning_process: { text: '调优。' },
        problems_solutions: { text: '问题。' },
        generic_paragraph: { text: '通用开头结尾。' },
      })
    )

    expect(screen.getByTestId('creation-final')).toBeInTheDocument()
    expect(screen.getByTestId('creation-summary-background').textContent).toContain('背景。')
    expect(screen.getByTestId('creation-summary-tech_stack').textContent).toContain('技术背景段落。')
    expect(
      (screen.getByTestId('creation-my-role') as HTMLInputElement).value
    ).toBe('系统架构师')
  })

  it('finalizes with the edited my_role and calls onFinalized', () => {
    const { mutations, onFinalized } = setup(
      draftWith({
        background: { text: '背景。' },
        tech_stack: { paragraph: '段落。' },
        tuning_process: { text: '调优。' },
        problems_solutions: { text: '问题。' },
        generic_paragraph: { text: '通用。' },
      })
    )

    fireEvent.change(screen.getByTestId('creation-my-role'), {
      target: { value: '技术总监' },
    })
    fireEvent.click(screen.getByTestId('creation-finalize'))

    expect(mutations.finalize.mutate).toHaveBeenCalledWith(
      { envId: 'project_env:c1', myRole: '技术总监' },
      expect.any(Object)
    )
    act(() => {
      const options = mutations.finalize.mutate.mock.calls[0][1] as {
        onSuccess: (result: { job_id: string }) => void
      }
      options.onSuccess({ job_id: 'job-1' })
    })
    expect(onFinalized).toHaveBeenCalledTimes(1)
  })

  // --- 提示词输入（CreationBoxEditor 经由 CreationModeStep 覆盖） ---

  it('carries the trimmed prompt on generate/save and omits the key when empty', async () => {
    const { mutations } = setup(draftWith({}))

    // 空输入：请求体无 prompt 键（与旧断言全等的口径）
    replyWith(mockGenerateStream, [], undefined as never)
    fireEvent.click(screen.getByTestId('creation-generate-background'))
    await act(async () => {})
    expect(mockGenerateStream.mock.calls[0].slice(0, 2)).toEqual([
      'project_env:c1',
      'background',
    ])
    expect(mockGenerateStream.mock.calls[0][2].prompt).toBeUndefined()

    fireEvent.change(screen.getByTestId('creation-prompt-background'), {
      target: { value: '  多写量化指标  ' },
    })
    replyWith(mockGenerateStream, [], undefined as never)
    fireEvent.click(screen.getByTestId('creation-generate-background'))
    await act(async () => {})
    expect(mockGenerateStream.mock.calls[1][2]).toMatchObject({
      prompt: '多写量化指标',
    })

    fireEvent.change(screen.getByTestId('creation-text-background'), {
      target: { value: '背景。' },
    })
    fireEvent.click(screen.getByTestId('creation-save-background'))
    expect(mutations.save.mutate).toHaveBeenCalledWith(
      {
        envId: 'project_env:c1',
        stage: 'background',
        data: { text: '背景。', my_role: '系统架构师', prompt: '多写量化指标' },
      },
      expect.any(Object)
    )
  })

  it('prefills the prompt from a saved draft on revisit (续作/返回修改回填)', () => {
    const { mutations } = setup(
      draftWith({ background: { text: '已确认背景。', prompt: '框内提示词' } })
    )

    fireEvent.click(screen.getByTestId('creation-revisit-background'))
    const promptBox = screen.getByTestId('creation-prompt-background') as HTMLTextAreaElement
    expect(promptBox.value).toBe('框内提示词')
    expect(promptBox.getAttribute('maxlength')).toBe('2000')

    // 清空再保存：输入即真相，data 无 prompt 键
    fireEvent.change(promptBox, { target: { value: '' } })
    fireEvent.click(screen.getByTestId('creation-save-background'))
    const arg = mutations.save.mutate.mock.calls[0][0] as { data: Record<string, unknown> }
    expect('prompt' in arg.data).toBe(false)
  })

  it('prefills the tech-stack prompt from a saved draft', () => {
    setup(
      draftWith({
        background: { text: '已确认背景。' },
        tech_stack: {
          cards: [{ name: 'Redis', kind: 'cache', selected: true }],
          paragraph: '技术段落。',
          prompt: '偏好多线程组件',
        },
      })
    )

    fireEvent.click(screen.getByTestId('creation-revisit-tech_stack'))
    expect(
      (screen.getByTestId('creation-prompt-tech_stack') as HTMLTextAreaElement).value
    ).toBe('偏好多线程组件')
  })

  it('shows the prompt_too_long branch message when the stream errors', async () => {
    setup(draftWith({}))

    rejectWith(mockGenerateStream, new LlmStreamEventError('prompt_too_long'))
    fireEvent.click(screen.getByTestId('creation-generate-background'))
    await act(async () => {})

    expect(
      screen.getByTestId('creation-generate-error-background').textContent
    ).toContain('projectEnvs.creation.errorPromptTooLong')
  })

  it('disables the prompt box and action buttons while a generate is in flight', () => {
    const held = heldStream<never>([{ type: 'stage', stage: 'waiting' }])
    mockGenerateStream.mockImplementation((...args: unknown[]) => {
      const opts = args[args.length - 1] as { onEvent: (e: LlmStreamEvent<never>) => void }
      return held.run(opts.onEvent)
    })
    setup(draftWith({}))

    fireEvent.click(screen.getByTestId('creation-generate-background'))
    // 有文本本可保存，但 generate 进行中 → prompt 输入与两个动作按钮全部禁用
    fireEvent.change(screen.getByTestId('creation-text-background'), {
      target: { value: '背景。' },
    })
    expect(screen.getByTestId('creation-prompt-background')).toBeDisabled()
    expect(screen.getByTestId('creation-generate-background')).toBeDisabled()
    expect(screen.getByTestId('creation-save-background')).toBeDisabled()
  })
})
