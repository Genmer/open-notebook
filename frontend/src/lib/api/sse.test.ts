import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/config', () => ({
  getApiUrl: vi.fn(async () => 'http://127.0.0.1:5055'),
}))

vi.mock('@/lib/auth-token', () => ({
  getAuthToken: vi.fn(() => 'tok-1'),
}))

import {
  LlmStreamEventError,
  LlmStreamHttpError,
  postSseStream,
  type LlmStreamEvent,
} from './sse'

function sseResponse(chunks: string[], ok = true, status = 200): Response {
  const encoder = new TextEncoder()
  const queue: Array<{ done: boolean; value?: Uint8Array }> = chunks.map((c) => ({
    done: false,
    value: encoder.encode(c),
  }))
  queue.push({ done: true })
  return {
    ok,
    status,
    headers: new Headers(),
    body: {
      getReader: () => ({
        read: async () => queue.shift() as { done: boolean; value?: Uint8Array },
      }),
    },
  } as unknown as Response
}

function errorResponse(
  status: number,
  body: unknown = { detail: { reason: 'generation_in_progress' } },
): Response {
  return {
    ok: false,
    status,
    headers: new Headers(),
    json: async () => body,
  } as unknown as Response
}

const parseComplete = (raw: unknown): { text: string } => {
  if (typeof raw !== 'object' || raw === null || !('text' in raw)) {
    throw new Error('bad result shape')
  }
  return raw as { text: string }
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('postSseStream', () => {
  it('parses events across chunk splits, skips pings, returns parseComplete(result)', async () => {
    const fetchMock = vi.fn(async () =>
      sseResponse([
        'data: {"type":"begin","action":"generate","started_at_ms":1,"replayed":false,"tokens',
        '_so_far":3}\n\n: ping\n\ndata: {"type":"stage","stage":"generat',
        'ing"}\n\ndata: {"type":"delta","content":"片"}\n\n',
        'data: {"type":"complete","result":{"text":"结果"}}\n\n',
      ]),
    )
    vi.stubGlobal('fetch', fetchMock)

    const received: LlmStreamEvent<unknown>[] = []
    const result = await postSseStream('/project-envs/x/creation/y/generate/stream', null, {
      onEvent: (e) => received.push(e),
      parseComplete,
    })

    expect(result).toEqual({ text: '结果' })
    expect(received.map((e) => e.type)).toEqual(['begin', 'stage', 'delta', 'complete'])
    expect(received[0]).toMatchObject({ type: 'begin', tokens_so_far: 3 })
    expect(received[2]).toEqual({ type: 'delta', content: '片' })

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('http://127.0.0.1:5055/api/project-envs/x/creation/y/generate/stream')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('application/json')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-1')
  })

  it('omits Content-Type for FormData bodies (browser sets the boundary)', async () => {
    const fetchMock = vi.fn(async () =>
      sseResponse(['data: {"type":"complete","result":{"text":"ok"}}\n\n']),
    )
    vi.stubGlobal('fetch', fetchMock)

    const form = new FormData()
    await postSseStream('/some/stream', form, {
      onEvent: vi.fn(),
      parseComplete,
      isForm: true,
    })

    const headers = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1]
      .headers as Record<string, string>
    expect(headers['Content-Type']).toBeUndefined()
  })

  it('throws LlmStreamEventError with the event reason after delivering the error event', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sseResponse([
          'data: {"type":"stage","stage":"waiting"}\n\n',
          'data: {"type":"error","reason":"model_timeout","message":"上游超时"}\n\n',
        ]),
      ),
    )

    const received: LlmStreamEvent<unknown>[] = []
    const error = await postSseStream('/s', null, {
      onEvent: (e) => received.push(e),
      parseComplete,
    }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(LlmStreamEventError)
    expect((error as LlmStreamEventError).reason).toBe('model_timeout')
    expect((error as LlmStreamEventError).message).toBe('上游超时')
    expect(received.map((e) => e.type)).toEqual(['stage', 'error'])
  })

  it('throws LlmStreamHttpError with status and detail.reason for pre-stream failures', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => errorResponse(409)))

    const error = await postSseStream('/s', null, {
      onEvent: vi.fn(),
      parseComplete,
    }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(LlmStreamHttpError)
    expect((error as LlmStreamHttpError).status).toBe(409)
    expect((error as LlmStreamHttpError).reason).toBe('generation_in_progress')
  })

  it('maps a pre-stream failure without a parseable reason to reason=null', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => errorResponse(422, 'not json' as unknown as never)),
    )
    // json() above resolves to a string; readErrorReason must still yield null
    const error = await postSseStream('/s', null, {
      onEvent: vi.fn(),
      parseComplete,
    }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(LlmStreamHttpError)
    expect((error as LlmStreamHttpError).status).toBe(422)
    expect((error as LlmStreamHttpError).reason).toBeNull()
  })

  it('throws network when the stream ends before complete', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => sseResponse(['data: {"type":"delta","content":"半"}\n\n'])),
    )

    const error = await postSseStream('/s', null, {
      onEvent: vi.fn(),
      parseComplete,
    }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(LlmStreamEventError)
    expect((error as LlmStreamEventError).reason).toBe('network')
  })

  it('throws network when fetch itself rejects without an abort', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('fetch failed'))))

    const error = await postSseStream('/s', null, {
      onEvent: vi.fn(),
      parseComplete,
    }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(LlmStreamEventError)
    expect((error as LlmStreamEventError).reason).toBe('network')
  })

  it('rethrows the original AbortError when the signal is aborted (素材类 detach 契约)', async () => {
    const controller = new AbortController()
    controller.abort()
    const abortError = new Error('The operation was aborted')
    abortError.name = 'AbortError'
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(abortError)))

    const caught = await postSseStream('/s', null, {
      onEvent: vi.fn(),
      parseComplete,
      signal: controller.signal,
    }).catch((e: unknown) => e)

    expect(caught).toBe(abortError)
    expect(caught).not.toBeInstanceOf(LlmStreamEventError)
  })

  it('skips malformed data lines and still delivers later events', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sseResponse([
          'data: {broken json\n\n',
          'data: {"type":"complete","result":{"text":"仍达"}}\n\n',
        ]),
      ),
    )

    const received: LlmStreamEvent<unknown>[] = []
    const result = await postSseStream('/s', null, {
      onEvent: (e) => received.push(e),
      parseComplete,
    })

    expect(result).toEqual({ text: '仍达' })
    expect(received.map((e) => e.type)).toEqual(['complete'])
    expect(consoleError).toHaveBeenCalled()
  })
})
