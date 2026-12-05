import { describe, it, expect } from 'vitest'

import { tableLabel } from './TransferStageList'

// setup.ts mocks useTranslation so t returns the key string; the pure
// tableLabel helper just needs an identity t.
const t = (key: string) => key

describe('tableLabel', () => {
  it('maps the format-v6 summary tables to their i18n keys', () => {
    expect(tableLabel(t, 'chat_context_pref')).toBe(
      'dataManagement.tables.chat_context_pref'
    )
    expect(tableLabel(t, 'model_essay_mark')).toBe(
      'dataManagement.tables.model_essay_mark'
    )
    expect(tableLabel(t, 'ruankao_essay_structure')).toBe(
      'dataManagement.tables.ruankao_essay_structure'
    )
  })

  it('returns unknown table keys unchanged', () => {
    expect(tableLabel(t, 'some_future_table')).toBe('some_future_table')
  })
})
