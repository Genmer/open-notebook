import { describe, it, expect } from 'vitest'
import {
  isMonth,
  monthIndex,
  nowMonth,
  shiftMonth,
  latestAllowedEnd,
  spanMonths,
  validatePeriod,
  parseMonthsFromText,
  inferDefaultPeriod,
  isPeriodValid,
  DEFAULT_RECOMMENDED_SPAN_MONTHS,
  MIN_END_AGE_MONTHS,
} from './project-env-time'

// Fixed "now" so R3 assertions don't drift with the calendar.
const NOW = new Date(2026, 9, 15) // 2026.10

describe('project-env-time', () => {
  it('validates YYYY.MM format', () => {
    expect(isMonth('2024.05')).toBe(true)
    expect(isMonth('2024.13')).toBe(false)
    expect(isMonth('2024.5')).toBe(false)
    expect(isMonth('')).toBe(false)
    expect(isMonth(null)).toBe(false)
  })

  it('indexes and shifts months across year boundaries', () => {
    expect(monthIndex('2024.01')).toBe(2024 * 12 + 1)
    expect(shiftMonth('2024.01', -1)).toBe('2023.12')
    expect(shiftMonth('2023.12', 1)).toBe('2024.01')
    expect(shiftMonth('2024.07', 6)).toBe('2025.01')
  })

  it('computes nowMonth and latestAllowedEnd (13 months back)', () => {
    expect(nowMonth(NOW)).toBe('2026.10')
    expect(latestAllowedEnd(NOW)).toBe('2025.09')
  })

  it('computes inclusive span', () => {
    expect(spanMonths('2024.01', '2024.06')).toBe(6)
    expect(spanMonths('2024.01', '2024.05')).toBe(5)
    expect(spanMonths('2024.01', null)).toBeNull()
  })

  it('R1: missing or inverted period blocks both modes', () => {
    expect(validatePeriod(null, '2024.06', 'real')).toEqual([
      { rule: 'R1', severity: 'block' },
    ])
    expect(validatePeriod('2024.06', '2024.01', 'mock')).toEqual([
      { rule: 'R1', severity: 'block' },
    ])
  })

  it('R2: span outside 6-10 warns for real, blocks for mock', () => {
    // 5 months
    const realShort = validatePeriod('2024.01', '2024.05', 'real', NOW)
    expect(realShort).toEqual([{ rule: 'R2', severity: 'warn', span_months: 5 }])
    const mockShort = validatePeriod('2024.01', '2024.05', 'mock', NOW)
    expect(mockShort[0].severity).toBe('block')
    // 11 months
    expect(validatePeriod('2024.01', '2024.11', 'real', NOW)[0]).toMatchObject({
      rule: 'R2',
      severity: 'warn',
    })
    // exactly 10 months is legal
    expect(validatePeriod('2024.01', '2024.10', 'real', NOW)).toEqual([])
  })

  it('R3: end newer than 13 months ago warns (real) / blocks (mock)', () => {
    // 2025.10 is only 12 months before 2026.10, span itself is fine
    const real = validatePeriod('2025.01', '2025.10', 'real', NOW)
    expect(real).toEqual([
      { rule: 'R3', severity: 'warn', latest_allowed_end: '2025.09' },
    ])
    const mock = validatePeriod('2025.01', '2025.10', 'mock', NOW)
    expect(mock[0].severity).toBe('block')
    // end exactly at the boundary (2025.09) passes
    expect(validatePeriod('2025.02', '2025.09', 'mock', NOW)).toEqual([])
  })

  it('collects multiple violations', () => {
    // 4 months ending way too late: R2 + R3 together
    const violations = validatePeriod('2026.01', '2026.04', 'mock', NOW)
    expect(violations.map((v) => v.rule)).toEqual(['R2', 'R3'])
  })

  it('parses YYYY.MM phrases from keyword text', () => {
    expect(parseMonthsFromText('MES 2023.05 到 2024.01 上线')).toEqual([
      '2023.05',
      '2024.01',
    ])
    expect(parseMonthsFromText('汽车零部件、MES、高并发质检')).toEqual([])
    expect(parseMonthsFromText('2023.13 不是合法月份')).toEqual([])
  })

  it('inferDefaultPeriod produces expected 7-month span ending 13 months ago', () => {
    const period = inferDefaultPeriod(NOW)
    expect(period).toEqual({ start: '2025.03', end: '2025.09' })
    expect(spanMonths(period.start, period.end)).toBe(DEFAULT_RECOMMENDED_SPAN_MONTHS)
    expect(validatePeriod(period.start, period.end, 'mock', NOW)).toEqual([])
    expect(validatePeriod(period.start, period.end, 'real', NOW)).toEqual([])
    expect(isPeriodValid(period.start, period.end, NOW)).toBe(true)
  })

  it('inferDefaultPeriod produces R1/R2/R3 compliant periods across all 12 months across multiple years', () => {
    for (let year = 2024; year <= 2028; year++) {
      for (let month = 0; month < 12; month++) {
        const date = new Date(year, month, 15)
        const { start, end } = inferDefaultPeriod(date)

        // R1: YYYY.MM format and start <= end
        expect(isMonth(start)).toBe(true)
        expect(isMonth(end)).toBe(true)
        expect(monthIndex(end)).toBeGreaterThanOrEqual(monthIndex(start))

        // R2: span is exactly recommended 7 months (between 6 and 10)
        const span = spanMonths(start, end)
        expect(span).toBe(7)
        expect(span).toBe(DEFAULT_RECOMMENDED_SPAN_MONTHS)

        // R3: end is at least 13 months before the given date
        const age = monthIndex(nowMonth(date)) - monthIndex(end)
        expect(age).toBeGreaterThanOrEqual(MIN_END_AGE_MONTHS)
        expect(age).toBe(13)

        // Both start and end within the last 2 years (<= 24 months)
        const startAge = monthIndex(nowMonth(date)) - monthIndex(start)
        expect(startAge).toBeLessThanOrEqual(24)

        // Full validation returns 0 violations in both mock and real modes
        expect(validatePeriod(start, end, 'mock', date)).toEqual([])
        expect(validatePeriod(start, end, 'real', date)).toEqual([])
        expect(isPeriodValid(start, end, date)).toBe(true)
      }
    }
  })

  it('inferDefaultPeriod defaults to current date when omitted', () => {
    const period = inferDefaultPeriod()
    expect(isMonth(period.start)).toBe(true)
    expect(isMonth(period.end)).toBe(true)
    expect(spanMonths(period.start, period.end)).toBe(DEFAULT_RECOMMENDED_SPAN_MONTHS)
    expect(isPeriodValid(period.start, period.end)).toBe(true)
  })

  it('isPeriodValid correctly verifies period compliance', () => {
    expect(isPeriodValid('2025.02', '2025.09', NOW)).toBe(true)
    expect(isPeriodValid('2025.03', '2025.09', NOW)).toBe(true)
    expect(isPeriodValid(null, '2025.09', NOW)).toBe(false)
    expect(isPeriodValid('2025.09', '2025.03', NOW)).toBe(false)
    expect(isPeriodValid('2025.06', '2025.09', NOW)).toBe(false) // 4 months < 6
    expect(isPeriodValid('2024.01', '2025.01', NOW)).toBe(false) // 13 months > 10
    expect(isPeriodValid('2025.01', '2026.01', NOW)).toBe(false) // end too recent (<13 months)
  })
})
