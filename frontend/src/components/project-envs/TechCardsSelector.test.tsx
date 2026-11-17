import { render, screen, fireEvent, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { TechCardsSelector } from './TechCardsSelector'
import { useSaveCreationBox } from '@/lib/hooks/use-project-envs'
import type { LlmStreamEvent } from '@/lib/api/sse'
import { LlmStreamEventError } from '@/lib/api/sse'
import { heldStream, scriptedStream, scriptedStreamError } from '@/test/scripted-stream'
import type { ProjectEnvTechCard } from '@/lib/types/api'

// t() is mocked globally in setup.ts (returns the key string)

vi.mock('@/lib/hooks/use-project-envs', () => ({
  useSaveCreationBox: vi.fn(),
}))

// 保存仍走 mutation；流式四动作直接调 projectEnvsApi.*Stream → 整体 mock 掉
vi.mock('@/lib/api/project-envs', () => ({
  projectEnvsApi: {
    generateCreationBoxStream: vi.fn(),
    regenerateCreationCardsStream: vi.fn(),
    deriveCreationParagraphStream: vi.fn(),
  },
}))

// refreshCreation 经 useQueryClient 失效查询；无 Provider 环境给桩（其余导出保留，
// query-client.ts 模块初始化需要真 QueryClient）
vi.mock('@tanstack/react-query', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    useQueryClient: () => ({ invalidateQueries: vi.fn() }),
  }
})

const mockSave = vi.mocked(useSaveCreationBox)
const mockGenerateStream = vi.mocked(projectEnvsApi.generateCreationBoxStream)
const mockRegenerateStream = vi.mocked(projectEnvsApi.regenerateCreationCardsStream)
const mockParagraphStream = vi.mocked(projectEnvsApi.deriveCreationParagraphStream)

import { projectEnvsApi } from '@/lib/api/project-envs'

function mutationStub() {
  return { mutate: vi.fn(), isPending: false, reset: vi.fn() }
}

function card(name: string, overrides: Partial<ProjectEnvTechCard> = {}): ProjectEnvTechCard {
  return { name, version: null, kind: 'database', description: '', selected: true, round: 0, ...overrides }
}

const baseCards = () => [
  card('Redis', { version: '7.2', kind: 'cache', description: '缓存' }),
  card('PostgreSQL', { version: '16', kind: 'database' }),
]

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

function holdWith(mock: ReturnType<typeof vi.fn>, events: LlmStreamEvent<never>[] = []) {
  const held = heldStream<never>(events)
  mock.mockImplementation((...args: unknown[]) => {
    const opts = args[args.length - 1] as { onEvent: (e: LlmStreamEvent<never>) => void }
    return held.run(opts.onEvent)
  })
  return held
}

function setup(initialCards: ProjectEnvTechCard[] = [], initialParagraph = '') {
  const save = mutationStub()
  mockSave.mockReturnValue(save as never)
  const onSaved = vi.fn()
  render(
    <TechCardsSelector
      envId="project_env:c1"
      title="技术栈"
      initialCards={initialCards}
      initialParagraph={initialParagraph}
      onSaved={onSaved}
    />
  )
  return { save, onSaved }
}

describe('TechCardsSelector', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockSave.mockReturnValue(mutationStub() as never)
    // 空框挂载会自动发起一次生成（见下用例）；未显式编排流时安静结束
    mockGenerateStream.mockImplementation(() => Promise.resolve({ stage: 'tech_stack' }))
    mockRegenerateStream.mockImplementation(() =>
      Promise.resolve({ cards: [], dropped: 0, rounds_used: 0 }),
    )
    mockParagraphStream.mockImplementation(() => Promise.resolve({ paragraph: '' }))
  })

  it('auto-starts generating the card set when mounted empty, defaults to all selected (空框自动生成)', async () => {
    replyWith(
      mockGenerateStream,
      [
        { type: 'begin', action: 'generate', started_at_ms: Date.now(), replayed: false, tokens_so_far: 0 },
        { type: 'stage', stage: 'waiting' },
        { type: 'delta', content: '技术' },
        { type: 'stage', stage: 'generating' },
      ],
      { stage: 'tech_stack', cards: baseCards(), paragraph: '技术背景描述段落。' },
    )
    setup()

    // 挂载即发起（无需先点生成按钮）：空提示词无 prompt 键，也非 attach_only
    expect(mockGenerateStream).toHaveBeenCalledTimes(1)
    const [id, stage, opts] = mockGenerateStream.mock.calls[0]
    expect(id).toBe('project_env:c1')
    expect(stage).toBe('tech_stack')
    expect(opts.prompt).toBeUndefined()
    expect(opts.attachOnly).toBeUndefined()
    expect(typeof opts.onEvent).toBe('function')

    await act(async () => {})
    const redis = screen.getByRole('button', { name: /Redis/ })
    expect(redis).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('技术背景描述段落。')).toBeInTheDocument()
    // 已选计数 = 2（默认全选）
    expect(screen.getByText('projectEnvs.creation.cardsSelectedCount')).toBeInTheDocument()
  })

  it('deselects a card on click and blocks save when none remain selected', () => {
    setup(baseCards(), '段落。')

    const redis = screen.getByRole('button', { name: /Redis/ })
    fireEvent.click(redis)
    expect(redis).toHaveAttribute('aria-pressed', 'false')

    const postgres = screen.getByRole('button', { name: /PostgreSQL/ })
    fireEvent.click(postgres)
    expect(postgres).toHaveAttribute('aria-pressed', 'false')

    // 全部去勾后保存被禁用
    expect(screen.getByTestId('creation-save-tech_stack')).toBeDisabled()
  })

  it('regenerating with mode=more keeps local selection and flags new cards', async () => {
    setup(baseCards(), '段落。')

    // 去勾 Redis（本地未保存的勾选态）
    fireEvent.click(screen.getByRole('button', { name: /Redis/ }))

    replyWith(
      mockRegenerateStream,
      [{ type: 'stage', stage: 'generating' }],
      {
        cards: [
          ...baseCards().map((c, i) => (i === 0 ? { ...c, selected: true } : c)),
          card('Kafka', { kind: 'framework', round: 1 }),
        ],
        paragraph: null,
        dropped: 0,
        rounds_used: 1,
      },
    )
    fireEvent.click(screen.getByTestId('creation-tech-regenerate'))
    await act(async () => {})

    expect(mockRegenerateStream).toHaveBeenCalledWith(
      'project_env:c1',
      { mode: 'more' },
      expect.anything(),
    )
    // 已选卡 key 不动：本地去勾的 Redis 仍保持去勾
    expect(screen.getByRole('button', { name: /Redis/ })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
    // 新卡带「新」高亮且默认选中
    const kafka = screen.getByRole('button', { name: /Kafka/ })
    expect(kafka).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('tech-card-new')).toBeInTheDocument()
    // 存量卡不带新标
    expect(screen.getAllByTestId('tech-card-new').length).toBe(1)
  })

  it('polish mode refreshes the paragraph', async () => {
    setup(baseCards(), '旧段落。')

    replyWith(
      mockRegenerateStream,
      [{ type: 'stage', stage: 'generating' }],
      { cards: baseCards(), paragraph: '美化后的新段落。', dropped: 0, rounds_used: 2 },
    )
    fireEvent.click(screen.getByTestId('creation-tech-polish'))
    expect(mockRegenerateStream).toHaveBeenCalledWith(
      'project_env:c1',
      { mode: 'polish' },
      expect.anything(),
    )
    await act(async () => {})

    expect(screen.getByText('美化后的新段落。')).toBeInTheDocument()
    expect(screen.queryByText('旧段落。')).not.toBeInTheDocument()
  })

  it('sync paragraph derives from the selected cards only', async () => {
    setup(baseCards(), '段落。')

    fireEvent.click(screen.getByRole('button', { name: /Redis/ }))
    replyWith(
      mockParagraphStream,
      [{ type: 'stage', stage: 'generating' }],
      { paragraph: '同步后的段落。' },
    )
    fireEvent.click(screen.getByTestId('creation-tech-sync'))

    expect(mockParagraphStream).toHaveBeenCalledWith(
      'project_env:c1',
      { cards: [expect.objectContaining({ name: 'PostgreSQL' })] },
      expect.anything(),
    )
    await act(async () => {})
    expect(screen.getByText('同步后的段落。')).toBeInTheDocument()
  })

  it('saves all cards with their selection flags plus the current paragraph', () => {
    const { save, onSaved } = setup(baseCards(), '待保存段落。')

    fireEvent.click(screen.getByRole('button', { name: /Redis/ }))
    fireEvent.click(screen.getByTestId('creation-save-tech_stack'))

    expect(save.mutate).toHaveBeenCalledWith(
      {
        envId: 'project_env:c1',
        stage: 'tech_stack',
        data: {
          cards: [
            expect.objectContaining({ name: 'Redis', selected: false }),
            expect.objectContaining({ name: 'PostgreSQL', selected: true }),
          ],
          paragraph: '待保存段落。',
        },
      },
      expect.any(Object),
    )
    act(() => {
      const options = save.mutate.mock.calls[0][1] as { onSuccess: () => void }
      options.onSuccess()
    })
    expect(onSaved).toHaveBeenCalledTimes(1)
  })

  it('renders the empty hint with save/polish/sync disabled when no cards exist (空列表边界)', async () => {
    setup([], '')
    // 等挂载自动生成的默认流收尾，按钮回到可用态再断言
    await act(async () => {})

    expect(screen.getByText('projectEnvs.creation.techEmptyHint')).toBeInTheDocument()
    expect(screen.getByTestId('creation-generate-tech_stack')).toBeEnabled()
    expect(screen.getByTestId('creation-tech-polish')).toBeDisabled()
    expect(screen.getByTestId('creation-tech-sync')).toBeDisabled()
    expect(screen.getByTestId('creation-save-tech_stack')).toBeDisabled()
  })

  it('shows the rounds-exceeded branch message when the stream errors with regen_rounds_exceeded', async () => {
    setup(baseCards(), '段落。')

    rejectWith(
      mockRegenerateStream,
      new LlmStreamEventError('regen_rounds_exceeded', '上限'),
    )
    fireEvent.click(screen.getByTestId('creation-tech-regenerate'))
    await act(async () => {})

    expect(screen.getByTestId('creation-tech-error').textContent).toContain(
      'projectEnvs.creation.errorRoundsExceeded'
    )
  })

  it('attaches to an in-flight background generate on mount (attach_only 续看)', () => {
    mockSave.mockReturnValue(mutationStub() as never)
    holdWith(mockGenerateStream, [
      { type: 'begin', action: 'generate', started_at_ms: Date.now(), replayed: true, tokens_so_far: 5 },
    ])
    render(
      <TechCardsSelector
        envId="project_env:c1"
        title="技术栈"
        initialCards={[]}
        initialParagraph=""
        initiallyRunning
        onSaved={vi.fn()}
      />
    )

    expect(mockGenerateStream).toHaveBeenCalledWith(
      'project_env:c1',
      'tech_stack',
      expect.objectContaining({ attachOnly: true }),
    )
    // 在途：进度面板出现（挂起流不完成）
    expect(screen.getByTestId('creation-progress-tech_stack')).toBeInTheDocument()
  })

  // --- 提示词输入（prompt：随四类动作携带，空输入无键） ---

  it('carries the trimmed prompt on regenerate/sync/save and omits the key when empty', async () => {
    const { save } = setup(baseCards(), '段落。')

    // 空输入：请求体无 prompt 键（与旧断言全等的口径）；动作间等流收尾再点下一个
    replyWith(mockRegenerateStream, [], undefined as never)
    replyWith(mockParagraphStream, [], undefined as never)
    fireEvent.click(screen.getByTestId('creation-tech-regenerate'))
    await act(async () => {})
    expect(mockRegenerateStream.mock.calls[0][1]).toEqual({ mode: 'more' })
    fireEvent.click(screen.getByTestId('creation-tech-sync'))
    await act(async () => {})
    expect(mockParagraphStream.mock.calls[0][1]).toEqual({
      cards: [
        expect.objectContaining({ name: 'Redis' }),
        expect.objectContaining({ name: 'PostgreSQL' }),
      ],
    })

    fireEvent.change(screen.getByTestId('creation-prompt-tech_stack'), {
      target: { value: '  偏好多线程组件  ' },
    })
    replyWith(mockRegenerateStream, [], undefined as never)
    fireEvent.click(screen.getByTestId('creation-tech-polish'))
    await act(async () => {})
    expect(mockRegenerateStream.mock.calls[1][1]).toEqual({
      mode: 'polish',
      prompt: '偏好多线程组件',
    })
    replyWith(mockParagraphStream, [], undefined as never)
    fireEvent.click(screen.getByTestId('creation-tech-sync'))
    await act(async () => {})
    expect(mockParagraphStream.mock.calls[1][1]).toMatchObject({
      prompt: '偏好多线程组件',
    })
    fireEvent.click(screen.getByTestId('creation-save-tech_stack'))
    expect(save.mutate.mock.calls[0][0]).toMatchObject({
      envId: 'project_env:c1',
      stage: 'tech_stack',
      data: expect.objectContaining({ prompt: '偏好多线程组件' }),
    })
  })

  it('carries the prompt on the first generate and caps input at 2000 chars with helper', async () => {
    setup()
    // 空框挂载已自动发起过一次无提示词生成，清计数后断言手动路径
    await act(async () => {})
    mockGenerateStream.mockClear()
    replyWith(mockGenerateStream, [], undefined as never)

    const promptBox = screen.getByTestId('creation-prompt-tech_stack') as HTMLTextAreaElement
    expect(promptBox.getAttribute('maxlength')).toBe('2000')
    expect(screen.getByText('projectEnvs.creation.promptHint')).toBeInTheDocument()

    fireEvent.change(promptBox, { target: { value: '强调云原生' } })
    fireEvent.click(screen.getByTestId('creation-generate-tech_stack'))
    const [id, stage, opts] = mockGenerateStream.mock.calls[0]
    expect(id).toBe('project_env:c1')
    expect(stage).toBe('tech_stack')
    expect(opts).toMatchObject({ prompt: '强调云原生' })
  })

  it('prefills the prompt from initialPrompt and disables it while busy', () => {
    mockSave.mockReturnValue(mutationStub() as never)
    holdWith(mockRegenerateStream)
    render(
      <TechCardsSelector
        envId="project_env:c1"
        title="技术栈"
        initialCards={baseCards()}
        initialParagraph="段落。"
        initialPrompt="框内提示词"
        onSaved={vi.fn()}
      />
    )

    expect(
      (screen.getByTestId('creation-prompt-tech_stack') as HTMLTextAreaElement).value
    ).toBe('框内提示词')

    // 动作在途（流挂起）→ 输入与动作按钮禁用
    fireEvent.click(screen.getByTestId('creation-tech-regenerate'))
    expect(screen.getByTestId('creation-prompt-tech_stack')).toBeDisabled()
    expect(screen.getByTestId('creation-tech-regenerate')).toBeDisabled()
    expect(screen.getByTestId('creation-save-tech_stack')).toBeDisabled()
  })
})
