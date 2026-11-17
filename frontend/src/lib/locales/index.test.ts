import { describe, it, expect } from 'vitest'
import fs from 'fs'
import path from 'path'
import { resources } from './index'
import { enUS } from './en-US'
import { zhCN } from './zh-CN'
import { zhTW } from './zh-TW'

const getKeys = (obj: Record<string, unknown>, prefix = ''): string[] => {
  return Object.keys(obj).reduce((res: string[], el) => {
    const val = obj[el]
    if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
      return [...res, ...getKeys(val as Record<string, unknown>, prefix + el + '.')]
    }
    return [...res, prefix + el]
  }, [])
}

// Flatten to a map of dotted-key -> string leaf value (skips non-string leaves).
const getLeafStrings = (
  obj: Record<string, unknown>,
  prefix = '',
  acc: Record<string, string> = {},
): Record<string, string> => {
  for (const el of Object.keys(obj)) {
    const val = obj[el]
    if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
      getLeafStrings(val as Record<string, unknown>, prefix + el + '.', acc)
    } else if (typeof val === 'string') {
      acc[prefix + el] = val
    }
  }
  return acc
}

// Collect the set of i18next `{{name}}` placeholder names in a string.
const doubleBracePlaceholders = (value: string): Set<string> => {
  const set = new Set<string>()
  for (const m of value.matchAll(/\{\{\s*(\w+)\s*\}\}/g)) {
    set.add(m[1])
  }
  return set
}

// Find stray single-brace `{name}` tokens (the exact #998 drift). We strip the
// valid `{{...}}` pairs first, so only lone single-brace tokens remain.
const straySingleBraceTokens = (value: string): string[] => {
  const withoutDouble = value.replace(/\{\{\s*\w+\s*\}\}/g, '')
  return [...withoutDouble.matchAll(/\{\s*\w+\s*\}/g)].map(m => m[0])
}

describe('Locale Parity', () => {
  const enKeys = getKeys(enUS)

  const locales = Object.entries(resources).filter(([code]) => code !== 'en-US')

  it.each(locales.map(([code, resource]) => [code, resource] as const))(
    '%s should have the same keys as en-US',
    (code, resource) => {
      const localeKeys = getKeys(resource.translation as Record<string, unknown>)

      const missing = enKeys.filter(key => !localeKeys.includes(key))
      const extra = localeKeys.filter(key => !enKeys.includes(key))

      expect(missing, `Missing keys in ${code}: ${missing.join(', ')}`).toEqual([])
      expect(extra, `Extra keys in ${code}: ${extra.join(', ')}`).toEqual([])
    },
  )
})

describe('Placeholder Parity', () => {
  const enLeaves = getLeafStrings(enUS)

  const locales = Object.entries(resources).filter(([code]) => code !== 'en-US')

  it.each(locales.map(([code, resource]) => [code, resource] as const))(
    '%s interpolation placeholders should match en-US',
    (code, resource) => {
      const localeLeaves = getLeafStrings(
        resource.translation as Record<string, unknown>,
      )

      const mismatches: string[] = []
      const strays: string[] = []

      for (const [key, enValue] of Object.entries(enLeaves)) {
        const localeValue = localeLeaves[key]
        // Missing keys are covered by the parity test; skip here.
        if (localeValue === undefined) continue

        const enSet = doubleBracePlaceholders(enValue)
        const localeSet = doubleBracePlaceholders(localeValue)

        const missing = [...enSet].filter(p => !localeSet.has(p))
        const extra = [...localeSet].filter(p => !enSet.has(p))
        if (missing.length || extra.length) {
          mismatches.push(
            `${key}: missing [${missing.join(', ')}] extra [${extra.join(', ')}]`,
          )
        }

        // A stray single-brace token is only drift if en-US expects a
        // placeholder there (i.e. the token name is a real placeholder).
        const stray = straySingleBraceTokens(localeValue).filter(tok => {
          const name = tok.replace(/[{}\s]/g, '')
          return enSet.has(name)
        })
        if (stray.length) {
          strays.push(`${key}: ${stray.join(', ')}`)
        }
      }

      expect(
        mismatches,
        `Placeholder mismatches in ${code}:\n${mismatches.join('\n')}`,
      ).toEqual([])
      expect(
        strays,
        `Single-brace placeholder(s) in ${code} that should be {{...}}:\n${strays.join('\n')}`,
      ).toEqual([])
    },
  )
})

describe('Unused Key Detection', () => {
  it(
    'all en-US leaf keys should be referenced in source files',
    () => {
      // `src/` only — walking up any further sweeps node_modules/.next into
      // the corpus, which is both pathologically slow (30s+ under load) and
      // unsound (keys "used" only inside dependency .d.ts files).
      const srcDir = path.resolve(__dirname, '../..')
      const localesDir = path.resolve(__dirname)

      const files = fs.readdirSync(srcDir, { recursive: true }) as string[]
      const sourceFiles = files.filter(f => {
        const full = path.join(srcDir, f)
        if (full.startsWith(localesDir)) return false
        if (f.endsWith('.test.ts') || f.endsWith('.test.tsx')) return false
        return f.endsWith('.ts') || f.endsWith('.tsx')
      })

      // Normalize optional chaining (t?.common?.key → t.common.key)
      // so that keys like "common.errorDetails" match "common?.errorDetails"
      const corpus = sourceFiles
        .map(f => fs.readFileSync(path.join(srcDir, f), 'utf-8'))
        .join('\n')
        .replace(/\?\./g, '.')

      // Plural forms (key_one, key_other, …) are resolved by i18next from the
      // base key passed to t(), so check the base key instead.
      const pluralSuffix = /_(zero|one|two|few|many|other)$/
      const leafKeys = getKeys(enUS)
      const unused = leafKeys.filter(
        key => !corpus.includes(key.replace(pluralSuffix, '')),
      )

      expect(
        unused,
        `Found ${unused.length} unused i18n key(s):\n${unused.join('\n')}`,
      ).toEqual([])
    },
    30_000,
  )
})

describe('Creation mode keys (pinned)', () => {
  // 创造模式新增键钉扎：en-US 集合被 Locale Parity 传播到其余 13 个语言包
  const CREATION_KEYS = [
    'stepTitle',
    'stepDesc',
    'boxBackground',
    'boxTechStack',
    'boxTuning',
    'boxProblems',
    'boxGeneric',
    'generate',
    'generateHint',
    'promptLabel',
    'promptPlaceholder',
    'promptHint',
    'techEmptyHint',
    'regenerate',
    'polish',
    'syncParagraph',
    'save',
    'revisit',
    'jumpTo',
    'confirmedBadge',
    'waitingHint',
    'myRoleLabel',
    'cardsSelectedCount',
    'newCardBadge',
    'finalTitle',
    'finalDesc',
    'finalize',
    'backToList',
    'errorTimeout',
    'errorModelError',
    'errorNotInCreation',
    'errorNoKeywords',
    'errorNoPrdSeed',
    'errorNoSourceText',
    'errorNoMaterial',
    'errorRoundsExceeded',
    'errorNoSelected',
    'errorEmptyParagraph',
    'errorEmptyText',
    'errorTextTooLong',
    'errorPromptTooLong',
    'errorBoxesIncomplete',
    'errorNoCards',
    'generating',
    'errorModelNotConfigured',
    'errorNetwork',
    'errorInProgress',
    'errorNotRunning',
    'errorNotFound',
    'errorFailed',
  ] as const

  it('en-US pins the exact projectEnvs.creation key set', () => {
    expect(Object.keys(enUS.projectEnvs.creation ?? {}).sort()).toEqual(
      [...CREATION_KEYS].sort(),
    )
  })

  it('carries stepCreation / statusCreationPending and drops skipMaterials', () => {
    expect(typeof enUS.projectEnvs.stepCreation).toBe('string')
    expect(typeof enUS.projectEnvs.statusCreationPending).toBe('string')
    expect('skipMaterials' in enUS.projectEnvs).toBe(false)
  })
})

describe('Failure Issues Titles (all locales)', () => {
  // T8 验收：14 个语言包全部提供失败原因标题的两个键
  const REQUIRED_KEYS = ['failedIssuesTitle', 'exhaustedIssuesTitle'] as const

  it.each(Object.entries(resources))(
    '%s should carry failedIssuesTitle and exhaustedIssuesTitle',
    (code, resource) => {
      const projectEnvs = (
        resource.translation as {
          projectEnvs?: Record<string, unknown>
        }
      ).projectEnvs

      for (const key of REQUIRED_KEYS) {
        const value = projectEnvs?.[key]
        expect(typeof value, `${code} missing projectEnvs.${key}`).toBe('string')
        expect((value as string).length, `${code} empty projectEnvs.${key}`).toBeGreaterThan(0)
      }
    },
  )
})

// T5 验收：论文工作台改名是纯 VALUE 变更（键集不变，Locale Parity 管不到），
// 这里把 14 个语言包的新值逐一钉住，防止回退到旧的「阅读/写作」措辞。
describe('Ruankao essay tab label (pinned per locale)', () => {
  const ESSAY_TAB_LABELS: Record<string, string> = {
    'en-US': 'Essay Workbench',
    'zh-CN': '论文工作台',
    'zh-TW': '論文工作台',
    'ja-JP': '論文ワークベンチ',
    'de-DE': 'Aufsatz-Werkstatt',
    'fr-FR': 'Atelier de dissertation',
    'es-ES': 'Banco de trabajo de ensayo',
    'ca-ES': "Taller d'assaig",
    'it-IT': 'Banco di lavoro del saggio',
    'pt-BR': 'Bancada de redação',
    'ru-RU': 'Мастерская эссе',
    'pl-PL': 'Warsztat eseju',
    'tr-TR': 'Deneme atölyesi',
    'bn-IN': 'রচনা ওয়ার্কবেঞ্চ',
  }

  it('every locale package carries the renamed essay tab label', () => {
    expect(Object.keys(resources)).toHaveLength(14)
    for (const [code, expected] of Object.entries(ESSAY_TAB_LABELS)) {
      const translation = resources[code as keyof typeof resources].translation as {
        ruankao?: { tabs?: { essay?: unknown } }
      }
      const label = translation.ruankao?.tabs?.essay
      expect(label, `${code} missing ruankao.tabs.essay`).toBe(expected)
    }
  })

  it('zh packages drop the old 阅读/写作 wording', () => {
    expect(zhCN.ruankao.tabs.essay).not.toContain('阅读')
    expect(zhTW.ruankao.tabs.essay).not.toContain('讀解')
    expect(enUS.ruankao.tabs.essay).not.toContain('Reading')
  })
})

describe('Agent to Prompt Template Renaming Parity (zh-CN & zh-TW)', () => {
  it('zh-CN maps user-facing agent labels to 提示词模板', () => {
    expect(zhCN.navigation.agents).toBe('提示词模板')
    expect(zhCN.chat.groupAgents).toBe('提示词模板')
    expect(zhCN.chat.agentMissing).toBe('提示词模板已删除，已回退默认助手')
    expect(zhCN.agents.title).toBe('提示词模板')
    expect(zhCN.agents.create).toBe('新建提示词模板')
    expect(zhCN.agents.edit).toBe('编辑提示词模板')
    expect(zhCN.agents.empty).toBe('还没有提示词模板，点击右上角创建第一个')
    expect(zhCN.agents.createSuccess).toBe('提示词模板创建成功')
    expect(zhCN.agents.updateSuccess).toBe('提示词模板已更新')
    expect(zhCN.agents.deleteSuccess).toBe('提示词模板已删除')
    expect(zhCN.agents.deleteConfirmTitle).toBe('删除提示词模板')
    expect(zhCN.agents.loadFailed).toBe('加载提示词模板失败')
    expect(zhCN.agents.editorDesc).toBe('定义提示词模板、默认模型与采样参数。')
    expect(zhCN.agents.templatePickerDesc).toContain('提示词模板')
    expect(zhCN.quickAsk.agentLabel).toBe('提示词模板')
    expect(zhCN.quickAsk.agentNone).toBe('不使用提示词模板')
    expect(zhCN.ruankao.questionBank.copyForCoachDone).toContain('提示词模板')
    expect(zhCN.ruankao.essay.write.handoffNoAgent).toContain('提示词模板')

    for (const [key, val] of Object.entries(zhCN.agents)) {
      if (typeof val === 'string') {
        expect(val, `zhCN.agents.${key} should not contain '智能体'`).not.toContain('智能体')
      }
    }
  })

  it('zh-TW maps user-facing agent labels to 提示詞範本', () => {
    expect(zhTW.navigation.agents).toBe('提示詞範本')
    expect(zhTW.chat.groupAgents).toBe('提示詞範本')
    expect(zhTW.chat.agentMissing).toBe('提示詞範本已刪除，已回退預設助理')
    expect(zhTW.agents.title).toBe('提示詞範本')
    expect(zhTW.agents.create).toBe('新增提示詞範本')
    expect(zhTW.agents.edit).toBe('編輯提示詞範本')
    expect(zhTW.agents.empty).toBe('還沒有提示詞範本，點擊右上角建立第一個')
    expect(zhTW.agents.createSuccess).toBe('提示詞範本建立成功')
    expect(zhTW.agents.updateSuccess).toBe('提示詞範本已更新')
    expect(zhTW.agents.deleteSuccess).toBe('提示詞範本已刪除')
    expect(zhTW.agents.deleteConfirmTitle).toBe('刪除提示詞範本')
    expect(zhTW.agents.loadFailed).toBe('載入提示詞範本失敗')
    expect(zhTW.agents.editorDesc).toBe('定義提示詞範本、預設模型與取樣參數。')
    expect(zhTW.agents.templatePickerDesc).toContain('提示詞範本')
    expect(zhTW.quickAsk.agentLabel).toBe('提示詞範本')
    expect(zhTW.quickAsk.agentNone).toBe('不使用提示詞範本')
    expect(zhTW.ruankao.questionBank.copyForCoachDone).toContain('提示詞範本')
    expect(zhTW.ruankao.essay.write.handoffNoAgent).toContain('提示詞範本')

    for (const [key, val] of Object.entries(zhTW.agents)) {
      if (typeof val === 'string') {
        expect(val, `zhTW.agents.${key} should not contain '智慧體' or '智能體'`).not.toMatch(/智慧體|智能體/)
      }
    }
  })
})

// LLM 进度面板键搬移钉扎：ruankao.questionBank.workbench.stream.* →
// common.llmStream.*（stop 由旧 stopGeneration 改名，detach 为新增）
describe('LLM stream panel keys (moved to common.llmStream)', () => {
  const LLM_STREAM_KEYS = [
    'stop',
    'detach',
    'speed',
    'peak',
    'elapsed',
    'tokens',
    'stage.preparing',
    'stage.waiting',
    'stage.thinking',
    'stage.generating',
  ] as const

  const flattenKeys = (obj: Record<string, unknown>, prefix = ''): string[] =>
    Object.keys(obj).reduce((res: string[], key) => {
      const val = obj[key]
      if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
        return [...res, ...flattenKeys(val as Record<string, unknown>, prefix + key + '.')]
      }
      return [...res, prefix + key]
    }, [])

  it('en-US pins the exact common.llmStream key set', () => {
    expect(
      flattenKeys(enUS.common.llmStream as unknown as Record<string, unknown>),
    ).toEqual([...LLM_STREAM_KEYS])
  })

  it('every locale carries non-empty common.llmStream values', () => {
    expect(Object.keys(resources)).toHaveLength(14)
    for (const [code, resource] of Object.entries(resources)) {
      const llmStream = (
        (resource.translation as { common?: { llmStream?: unknown } }).common?.llmStream ??
        {}
      ) as Record<string, unknown>
      const keys = flattenKeys(llmStream)
      expect(keys.sort(), `${code} common.llmStream key set`).toEqual(
        [...LLM_STREAM_KEYS].sort(),
      )
      for (const leaf of Object.values(getLeafStrings(llmStream))) {
        expect(leaf.length, `${code} common.llmStream empty value`).toBeGreaterThan(0)
      }
    }
  })

  it('all locales drop the old ruankao.questionBank.workbench stream keys', () => {
    for (const [code, resource] of Object.entries(resources)) {
      const workbench = (
        (resource.translation as { ruankao?: { questionBank?: { workbench?: Record<string, unknown> } } })
          .ruankao?.questionBank?.workbench ?? {}
      )
      expect('stream' in workbench, `${code} still has questionBank.workbench.stream`).toBe(false)
      expect('stopGeneration' in workbench, `${code} still has questionBank.workbench.stopGeneration`).toBe(false)
    }
  })
})
