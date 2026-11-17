import { render, screen, fireEvent, act } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { CreationDualGenericBoxEditor } from './CreationDualGenericBoxEditor'
import { useSaveCreationBox } from '@/lib/hooks/use-project-envs'
import type { LlmStreamEvent } from '@/lib/api/sse'
import { LlmStreamEventError } from '@/lib/api/sse'
import { heldStream, scriptedStream, scriptedStreamError } from '@/test/scripted-stream'
import { projectEnvsApi } from '@/lib/api/project-envs'
import type { CreationGenerateResponse } from '@/lib/types/api'

vi.mock('@/lib/hooks/use-project-envs', () => ({
  useSaveCreationBox: vi.fn(),
}))

vi.mock('@/lib/api/project-envs', () => ({
  projectEnvsApi: {
    generateCreationBoxStream: vi.fn(),
  },
}))

vi.mock('@tanstack/react-query', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    useQueryClient: () => ({ invalidateQueries: vi.fn() }),
  }
})

const mockSave = vi.mocked(useSaveCreationBox)
const mockGenerateStream = vi.mocked(projectEnvsApi.generateCreationBoxStream)

function mutationStub() {
  return { mutate: vi.fn(), isPending: false, reset: vi.fn() }
}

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

describe('CreationDualGenericBoxEditor', () => {
  let saveMutateSpy: ReturnType<typeof vi.fn>

  beforeEach(() => {
    vi.clearAllMocks()
    saveMutateSpy = vi.fn()
    mockSave.mockReturnValue({
      ...mutationStub(),
      mutate: saveMutateSpy,
    } as unknown as ReturnType<typeof useSaveCreationBox>)
  })

  it('renders dual cards for generic background and generic closing', () => {
    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="初始背景文本"
        initialClosing="初始结尾文本"
        onSaved={vi.fn()}
      />
    )

    expect(screen.getByTestId('creation-editor-generic_paragraph')).toBeInTheDocument()
    expect(screen.getByTestId('creation-text-generic_paragraph')).toHaveValue('初始背景文本')
    expect(screen.getByTestId('creation-dual-closing-text')).toHaveValue('初始结尾文本')
    expect(screen.getByTestId('creation-generate-dual-all')).toBeInTheDocument()
    expect(screen.getByTestId('creation-generate-dual-background')).toBeInTheDocument()
    expect(screen.getByTestId('creation-generate-dual-closing')).toBeInTheDocument()
  })

  it('splits legacy single text with double newline if initialBackground and initialClosing are absent', () => {
    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialText={'老版第一段背景\n\n老版第二段结尾'}
        onSaved={vi.fn()}
      />
    )

    expect(screen.getByTestId('creation-text-generic_paragraph')).toHaveValue('老版第一段背景')
    expect(screen.getByTestId('creation-dual-closing-text')).toHaveValue('老版第二段结尾')
  })

  it('disables save button when background or closing is empty', () => {
    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="仅有背景"
        initialClosing=""
        onSaved={vi.fn()}
      />
    )

    const saveBtn = screen.getByTestId('creation-save-generic_paragraph')
    expect(saveBtn).toBeDisabled()
  })

  it('saves dual parts with combined text and invokes onSaved on success', () => {
    const onSaved = vi.fn()
    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="完整背景内容"
        initialClosing="完整结尾内容"
        initialPrompt="用户补充提示"
        onSaved={onSaved}
      />
    )

    const saveBtn = screen.getByTestId('creation-save-generic_paragraph')
    expect(saveBtn).not.toBeDisabled()

    fireEvent.click(saveBtn)

    expect(saveMutateSpy).toHaveBeenCalledWith(
      {
        envId: 'env:1',
        stage: 'generic_paragraph',
        data: {
          generic_background: '完整背景内容',
          generic_closing: '完整结尾内容',
          text: '完整背景内容\n\n完整结尾内容',
          prompt: '用户补充提示',
        },
      },
      expect.any(Object)
    )

    // 触发成功回调
    act(() => {
      const options = saveMutateSpy.mock.calls[0][1] as { onSuccess: () => void }
      options.onSuccess()
    })
    expect(onSaved).toHaveBeenCalledTimes(1)
  })

  it('generates all dual parts when clicking generate-dual-all', async () => {
    replyWith<CreationGenerateResponse>(
      mockGenerateStream,
      [],
      {
        stage: 'generic_paragraph',
        generic_background: '生成的背景',
        generic_closing: '生成的结尾',
        text: '生成的背景\n\n生成的结尾',
      }
    )

    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="旧背景"
        initialClosing="旧结尾"
        onSaved={vi.fn()}
      />
    )

    await act(async () => {
      fireEvent.click(screen.getByTestId('creation-generate-dual-all'))
    })

    expect(mockGenerateStream).toHaveBeenCalledWith(
      'env:1',
      'generic_paragraph',
      expect.objectContaining({ target: 'all' })
    )
    expect(screen.getByTestId('creation-text-generic_paragraph')).toHaveValue('生成的背景')
    expect(screen.getByTestId('creation-dual-closing-text')).toHaveValue('生成的结尾')
  })

  it('generates single background when clicking generate-dual-background', async () => {
    replyWith<CreationGenerateResponse>(
      mockGenerateStream,
      [],
      {
        stage: 'generic_paragraph',
        generic_background: '仅新背景',
        text: '仅新背景',
      }
    )

    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="旧背景"
        initialClosing="旧结尾"
        onSaved={vi.fn()}
      />
    )

    await act(async () => {
      fireEvent.click(screen.getByTestId('creation-generate-dual-background'))
    })

    expect(mockGenerateStream).toHaveBeenCalledWith(
      'env:1',
      'generic_paragraph',
      expect.objectContaining({ target: 'background' })
    )
    expect(screen.getByTestId('creation-text-generic_paragraph')).toHaveValue('仅新背景')
    expect(screen.getByTestId('creation-dual-closing-text')).toHaveValue('旧结尾')
  })

  it('generates single closing when clicking generate-dual-closing', async () => {
    replyWith<CreationGenerateResponse>(
      mockGenerateStream,
      [],
      {
        stage: 'generic_paragraph',
        generic_closing: '仅新结尾',
        text: '仅新结尾',
      }
    )

    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="旧背景"
        initialClosing="旧结尾"
        onSaved={vi.fn()}
      />
    )

    await act(async () => {
      fireEvent.click(screen.getByTestId('creation-generate-dual-closing'))
    })

    expect(mockGenerateStream).toHaveBeenCalledWith(
      'env:1',
      'generic_paragraph',
      expect.objectContaining({ target: 'closing' })
    )
    expect(screen.getByTestId('creation-text-generic_paragraph')).toHaveValue('旧背景')
    expect(screen.getByTestId('creation-dual-closing-text')).toHaveValue('仅新结尾')
  })

  it('displays error banner when generation fails', async () => {
    rejectWith(mockGenerateStream, new LlmStreamEventError('model_timeout', '超时'))

    render(
      <CreationDualGenericBoxEditor
        envId="env:1"
        title="通用开头结尾"
        initialBackground="旧背景"
        initialClosing="旧结尾"
        onSaved={vi.fn()}
      />
    )

    await act(async () => {
      fireEvent.click(screen.getByTestId('creation-generate-dual-all'))
    })

    expect(
      screen.getByTestId('creation-generate-error-generic_paragraph')
    ).toBeInTheDocument()
  })
})
