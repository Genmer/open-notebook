import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import { useForm, type FieldErrors } from 'react-hook-form'
import { SourceTypeStep } from './SourceTypeStep'

interface CreateSourceFormData {
  type: 'link' | 'upload' | 'text'
  title?: string
  url?: string
  content?: string
  text_format: 'txt' | 'md'
  file?: FileList | File
  notebooks?: string[]
  transformations?: string[]
  embed: boolean
  async_processing: boolean
}

function TestHarness({
  defaultValues = { type: 'text' as const, embed: false, async_processing: false },
  errors = {},
  onSubmit,
}: {
  defaultValues?: Partial<CreateSourceFormData>
  errors?: FieldErrors<CreateSourceFormData>
  onSubmit?: (data: CreateSourceFormData) => void
}) {
  const { control, register, handleSubmit, setValue } = useForm<CreateSourceFormData>({
    defaultValues: {
      type: 'text',
      embed: false,
      async_processing: false,
      ...defaultValues,
    },
  })

  return (
    <form onSubmit={onSubmit ? handleSubmit(onSubmit) : undefined}>
      <SourceTypeStep
        control={control}
        register={register}
        setValue={setValue}
        errors={errors}
      />
      <button type="submit">submit-btn</button>
    </form>
  )
}

describe('SourceTypeStep - Text Source Behavior', () => {
  it('should render content textarea and required title for text source type', () => {
    render(<TestHarness defaultValues={{ type: 'text' }} />)

    const textarea = screen.getByPlaceholderText('sources.textPlaceholder')
    expect(textarea).toBeInTheDocument()
    expect(screen.getByLabelText('sources.textContentLabel')).toBe(textarea)
    expect(screen.getByText('common.title *')).toBeInTheDocument()
  })

  it('should not display htmlDetected banner when text type is active', () => {
    render(<TestHarness defaultValues={{ type: 'text' }} />)

    expect(screen.queryByText('sources.htmlDetected')).not.toBeInTheDocument()
  })

  it('should not intercept onPaste event on textarea and preserve native paste', () => {
    render(<TestHarness defaultValues={{ type: 'text' }} />)

    const textarea = screen.getByPlaceholderText('sources.textPlaceholder')

    const pasteEvent = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(pasteEvent, 'clipboardData', {
      value: {
        getData: (type: string) => {
          if (type === 'text/html') return '<p>Formatted Content</p>'
          if (type === 'text/plain') return 'Formatted Content'
          return ''
        },
      },
    })

    textarea.dispatchEvent(pasteEvent)

    // The event should NOT be defaultPrevented because handleTextPaste was removed
    expect(pasteEvent.defaultPrevented).toBe(false)
    // The htmlDetected banner must not be present
    expect(screen.queryByText('sources.htmlDetected')).not.toBeInTheDocument()
  })

  it('should allow user typing plain text into content textarea and register in form', async () => {
    const handleSubmit = vi.fn()
    render(<TestHarness defaultValues={{ type: 'text' }} onSubmit={handleSubmit} />)

    const textarea = screen.getByPlaceholderText('sources.textPlaceholder')
    fireEvent.change(textarea, { target: { value: 'Plain text notes without HTML' } })

    const titleInput = screen.getByPlaceholderText('sources.titlePlaceholder')
    fireEvent.change(titleInput, { target: { value: 'My Text Title' } })

    fireEvent.click(screen.getByText('submit-btn'))

    await vi.waitFor(() => {
      expect(handleSubmit).toHaveBeenCalledTimes(1)
      expect(handleSubmit).toHaveBeenCalledWith(
        expect.objectContaining({
          type: 'text',
          title: 'My Text Title',
          content: 'Plain text notes without HTML',
        }),
        expect.anything()
      )
    })
  })

  it('should display error message when content error is present', () => {
    render(
      <TestHarness
        defaultValues={{ type: 'text' }}
        errors={{ content: { type: 'required', message: 'Content is required' } }}
      />
    )

    expect(screen.getByText('Content is required')).toBeInTheDocument()
  })

  it('should_apply_max_height_and_overflow_styles_when_rendering_content_textarea', () => {
    render(<TestHarness defaultValues={{ type: 'text' }} />)

    const textarea = screen.getByPlaceholderText('sources.textPlaceholder')
    expect(textarea.className).toContain('max-h-[260px]')
    expect(textarea.className).toContain('overflow-y-auto')
  })

  it('should_handle_very_long_text_content_without_error_when_submitting_form', async () => {
    const handleSubmit = vi.fn()
    render(<TestHarness defaultValues={{ type: 'text' }} onSubmit={handleSubmit} />)

    const longContent = 'A'.repeat(50000)
    const textarea = screen.getByPlaceholderText('sources.textPlaceholder')
    fireEvent.change(textarea, { target: { value: longContent } })

    const titleInput = screen.getByPlaceholderText('sources.titlePlaceholder')
    fireEvent.change(titleInput, { target: { value: 'Ultra Long Text Document' } })

    fireEvent.click(screen.getByText('submit-btn'))

    await vi.waitFor(() => {
      expect(handleSubmit).toHaveBeenCalledTimes(1)
      expect(handleSubmit).toHaveBeenCalledWith(
        expect.objectContaining({
          type: 'text',
          title: 'Ultra Long Text Document',
          content: longContent,
        }),
        expect.anything()
      )
    })
  })

  it('should render save-format selector with txt default and switch to md', async () => {
    const handleSubmit = vi.fn()
    render(<TestHarness defaultValues={{ type: 'text', text_format: 'txt' }} onSubmit={handleSubmit} />)

    const selector = screen.getByTestId('text-format-selector')
    expect(selector).toBeInTheDocument()
    const txtBtn = screen.getByTestId('text-format-txt')
    const mdBtn = screen.getByTestId('text-format-md')
    expect(txtBtn).toHaveAttribute('aria-pressed', 'true')
    expect(mdBtn).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(mdBtn)
    expect(mdBtn).toHaveAttribute('aria-pressed', 'true')
    expect(txtBtn).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(screen.getByText('submit-btn'))
    await vi.waitFor(() => {
      expect(handleSubmit).toHaveBeenCalledWith(
        expect.objectContaining({ text_format: 'md' }),
        expect.anything()
      )
    })
  })
})
