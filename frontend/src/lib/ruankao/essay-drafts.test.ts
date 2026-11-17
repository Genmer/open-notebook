import { beforeEach, describe, expect, it } from 'vitest'
import {
  DRAFTS_LIMIT,
  createDraft,
  createDraftAnnotation,
  emptySections,
  loadDrafts,
  sanitizeDraftAnnotations,
  saveDrafts,
  type RuankaoEssayDraft,
} from './essay-drafts'

function draft(id: string, updatedAt: string, title = `draft-${id}`): RuankaoEssayDraft {
  return {
    id,
    title,
    projectEnvId: null,
    sections: emptySections(),
    createdAt: updatedAt,
    updatedAt,
  }
}

describe('essay-drafts store', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('round-trips drafts through localStorage', () => {
    const first = createDraft('我的缓存论文')
    first.sections.abstract = '摘要草稿'
    first.projectEnvId = 'project_env:e1'
    saveDrafts([first])

    const loaded = loadDrafts()
    expect(loaded).toHaveLength(1)
    expect(loaded[0].id).toBe(first.id)
    expect(loaded[0].title).toBe('我的缓存论文')
    expect(loaded[0].sections.abstract).toBe('摘要草稿')
    expect(loaded[0].projectEnvId).toBe('project_env:e1')
  })

  it('caps storage at 20 drafts, dropping the oldest by updatedAt', () => {
    const many = Array.from({ length: 25 }, (_, i) =>
      draft(`d${i}`, new Date(Date.UTC(2026, 0, 1 + i)).toISOString())
    )
    saveDrafts(many)

    const loaded = loadDrafts()
    expect(loaded).toHaveLength(DRAFTS_LIMIT)
    // 最旧 5 条（d0-d4）被丢弃，d5 起保留
    expect(loaded.map((d) => d.id)).toEqual(
      Array.from({ length: 20 }, (_, i) => `d${i + 5}`)
    )
  })

  it('falls back to an empty list on unparseable storage', () => {
    window.localStorage.setItem('ruankao.essayDrafts.v1', '{not json')
    expect(loadDrafts()).toEqual([])

    window.localStorage.setItem('ruankao.essayDrafts.v1', '"just a string"')
    expect(loadDrafts()).toEqual([])
  })

  it('drops malformed entries instead of failing the whole list', () => {
    const good = createDraft('good')
    const raw = JSON.stringify([{ id: 1, nope: true }, good, null])
    window.localStorage.setItem('ruankao.essayDrafts.v1', raw)

    const loaded = loadDrafts()
    expect(loaded).toHaveLength(1)
    expect(loaded[0].id).toBe(good.id)
  })

  it('creates drafts with empty sections and fresh timestamps', () => {
    const d = createDraft()
    expect(d.sections).toEqual(emptySections())
    expect(d.projectEnvId).toBeNull()
    expect(d.createdAt).toBe(d.updatedAt)
    expect(d.id).not.toBe('')
  })

  it('旧草稿 JSON（无 annotations 字段）正常加载', () => {
    const legacy = createDraft('旧稿')
    legacy.sections.abstract = '旧摘要'
    window.localStorage.setItem(
      'ruankao.essayDrafts.v1',
      JSON.stringify([legacy]), // 无 annotations 字段
    )

    const loaded = loadDrafts()
    expect(loaded).toHaveLength(1)
    expect(loaded[0].annotations).toEqual([])
    expect(loaded[0].sections.abstract).toBe('旧摘要')
  })

  it('批注随草稿往返持久（save → load）', () => {
    const d = createDraft('带批注')
    d.sections.arguments = '论点一\n\n论点二'
    d.annotations = [
      createDraftAnnotation('wavy', 'gold', '论点一', 'arguments', 0),
      createDraftAnnotation('mark', 'clay', '摘要句', 'abstract', 3),
    ]
    saveDrafts([d])

    const loaded = loadDrafts()
    expect(loaded[0].annotations).toEqual(d.annotations)
  })

  it('非法批注条目剔除，不弃整稿', () => {
    const good = createDraft('好稿')
    const keep = createDraftAnnotation('straight', 'fern', '有效引用', 'closing', 2)
    const raw = JSON.stringify([
      {
        ...good,
        annotations: [
          keep,
          { id: 'x1', style: 'blink', color: 'gold', quote: 'q', sectionKey: 'closing', offset: 0 },
          { id: 'x2', style: 'wavy', color: 'neon', quote: 'q', sectionKey: 'closing', offset: 0 },
          { id: 'x3', style: 'wavy', color: 'gold', quote: '', sectionKey: 'closing', offset: 0 },
          { id: 'x4', style: 'wavy', color: 'gold', quote: 'q', sectionKey: 'nonsense', offset: 0 },
          { id: 'x5', style: 'wavy', color: 'gold', quote: 'q', sectionKey: 'closing', offset: -2 },
          { id: 'x6', style: 'wavy', color: 'gold', quote: 'q', sectionKey: 'closing', offset: 1.5 },
          'not-an-object',
          null,
        ],
      },
    ])
    window.localStorage.setItem('ruankao.essayDrafts.v1', raw)

    const loaded = loadDrafts()
    expect(loaded).toHaveLength(1)
    expect(loaded[0].id).toBe(good.id)
    expect(loaded[0].annotations).toEqual([keep])
  })

  it('sanitizeDraftAnnotations 对非数组输入返回空', () => {
    expect(sanitizeDraftAnnotations(undefined)).toEqual([])
    expect(sanitizeDraftAnnotations(null)).toEqual([])
    expect(sanitizeDraftAnnotations({ nope: true })).toEqual([])
  })
})
