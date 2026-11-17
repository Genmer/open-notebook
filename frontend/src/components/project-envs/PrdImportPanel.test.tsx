import { render, screen, fireEvent, cleanup, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest'
import { PrdImportPanel } from './PrdImportPanel'
import { useProjectEnvs } from '@/lib/hooks/use-project-envs'
import { useModels } from '@/lib/hooks/use-models'
import { projectEnvsApi } from '@/lib/api/project-envs'
import type { LlmStreamEvent } from '@/lib/api/sse'
import { LlmStreamHttpError } from '@/lib/api/sse'
import { heldStream, scriptedStream, scriptedStreamError } from '@/test/scripted-stream'
import type { PrdParseResponse } from '@/lib/types/api'

import { inferDefaultPeriod } from '@/lib/utils/project-env-time'

// t() is mocked globally in setup.ts (returns the key string)

vi.mock('@/lib/hooks/use-project-envs', () => ({
  useProjectEnvs: vi.fn(),
}))

vi.mock('@/lib/hooks/use-models', () => ({
  useModels: vi.fn(),
}))

// 解析改走流式端点（断连即取消）：mock 掉，不真开 fetch
vi.mock('@/lib/api/project-envs', () => ({
  projectEnvsApi: {
    parsePrdStream: vi.fn(),
  },
}))

const mockParseStream = vi.mocked(projectEnvsApi.parsePrdStream)

// jsdom 缺少 Pointer Capture API，Radix Select 点选 option 时会抛
// hasPointerCapture is not a function（测试环境补齐，不影响断言）
beforeAll(() => {
  window.HTMLElement.prototype.hasPointerCapture = vi.fn(() => false)
  window.HTMLElement.prototype.setPointerCapture = vi.fn()
  window.HTMLElement.prototype.releasePointerCapture = vi.fn()
})

vi.mock('./TimeRangeField', () => ({
  // Interactive stub: displays current value and clicking injects via onChange.
  TimeRangeField: ({
    value,
    onChange,
  }: {
    value: { start: string; end: string }
    onChange: (value: { start: string; end: string }) => void
  }) => (
    <div>
      <span data-testid="period-start-val">{value.start}</span>
      <span data-testid="period-end-val">{value.end}</span>
      <button
        type="button"
        data-testid="period-stub"
        onClick={() => onChange({ start: '2025.02', end: '2025.09' })}
      >
        period
      </button>
    </div>
  ),
}))

vi.mock('@/components/ruankao/IndustryCombobox', () => ({
  IndustryCombobox: ({ value }: { value: string }) => (
    <div data-testid="industry-stub">{value}</div>
  ),
}))

function parseResponse(
  overrides: Partial<PrdParseResponse['draft']> = {}
): PrdParseResponse {
  return {
    draft: {
      name: '物流 TMS 系统',
      period_start: '2025.02',
      period_end: '2025.09',
      industry: '物流行业',
      keywords: ['TMS', '物流'],
      background: 'PRD 抽取的项目背景。',
      tech_background: 'PRD 抽取的技术栈。',
      tuning_process: '',
      problems_solutions: '',
      my_role: '',
      ...overrides,
    },
    omitted: [],
    input_truncated: false,
    extracted_chars: 100,
  }
}

const STREAM_EVENTS: LlmStreamEvent<never>[] = [
  { type: 'begin', action: 'prd_parse', started_at_ms: Date.now(), replayed: false, tokens_so_far: 0 },
  { type: 'stage', stage: 'waiting' },
  { type: 'stage', stage: 'generating' },
]

function setupPanel(
  envs: { name: string }[] = [],
  models: { id: string; name?: string; type?: string }[] = []
) {
  vi.mocked(useProjectEnvs).mockReturnValue({ data: envs } as never)
  vi.mocked(useModels).mockReturnValue({ data: models } as never)
  const onConfirmReal = vi.fn()
  const onConfirmMock = vi.fn()
  const onGenerateReal = vi.fn()
  const onGenerateMock = vi.fn()
  const view = render(
    <PrdImportPanel
      createPending={false}
      mockPending={false}
      onConfirmReal={onConfirmReal}
      onConfirmMock={onConfirmMock}
      onGenerateReal={onGenerateReal}
      onGenerateMock={onGenerateMock}
      onBack={vi.fn()}
    />
  )
  return { view, onConfirmReal, onConfirmMock, onGenerateReal, onGenerateMock }
}

function typeText(value: string) {
  fireEvent.change(screen.getByLabelText('projectEnvs.prdImport.textLabel'), {
    target: { value },
  })
}

function attachFile(name: string) {
  const input = screen.getByTestId('prd-file-input') as HTMLInputElement
  const file = new File(['PRD bytes'], name, { type: 'text/plain' })
  Object.defineProperty(input, 'files', { value: [file] })
  fireEvent.change(input)
}

/** 流正常完成：点击解析 → 事件放完 → complete 进预览 */
async function parseWith(result: PrdParseResponse) {
  mockParseStream.mockImplementation((form, onEvent) =>
    scriptedStream(STREAM_EVENTS as LlmStreamEvent<PrdParseResponse>[], result)(onEvent),
  )
  fireEvent.click(screen.getByTestId('prd-parse-submit'))
  await act(async () => {})
}

/** 流挂起：完成时机由用例掌控（解析中/取消/竞态用例） */
function holdParse(initial: LlmStreamEvent<never>[] = STREAM_EVENTS) {
  const held = heldStream<PrdParseResponse>(initial as LlmStreamEvent<PrdParseResponse>[])
  mockParseStream.mockImplementation((_form, onEvent) => held.run(onEvent))
  return held
}

/** 流前 HTTP 错误（对应旧同步端点 422 分流） */
function rejectParse(error: unknown) {
  mockParseStream.mockImplementation((_form, onEvent) =>
    scriptedStreamError<PrdParseResponse>(error)(onEvent),
  )
}

describe('PrdImportPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })
  afterEach(cleanup)

  it('disables parse and hints when input is empty or both given', async () => {
    setupPanel()
    const parseButton = screen.getByTestId('prd-parse-submit') as HTMLButtonElement
    expect(parseButton.disabled).toBe(true)
    expect(screen.getByTestId('prd-inputs-hint').textContent).toBe(
      'projectEnvs.prdImport.emptyInputsHint'
    )

    typeText('PRD 文本')
    expect(parseButton.disabled).toBe(false)
    expect(screen.queryByTestId('prd-inputs-hint')).toBeNull()

    attachFile('a.txt')
    expect(parseButton.disabled).toBe(true)
    expect(screen.getByTestId('prd-inputs-hint').textContent).toBe(
      'projectEnvs.prdImport.bothInputsHint'
    )
    expect(mockParseStream).not.toHaveBeenCalled()
  })

  it('sends pasted text as FormData and shows parsing with cancel', async () => {
    setupPanel()
    holdParse()
    typeText('  PRD 文本  ')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))

    expect(mockParseStream).toHaveBeenCalledTimes(1)
    const form = mockParseStream.mock.calls[0][0] as FormData
    expect(form.get('text')).toBe('PRD 文本')
    expect(screen.getByTestId('prd-parsing').textContent).toBe(
      'projectEnvs.prdImport.parsing'
    )
    // 解析中不能再提交
    expect(screen.queryByTestId('prd-parse-submit')).toBeNull()

    fireEvent.click(
      screen.getByRole('button', { name: 'projectEnvs.prdImport.parseCancel' })
    )
    expect(screen.getByTestId('prd-parse-submit')).toBeTruthy()
  })

  it('a late success after cancel does not flip the UI into preview (token fence)', async () => {
    setupPanel()
    const held = holdParse()
    typeText('PRD 文本')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    fireEvent.click(
      screen.getByRole('button', { name: 'projectEnvs.prdImport.parseCancel' })
    )

    // 取消后迟到回包：token 已失配，不进预览
    await act(async () => {
      held.resolve(parseResponse())
    })
    expect(screen.queryByTestId('prd-name-input')).toBeNull()
    expect(screen.getByTestId('prd-parse-submit')).toBeTruthy()
  })

  it('re-parsing after a cancel can still succeed and enter preview', async () => {
    setupPanel()
    holdParse()
    typeText('PRD 文本')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    fireEvent.click(
      screen.getByRole('button', { name: 'projectEnvs.prdImport.parseCancel' })
    )

    // 取消后重新解析：第二次流（新 token）正常进预览
    const held2 = holdParse()
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    expect(mockParseStream).toHaveBeenCalledTimes(2)
    await act(async () => {
      held2.resolve(parseResponse())
    })

    expect(screen.getByText('projectEnvs.prdImport.previewTitle')).toBeTruthy()
    expect(screen.getByTestId('prd-name-input')).toBeTruthy()
  })

  it('real confirm stays blocked while a required field is emptied', async () => {
    setupPanel()
    typeText('PRD 文本')
    await parseWith(parseResponse())

    const confirm = screen.getByTestId('prd-confirm-real') as HTMLButtonElement
    expect(confirm.disabled).toBe(false) // 解析结果四必填齐全

    fireEvent.change(screen.getByTestId('prd-name-input'), {
      target: { value: '' },
    })
    expect(confirm.disabled).toBe(true) // name 清空后必填拦截
  })

  it('preview marks omitted fields with the warn hint and sets default role', async () => {
    setupPanel()
    typeText('PRD 文本')
    const result = parseResponse({ my_role: '', tuning_process: '' })
    result.omitted = ['my_role', 'period_start', 'tuning_process']
    await parseWith(result)

    expect(screen.getByText('projectEnvs.prdImport.previewTitle')).toBeTruthy()
    // 未提供的真实缺省字段（my_role）自动应用默认值，不显示警告标签
    expect(screen.queryByTestId('prd-omitted-my_role')).toBeNull()
    expect(
      (screen.getByTestId('prd-field-my_role') as HTMLTextAreaElement).value
    ).toBe('系统架构师')
    expect(screen.getByTestId('prd-omitted-period_start')).toBeTruthy()
    expect(screen.getByTestId('prd-omitted-tuning_process')).toBeTruthy()
    expect(screen.queryByTestId('prd-omitted-background')).toBeNull()
  })

  it('real confirm carries parsed keywords and the default role, never scale/industry', async () => {
    const { onConfirmReal } = setupPanel()
    typeText('PRD 文本')
    await parseWith(
      parseResponse({
        period_start: '',
        period_end: '',
        tuning_process: '',
        problems_solutions: '',
        my_role: '',
      })
    )

    const confirm = screen.getByTestId('prd-confirm-real') as HTMLButtonElement
    // PRD 未给周期自动回填推荐时间，显示温和提示
    expect(screen.getByTestId('prd-period-inferred-hint')).toBeTruthy()
    expect(screen.getByTestId('prd-period-inferred-hint').textContent).toBe(
      'projectEnvs.prdImport.periodInferredHint'
    )
    expect(confirm.disabled).toBe(false)

    fireEvent.click(screen.getByTestId('period-stub'))
    expect(confirm.disabled).toBe(false)
    expect(screen.queryByTestId('prd-period-inferred-hint')).toBeNull()
    // 默认预填系统架构师，此时不展示留空提示
    expect(screen.queryByTestId('prd-role-default-hint')).toBeNull()
    // 若手动清空输入框，才提示默认值兜底
    fireEvent.change(screen.getByTestId('prd-field-my_role'), {
      target: { value: '' },
    })
    expect(screen.getByTestId('prd-role-default-hint').textContent).toBe(
      'projectEnvs.prdImport.roleDefaultHint'
    )
    fireEvent.click(confirm)

    expect(onConfirmReal).toHaveBeenCalledTimes(1)
    const payload = onConfirmReal.mock.calls[0][0] as Record<string, unknown>
    expect(payload).toMatchObject({
      name: '物流 TMS 系统',
      period_start: '2025.02',
      period_end: '2025.09',
      keywords: ['TMS', '物流'],
      tuning_process: null,
      problems_solutions: null,
      // PRD 未给角色 → 默认系统架构师（可改）
      my_role: '系统架构师',
    })
    expect('scale' in payload).toBe(false)
    expect('industry' in payload).toBe(false)
  })

  it('real confirm keeps a hand-edited role over the default', async () => {
    const { onConfirmReal } = setupPanel()
    typeText('PRD 文本')
    await parseWith(parseResponse({ my_role: '' }))

    fireEvent.change(screen.getByTestId('prd-field-my_role'), {
      target: { value: '技术总监' },
    })
    expect(screen.queryByTestId('prd-role-default-hint')).toBeNull()
    fireEvent.click(screen.getByTestId('prd-confirm-real'))

    const payload = onConfirmReal.mock.calls[0][0] as Record<string, unknown>
    expect(payload.my_role).toBe('技术总监')
  })

  it('mock confirm requires 2-8 keywords and sends prd_seed with empties dropped', async () => {
    const { onConfirmMock } = setupPanel()
    typeText('PRD 文本')
    fireEvent.click(screen.getByTestId('prd-mode-mock'))
    await parseWith(
      parseResponse({
        keywords: [],
        tuning_process: '',
        problems_solutions: '',
        my_role: '',
      })
    )

    fireEvent.click(screen.getByTestId('period-stub'))
    const confirm = screen.getByTestId('prd-confirm-mock') as HTMLButtonElement

    // 从 0 补到 2 个关键词：占位符输入框敲入并回车（节点复用，引用可跨渲染持有）
    const keywordBox = screen.getByPlaceholderText('projectEnvs.mockKeywordsPlaceholder')
    fireEvent.change(keywordBox, { target: { value: 'TMS' } })
    fireEvent.keyDown(keywordBox, { key: 'Enter' })
    expect(confirm.disabled).toBe(true) // 只有 1 个关键词

    fireEvent.change(keywordBox, { target: { value: '运输调度' } })
    fireEvent.keyDown(keywordBox, { key: 'Enter' })
    expect(confirm.disabled).toBe(false)

    fireEvent.click(confirm)
    expect(onConfirmMock).toHaveBeenCalledTimes(1)
    const payload = onConfirmMock.mock.calls[0][0] as {
      keywords: string[]
      prd_seed: Record<string, string>
    }
    expect(payload.keywords).toEqual(['TMS', '运输调度'])
    // 空叙述字段（如 tuning_process/problems_solutions）剔出 seed，默认角色则保留
    expect(Object.keys(payload.prd_seed).sort()).toEqual([
      'background',
      'my_role',
      'tech_background',
    ])
    expect(payload.prd_seed.my_role).toBe('系统架构师')
    expect(payload.prd_seed.background).toBe('PRD 抽取的项目背景。')
  })

  it('warns (without blocking) when an env with the same name exists', async () => {
    const { onConfirmReal } = setupPanel([{ name: '物流 TMS 系统' }])
    typeText('PRD 文本')
    await parseWith(parseResponse())

    expect(screen.getByTestId('prd-name-exists').textContent).toBe(
      'projectEnvs.prdImport.nameExists'
    )
    fireEvent.click(screen.getByTestId('period-stub'))
    const confirm = screen.getByTestId('prd-confirm-real') as HTMLButtonElement
    expect(confirm.disabled).toBe(false) // 轻提示不硬拦
    fireEvent.click(confirm)
    expect(onConfirmReal).toHaveBeenCalledTimes(1)
  })

  it('shows the truncation warning banner when input was truncated', async () => {
    setupPanel()
    typeText('PRD 文本')
    const result = parseResponse()
    result.input_truncated = true
    await parseWith(result)

    expect(screen.getByTestId('prd-truncated-warning').textContent).toBe(
      'projectEnvs.prdImport.truncatedWarning'
    )
  })

  it('auto-fills inferDefaultPeriod and shows hint when PRD returns empty period', async () => {
    setupPanel()
    typeText('PRD 文本')
    await parseWith(parseResponse({ period_start: '', period_end: '' }))

    const expected = inferDefaultPeriod()
    expect(screen.getByTestId('period-start-val').textContent).toBe(expected.start)
    expect(screen.getByTestId('period-end-val').textContent).toBe(expected.end)
    expect(screen.getByTestId('prd-period-inferred-hint').textContent).toBe(
      'projectEnvs.prdImport.periodInferredHint'
    )
  })

  it('auto-fills inferDefaultPeriod and shows hint when PRD returns span outside 6-10 months (R2)', async () => {
    setupPanel()
    typeText('PRD 文本')
    // 3 months span (violates R2)
    await parseWith(parseResponse({ period_start: '2024.01', period_end: '2024.03' }))

    const expected = inferDefaultPeriod()
    expect(screen.getByTestId('period-start-val').textContent).toBe(expected.start)
    expect(screen.getByTestId('period-end-val').textContent).toBe(expected.end)
    expect(screen.getByTestId('prd-period-inferred-hint')).toBeTruthy()
  })

  it('auto-fills inferDefaultPeriod and shows hint when PRD returns end within 13 months (R3)', async () => {
    setupPanel()
    typeText('PRD 文本')
    // End month within last 13 months
    const now = new Date()
    const currentMonth = `${now.getFullYear()}.${String(now.getMonth() + 1).padStart(2, '0')}`
    await parseWith(parseResponse({ period_start: '2025.01', period_end: currentMonth }))

    const expected = inferDefaultPeriod()
    expect(screen.getByTestId('period-start-val').textContent).toBe(expected.start)
    expect(screen.getByTestId('period-end-val').textContent).toBe(expected.end)
    expect(screen.getByTestId('prd-period-inferred-hint')).toBeTruthy()
  })

  it('auto-fills inferDefaultPeriod and shows hint when PRD returns inverted period (R1)', async () => {
    setupPanel()
    typeText('PRD 文本')
    await parseWith(parseResponse({ period_start: '2025.09', period_end: '2025.02' }))

    const expected = inferDefaultPeriod()
    expect(screen.getByTestId('period-start-val').textContent).toBe(expected.start)
    expect(screen.getByTestId('period-end-val').textContent).toBe(expected.end)
    expect(screen.getByTestId('prd-period-inferred-hint')).toBeTruthy()
  })

  it('retains compliant period from PRD and does not show inferred hint', async () => {
    setupPanel()
    typeText('PRD 文本')
    // Legal 7-month period ended 2 years ago
    await parseWith(parseResponse({ period_start: '2023.01', period_end: '2023.07' }))

    expect(screen.getByTestId('period-start-val').textContent).toBe('2023.01')
    expect(screen.getByTestId('period-end-val').textContent).toBe('2023.07')
    expect(screen.queryByTestId('prd-period-inferred-hint')).toBeNull()
  })

  // 生成素材双按钮（创造模式入口）：真实/模拟 × 创建并验证/生成素材 四态
  it('real generate button fires onGenerateReal with the same payload shape as confirm', async () => {
    const { onConfirmReal, onGenerateReal } = setupPanel()
    typeText('PRD 文本')
    await parseWith(parseResponse())

    fireEvent.click(screen.getByTestId('prd-generate-real'))

    expect(onGenerateReal).toHaveBeenCalledTimes(1)
    expect(onConfirmReal).not.toHaveBeenCalled()
    const payload = onGenerateReal.mock.calls[0][0] as Record<string, unknown>
    expect(payload).toMatchObject({
      name: '物流 TMS 系统',
      keywords: ['TMS', '物流'],
      my_role: '系统架构师',
    })
  })

  it('mock generate button fires onGenerateMock with the prd_seed payload', async () => {
    const { onConfirmMock, onGenerateMock } = setupPanel()
    typeText('PRD 文本')
    fireEvent.click(screen.getByTestId('prd-mode-mock'))
    await parseWith(parseResponse())

    fireEvent.click(screen.getByTestId('prd-generate-mock'))

    expect(onGenerateMock).toHaveBeenCalledTimes(1)
    expect(onConfirmMock).not.toHaveBeenCalled()
    const payload = onGenerateMock.mock.calls[0][0] as {
      prd_seed: Record<string, string>
    }
    expect(payload.prd_seed.background).toBe('PRD 抽取的项目背景。')
  })

  it('generate buttons stay disabled under the same validation as confirm', async () => {
    setupPanel()
    typeText('PRD 文本')
    await parseWith(parseResponse())

    const generate = screen.getByTestId('prd-generate-real') as HTMLButtonElement
    expect(generate.disabled).toBe(false)
    fireEvent.change(screen.getByTestId('prd-name-input'), {
      target: { value: '' },
    })
    expect(generate.disabled).toBe(true)
  })

  // --- 识别模型选择（model_id 仅影响本次识别） ---

  const LANGUAGE_MODELS = [
    { id: 'openai/gpt-4o', name: 'GPT-4o', type: 'language' },
    { id: 'openai/text-embed-3', name: 'Embedding', type: 'embedding' },
  ]

  // Radix Select 的 jsdom 打开配方（QuestionBankPanel.test 先例）
  function selectOption(triggerTestId: string, optionName: string | RegExp) {
    const trigger = screen.getByTestId(triggerTestId)
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false })
    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('option', { name: optionName }))
  }

  it('defaults to the sentinel model and omits model_id from the FormData', () => {
    setupPanel([], LANGUAGE_MODELS)
    holdParse()
    typeText('PRD 文本')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))

    const form = mockParseStream.mock.calls[0][0] as FormData
    expect(form.get('model_id')).toBeNull()
  })

  it('appends the selected model_id only after choosing a non-sentinel model', () => {
    setupPanel([], LANGUAGE_MODELS)
    holdParse()
    typeText('PRD 文本')
    selectOption('prd-parse-model-select', 'GPT-4o')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))

    const form = mockParseStream.mock.calls[0][0] as FormData
    expect(form.get('model_id')).toBe('openai/gpt-4o')
  })

  it('locks the recognition model dropdown while parsing', () => {
    setupPanel([], LANGUAGE_MODELS)
    holdParse()
    typeText('PRD 文本')
    expect(screen.getByTestId('prd-parse-model-select')).toBeEnabled()

    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    expect(screen.getByTestId('prd-parse-model-select')).toBeDisabled()
  })

  it('falls back to the sentinel when the selected model disappears from the list', () => {
    const { view } = setupPanel([], LANGUAGE_MODELS)
    holdParse()
    typeText('PRD 文本')
    selectOption('prd-parse-model-select', 'GPT-4o')

    // 列表回流后不含已选 id：渲染期回落哨兵，请求不发 model_id
    vi.mocked(useModels).mockReturnValue({ data: [] } as never)
    act(() => {
      view.rerender(
        <PrdImportPanel
          createPending={false}
          mockPending={false}
          onConfirmReal={vi.fn()}
          onConfirmMock={vi.fn()}
          onGenerateReal={vi.fn()}
          onGenerateMock={vi.fn()}
          onBack={vi.fn()}
        />
      )
    })
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    const form = mockParseStream.mock.calls[0][0] as FormData
    expect(form.get('model_id')).toBeNull()
  })

  it('filters embedding models out of the recognition model list', () => {
    setupPanel([], LANGUAGE_MODELS)
    // t() 被 mock 成返回 key：哨兵选项名即 key 字符串
    selectOption('prd-parse-model-select', 'projectEnvs.prdImport.modelDefault')
    // embedding 模型不进下拉：选项里只有哨兵与语言模型
    const trigger = screen.getByTestId('prd-parse-model-select')
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false })
    fireEvent.click(trigger)
    expect(screen.queryByRole('option', { name: 'Embedding' })).toBeNull()
    expect(screen.getByRole('option', { name: 'GPT-4o' })).toBeTruthy()
  })

  it('shows the model_not_configured branch message on stream HTTP 422', async () => {
    setupPanel()
    typeText('PRD 文本')
    rejectParse(new LlmStreamHttpError(422, 'model_not_configured', '模型未配置'))
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    await act(async () => {})

    expect(screen.getByTestId('prd-parse-error').textContent).toBe(
      'projectEnvs.prdImport.parseModelNotConfigured'
    )
  })

  // --- 辅助提示词（aux_prompt 随本次解析请求发送，会话内存态） ---

  function typeAuxPrompt(value: string) {
    fireEvent.change(screen.getByTestId('prd-aux-prompt'), { target: { value } })
  }

  it('renders the aux prompt textarea below the recognition model select', () => {
    setupPanel([], LANGUAGE_MODELS)
    const aux = screen.getByTestId('prd-aux-prompt') as HTMLTextAreaElement
    const model = screen.getByTestId('prd-parse-model-select')
    // 辅助提示词块渲染于识别模型下方
    expect(
      aux.compareDocumentPosition(model) & Node.DOCUMENT_POSITION_PRECEDING
    ).toBeTruthy()
    expect(screen.getByLabelText('projectEnvs.prdImport.prdAuxPromptLabel')).toBe(aux)
    // 2000 字符上限由 maxLength 拦截（浏览器层截断）
    expect(aux.getAttribute('maxlength')).toBe('2000')
  })

  it('appends a typed aux prompt to the FormData and drops it when cleared', () => {
    setupPanel()
    holdParse()
    typeText('PRD 文本')
    typeAuxPrompt('  侧重行业背景  ')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))

    const firstForm = mockParseStream.mock.calls[0][0] as FormData
    expect(firstForm.get('aux_prompt')).toBe('侧重行业背景') // trim 后携带

    // 取消解析回输入页，清空后再次解析：不携带 aux_prompt
    fireEvent.click(
      screen.getByRole('button', { name: 'projectEnvs.prdImport.parseCancel' })
    )
    typeAuxPrompt('   ')
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    const secondForm = mockParseStream.mock.calls[1][0] as FormData
    expect(secondForm.get('aux_prompt')).toBeNull()
  })

  it('locks the aux prompt textarea while parsing', () => {
    setupPanel([], LANGUAGE_MODELS)
    holdParse()
    typeText('PRD 文本')
    expect(screen.getByTestId('prd-aux-prompt')).toBeEnabled()

    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    expect(screen.getByTestId('prd-aux-prompt')).toBeDisabled()
  })

  it('shows the prompt_too_long branch message on stream HTTP 422', async () => {
    setupPanel()
    typeText('PRD 文本')
    rejectParse(new LlmStreamHttpError(422, 'prompt_too_long', 'HTTP 422'))
    fireEvent.click(screen.getByTestId('prd-parse-submit'))
    await act(async () => {})

    expect(screen.getByTestId('prd-parse-error').textContent).toBe(
      'projectEnvs.prdImport.parsePromptTooLong'
    )
  })
})
