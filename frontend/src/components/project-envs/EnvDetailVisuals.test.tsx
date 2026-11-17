import { render, screen } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import { EnvTimeline } from './EnvTimeline'
import { StatTiles } from './StatTiles'
import { TechStackCards } from './TechStackCards'
import { TuningFlow } from './TuningFlow'
import { ProblemSolutionCards } from './ProblemSolutionCards'
import { accentOf } from './env-accent'
import { isForbiddenStat } from '@/lib/utils/env-structure'
import type { FlowStep, ProblemPair, TechItem } from '@/lib/utils/env-structure'

// useTranslation is mocked globally in setup.ts (t returns the key string)
const accent = accentOf('project_env:render-test')

describe('EnvTimeline', () => {
  it('renders both labels and the month badge', () => {
    render(<EnvTimeline start="2024.12" end="2025.09" months={10} accent={accent} />)
    const el = screen.getByTestId('env-detail-timeline')
    expect(el.textContent).toContain('2024.12')
    expect(el.textContent).toContain('2025.09')
    expect(el.textContent).toContain('projectEnvs.spanMonths')
  })

  it('single side → only that label, no badge; both empty → nothing', () => {
    const { rerender } = render(
      <EnvTimeline start="2024.12" end={null} months={null} accent={accent} />
    )
    expect(screen.getByTestId('env-detail-timeline').textContent).not.toContain('spanMonths')
    rerender(<EnvTimeline start={null} end={null} months={null} accent={accent} />)
    expect(screen.queryByTestId('env-detail-timeline')).not.toBeInTheDocument()
  })
})

describe('StatTiles', () => {
  it('renders static and trend tiles; trend row is role=img with aria-label', () => {
    render(
      <StatTiles
        items={[
          { value: '96%', unit: '', label: '问答准确率' },
          { value: '92%', unit: '', label: '准确率', trendFrom: '78%', direction: 'up' },
        ]}
      />
    )
    expect(screen.getAllByTestId('env-detail-metric-card')).toHaveLength(1)
    const trend = screen.getByTestId('env-detail-metric-trend')
    // role=img 数值行是卡片内的 span（testid 挂在外层卡片上）
    const row = trend.querySelector('[role="img"]')
    expect(row?.getAttribute('aria-label')).toContain('projectEnvs.detailMetricTrendAria')
    expect(trend.textContent).toContain('78%')
    expect(trend.textContent).toContain('92%')
  })

  it('卡容器挂完整语境 title：静态卡=label，趋势卡=from → to label', () => {
    render(
      <StatTiles
        items={[
          { value: '96%', unit: '', label: '问答准确率' },
          { value: '2.1秒', unit: '', label: 'P99降至', trendFrom: '9秒', direction: 'down' },
        ]}
      />
    )
    expect(screen.getByTestId('env-detail-metric-card').getAttribute('title')).toBe('问答准确率')
    expect(screen.getByTestId('env-detail-metric-trend').getAttribute('title')).toBe(
      '9秒 → 2.1秒 P99降至'
    )
  })

  it('fewer than 2 tiles → renders nothing', () => {
    render(<StatTiles items={[{ value: '96%', unit: '', label: 'x' }]} />)
    expect(screen.queryByTestId('env-detail-metrics')).not.toBeInTheDocument()
  })

  it('人员 label + 人单位不出卡（三层禁令的卡级谓词直接断言）', () => {
    // 实况样例「项目团队共18人」在 extractEnvStats 的 item 级谓词被拦
    expect(isForbiddenStat({ value: '18', unit: '人', label: '项目团队共' })).toBe(true)
    // 容量卡不误杀：数字+人但无人员语境词
    expect(isForbiddenStat({ value: '2000', unit: '人', label: '压测同时在线' })).toBe(false)
  })
})

describe('TechStackCards', () => {
  const items: TechItem[] = Array.from({ length: 10 }, (_, i) => ({
    name: `Tech ${i + 1}`,
    version: i === 1 ? null : `${i}.0`,
    kind: 'database',
  }))

  it('shows 8 cards, omits dash for missing version, +N overflow card with full names in title', () => {
    render(<TechStackCards items={items} accent={accent} narrative="narrative text" />)
    expect(screen.getAllByTestId('env-detail-tech-card')).toHaveLength(8)
    expect(screen.getByText('Tech 2')).toBeInTheDocument()
    expect(screen.getByText('Tech 2').parentElement?.textContent).not.toContain('—')
    const overflow = screen.getByText('+2')
    expect(overflow.getAttribute('title')).toBe('Tech 9、Tech 10')
    expect(screen.getByText('narrative text')).toBeInTheDocument()
  })

  it('命中术语表的卡：title 为「完整名 + 换行 + 解释键」（t mock 返回 key 串）', () => {
    render(
      <TechStackCards
        items={[
          { name: 'Redis', version: '7.2', kind: 'cache' },
          { name: 'Google OR-Tools', version: null, kind: 'solver' },
        ]}
        accent={accent}
        narrative=""
      />
    )
    const redis = screen.getByText('Redis')
    expect(redis.getAttribute('title')).toMatch(/^Redis\n/)
    expect(redis.getAttribute('title')).toContain('projectEnvs.glossary.redis')
    const orTools = screen.getByText('Google OR-Tools')
    expect(orTools.getAttribute('title')).toMatch(/^Google OR-Tools\n/)
    expect(orTools.getAttribute('title')).toContain('projectEnvs.glossary.or-tools')
  })

  it('未命中术语表的卡：title 保持原技术名，行为不变', () => {
    render(
      <TechStackCards
        items={[{ name: 'Tech X', version: null, kind: 'other' }]}
        accent={accent}
        narrative=""
      />
    )
    expect(screen.getByText('Tech X').getAttribute('title')).toBe('Tech X')
  })

  it('overflow 卡 title 仍是纯名字列表：名字即使命中术语表也不带解释', () => {
    const many: TechItem[] = [
      ...Array.from({ length: 8 }, (_, i) => ({
        name: `Tech ${i + 1}`,
        version: null,
        kind: 'other' as const,
      })),
      { name: 'Redis', version: null, kind: 'cache' as const },
      { name: 'Kafka', version: null, kind: 'framework' as const },
    ]
    render(<TechStackCards items={many} accent={accent} narrative="" />)
    const overflowTitle = screen.getByText('+2').getAttribute('title')
    expect(overflowTitle).toBe('Redis、Kafka')
    expect(overflowTitle).not.toContain('\n')
    expect(overflowTitle).not.toContain('projectEnvs.glossary')
  })
})

describe('TuningFlow', () => {
  const steps: FlowStep[] = [
    {
      kind: 'lead',
      title: '系统进入性能攻坚阶段',
      body: '压测发现P99高达9秒，耗时主要集中于初始解构造与搜索。',
    },
    {
      kind: 'action',
      title: '调整首次解策略为最短路径启发式',
      body: '大幅缩短求解器初始解构造时间。',
    },
    {
      kind: 'action',
      title: '设定求解时限与开启并行搜索',
      body: '避免个别大实例无限耗时并利用多核算力。',
    },
    {
      kind: 'outcome',
      title: '',
      body: '排线接口P99降至2.1秒，灰度上线并通过终验。',
      metrics: [
        {
          label: 'P99',
          from: '9秒',
          to: '2.1秒',
          direction: 'down',
          context: 'P99由9秒降至2.1秒',
        },
      ],
    },
  ]

  it('renders flowchart card structure with 01/02 badges, stage titles, metric capsules, and arrows', () => {
    render(<TuningFlow steps={steps} accent={accent} original="原始调优文本完整内容" />)

    // Flow container
    expect(screen.getByTestId('env-detail-tuning-flow')).toBeInTheDocument()

    // Lead stage
    const lead = screen.getByTestId('env-detail-tuning-lead')
    expect(lead).toBeInTheDocument()
    expect(lead.textContent).toContain('00')
    expect(lead.textContent).toContain('系统进入性能攻坚阶段')

    // Action stages with 01, 02 numbers
    const step1 = screen.getByTestId('env-detail-step-1')
    expect(step1).toBeInTheDocument()
    expect(step1.textContent).toContain('01')
    expect(step1.textContent).toContain('调整首次解策略为最短路径启发式')

    const step2 = screen.getByTestId('env-detail-step-2')
    expect(step2).toBeInTheDocument()
    expect(step2.textContent).toContain('02')
    expect(step2.textContent).toContain('设定求解时限与开启并行搜索')

    // Outcome stage with metric capsule
    const outcome = screen.getByTestId('env-detail-tuning-outcome')
    expect(outcome).toBeInTheDocument()
    expect(outcome.textContent).toContain('projectEnvs.detailOutcome')
    expect(outcome.textContent).toContain('P99')
    expect(outcome.textContent).toContain('9秒')
    expect(outcome.textContent).toContain('2.1秒')

    // Original collapsible
    expect(screen.getByText('projectEnvs.detailOriginalText')).toBeInTheDocument()
  })

  it('applies Excalidraw blueprint whiteboard styles (grid canvas, dashed spine, tilted badges, teal arrows, and metric styling)', () => {
    const { container } = render(
      <TuningFlow steps={steps} accent={accent} original="原始调优文本完整内容" />
    )

    // Blueprint grid whiteboard canvas
    const canvas = container.querySelector('.bg-\\[size\\:16px_16px\\]')
    expect(canvas).toBeInTheDocument()
    expect(canvas?.className).toContain('border-teal-200/60')
    expect(canvas?.className).toContain('bg-teal-50/15')

    // Central dashed spine line
    const spine = canvas?.querySelector('.border-dashed')
    expect(spine).toBeInTheDocument()
    expect(spine?.className).toContain('border-teal-400/50')

    // Step cards blueprint color contrast
    const lead = screen.getByTestId('env-detail-tuning-lead')
    expect(lead.className).toContain('border-sky-300')
    expect(lead.className).toContain('bg-sky-50/90')

    const step1 = screen.getByTestId('env-detail-step-1')
    expect(step1.className).toContain('border-teal-300')
    expect(step1.className).toContain('bg-teal-50/80')

    const outcome = screen.getByTestId('env-detail-tuning-outcome')
    expect(outcome.className).toContain('border-emerald-400')
    expect(outcome.className).toContain('bg-emerald-50/90')

    // Playful rotation badges
    const leadBadge = lead.querySelector('span.-rotate-1')
    expect(leadBadge).toBeInTheDocument()
    expect(leadBadge?.textContent).toBe('00')

    const step1Badge = step1.querySelector('span.rotate-1')
    expect(step1Badge).toBeInTheDocument()
    expect(step1Badge?.textContent).toBe('01')

    const step2 = screen.getByTestId('env-detail-step-2')
    const step2Badge = step2.querySelector('span.-rotate-1')
    expect(step2Badge).toBeInTheDocument()
    expect(step2Badge?.textContent).toBe('02')

    const outcomeBadge = outcome.querySelector('span.rotate-1')
    expect(outcomeBadge).toBeInTheDocument()

    // 3 connector arrows between 4 stages
    const arrows = canvas?.querySelectorAll('.border-teal-300\\/80')
    expect(arrows).toHaveLength(3)
    arrows?.forEach((arrow) => {
      expect(arrow.className).toContain('text-teal-600')
      expect(arrow.className).toContain('bg-teal-50')
    })

    // Outcome metric chip with strikethrough from-value and green arrow
    const chip = outcome.querySelector('span.font-mono')
    expect(chip?.className).toContain('border-emerald-400/50')
    expect(chip?.className).toContain('bg-emerald-100/70')
    const strike = chip?.querySelector('.line-through')
    expect(strike).toBeInTheDocument()
    expect(strike?.textContent).toBe('9秒')
    expect(chip?.textContent).toContain('2.1秒')
  })

  it('fewer than 2 steps → renders nothing', () => {
    const { container } = render(
      <TuningFlow
        steps={[{ kind: 'lead', title: '单步', body: '无后续' }]}
        accent={accent}
        original="x"
      />
    )
    expect(container).toBeEmptyDOMElement()
  })
})

describe('ProblemSolutionCards', () => {
  const pairs: ProblemPair[] = [
    {
      problem: '超大规模订单使距离矩阵计算耗时不可控',
      solution: '利用OSRM离线预计算门店间距离矩阵并缓存于Redis。',
    },
    {
      problem: '城配业务约束复杂难以直接表达',
      solution: '采用软时间窗惩罚与容量约束相结合的建模方式。',
    },
  ]

  it('renders paired blue/green contrast cards with Challenge/Q and Solution/A badges', () => {
    render(<ProblemSolutionCards pairs={pairs} intro="项目攻坚解决两个关键问题" accent={accent} />)

    expect(screen.getByTestId('env-detail-pairs')).toBeInTheDocument()
    expect(screen.getByText('项目攻坚解决两个关键问题')).toBeInTheDocument()

    // Pair 0
    const p0 = screen.getByTestId('env-detail-pair-problem-0')
    expect(p0.textContent).toContain('Challenge / Q1')
    expect(p0.textContent).toContain('超大规模订单使距离矩阵计算耗时不可控')

    const s0 = screen.getByTestId('env-detail-pair-solution-0')
    expect(s0.textContent).toContain('Solution / A1')
    expect(s0.textContent).toContain('OSRM离线预计算')

    // Pair 1
    const p1 = screen.getByTestId('env-detail-pair-problem-1')
    expect(p1.textContent).toContain('Challenge / Q2')
    expect(p1.textContent).toContain('城配业务约束复杂难以直接表达')

    const s1 = screen.getByTestId('env-detail-pair-solution-1')
    expect(s1.textContent).toContain('Solution / A2')
    expect(s1.textContent).toContain('软时间窗惩罚')
  })

  it('neutral card fallback when solution is null (zero text loss)', () => {
    const neutralPairs: ProblemPair[] = [
      { problem: '只有问题描述的段落文本，无法提取对策', solution: null },
    ]
    render(<ProblemSolutionCards pairs={neutralPairs} intro="" accent={accent} />)

    const p0 = screen.getByTestId('env-detail-pair-problem-0')
    expect(p0.textContent).toContain('只有问题描述的段落文本，无法提取对策')
    expect(screen.queryByTestId('env-detail-pair-solution-0')).not.toBeInTheDocument()
  })

  it('empty pairs → renders nothing', () => {
    const { container } = render(<ProblemSolutionCards pairs={[]} intro="" accent={accent} />)
    expect(container).toBeEmptyDOMElement()
  })
})
