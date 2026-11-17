// 项目环境六字段密集中文散文 → 结构化视图数据（指标卡/技术栈卡/流程图/配对卡/角色头衔）。
// 全部纯函数：对任意输入（空串/超长/英文/乱码/千分位/换行）安全返回空结果，绝不抛错；
// 调用方以条数门槛决定回退纯文本。正则使用 lookbehind，需现代浏览器内核（Safari≥16.4）。

const SCAN_LIMIT = 2000
const YEAR_RE = /^(19|20)\d{2}$/
const SEPS = '，。；：、（）'
const stripComma = (s: string) => s.replace(/,/g, '')

export interface StatItem {
  /** 静态卡：数值文本（千分位已剥逗号，含万/亿前缀）；趋势卡：终点值含单位 */
  value: string
  /** 静态卡单位字符（人/条/%…）；趋势卡恒 ''（from/to 自带单位） */
  unit: string
  /** 数字所在短句的上下文窗口（前≤10 字 + 后≤6 字，已剥前缀动词） */
  label: string
  /** 趋势卡起点值含单位（如 '78%' / '360万元'）；存在即为趋势卡 */
  trendFrom?: string
  /** 趋势方向，只决定 Trending 图标形状，不编码好坏 */
  direction?: 'up' | 'down'
}

export type TechKind = 'solver' | 'model' | 'database' | 'framework' | 'cache' | 'map' | 'other'

export interface TechItem {
  /** 原文名（按首次出现排序）；英文整句残留时为通过词过滤的末词 */
  name: string
  /** '9.11' / '3' / null（无版本段） */
  version: string | null
  kind: TechKind
}

export interface TrendChip {
  /** 指标 token 如 'P99'；同句改善对无 token 时为 '' */
  label: string
  from: string
  to: string
  direction: 'up' | 'down'
  /** 成果溯源：chip 数字所在的来源句原文（跨句对=前文命中句），供 title 展示 */
  context?: string
}

export interface FlowStep {
  /** lead=语境引入 / action=编号步骤 / outcome=成果收口 */
  kind: 'lead' | 'action' | 'outcome'
  /** lead/action：派生短标题 ≤20 字（超出截断的尾巴并入 body，零丢字）；outcome 恒 '' */
  title: string
  body: string
  /** 仅 outcome：改善型成果 chips，≤3 */
  metrics?: TrendChip[]
}

export interface ProblemPair {
  /** 问题句；段内分离双失败或非空短段时为整段文本（渲染中性单卡，零丢失） */
  problem: string
  /** 解决文本；null → 只渲染问题侧 */
  solution: string | null
}

export interface ProblemPairBlock {
  /** 首个枚举标记前的总起句，可为 '' */
  intro: string
  pairs: ProblemPair[]
}

// ---------- 指标（只扫 background；scale 整字段按「规模段落」退出展示与扫描） ----------

const UNIT = '(%|秒|小时|分钟|人|条|家|元|个|张|次|台|辆|单|字|页|核|卡)'
// 千分位分组允许（产出 value 时剥逗号）；(?<!\d,) 杀「12,00人」这类畸形组尾巴
const NUMPAT = '(\\d{1,3}(?:,\\d{3})+(?:\\.\\d+)?|\\d{1,7}(?:\\.\\d{1,3})?)'
const STATIC_RE = new RegExp(
  '(?<![A-Za-z0-9.])(?<!\\d,)(约|超过|高达|仅为|共|达|近|平均|逾)?\\s*' +
    NUMPAT +
    '(万|亿)?\\s*' +
    UNIT,
  'g'
)
const UP = '(提升到|提升至|提高到|提高至|升至|升到|增长到|增长至)'
const DOWN = '(降至|下降到|下降至|降到|压缩到|压缩至)'
// TUNIT 吃复合单位（万元/亿元/万条…）；(?!\d*年) 必须带 \d* 前缀，单 (?!年) 会被贪婪回溯绕过
const TUNIT = '((?:万|亿)?(?:元|%|秒|小时|分钟|人|条|家|个|次)?)'
const TNUM = '(\\d{1,3}(?:,\\d{3})+|\\d{1,7}(?:\\.\\d{1,3})?)(?!\\d*年)'
const TREND_RE = new RegExp(
  '(?<![A-Za-z0-9.])(?:由|从)?\\s*约?\\s*' +
    TNUM +
    '\\s*' +
    TUNIT +
    '\\s*(?:' +
    UP +
    '|' +
    DOWN +
    ')\\s*约?\\s*' +
    TNUM +
    '\\s*' +
    TUNIT,
  'g'
)

function labelOf(text: string, start: number, end: number): string {
  let pre = ''
  for (let i = start - 1; i >= 0 && i >= start - 24; i--) {
    if (SEPS.includes(text[i])) break
    pre = text[i] + pre
  }
  pre = pre.replace(/(约|超过|高达|仅为|共|达|近|平均|逾|由|从)+$/, '')
  if (pre.length > 10) pre = pre.slice(-10)
  let post = ''
  for (let i = end; i < text.length && i < end + 24; i++) {
    if (SEPS.includes(text[i])) break
    post += text[i]
  }
  if (post.length > 6) post = post.slice(0, 6)
  return pre + post
}

// 存量环境禁词兜底（人员/规模/资金三层禁令的卡级防线）：提示词禁写三类信息
// 只约束新生成，改造前生成的存量文本仍可能带禁词。含禁词的子句不再出指标卡。
// 与后端 open_notebook/domain/project_env_cleaner.py 的 FORBIDDEN_PHRASES
// 口径对齐、机制不同（那边句级清洗、这边卡级过滤），故此表更宽：
// 「项目团队」等在清洗层是语境词（保护无数字团队叙事），在卡层直接禁出。
export const FORBIDDEN_STAT_PHRASES = [
  '合同金额',
  '合同额',
  '中标金额',
  '投资额',
  '团队规模',
  '团队人数',
  '人员规模',
  '人员数量',
  '人员构成',
  '团队成员',
  '岗位编制',
  '项目团队',
  '项目规模',
  '用户规模',
  '用户量',
  '用户数',
  '注册用户',
  '月活跃用户',
  '日活跃用户',
  '月活',
  '日活',
  '在线用户',
] as const

// 子句窗口比 labelOf 的前10后6截断宽：禁词落在 label 窗口外时仍要整卡丢弃
const CLAUSE_SEPS = SEPS + '\n,;:'

function clauseAround(text: string, start: number, end: number): string {
  let from = start
  while (from > 0 && !CLAUSE_SEPS.includes(text[from - 1])) from--
  let to = end
  while (to < text.length && !CLAUSE_SEPS.includes(text[to])) to++
  return text.slice(from, to)
}

function clauseForbidden(text: string, start: number, end: number): boolean {
  const clause = clauseAround(text, start, end)
  return FORBIDDEN_STAT_PHRASES.some((p) => clause.includes(p))
}

// 卡级兜底谓词（子句窗口之外的语义复核）：label 词表 / 资金值 / 人员值。
// 不做 unit=人 整体封杀——「2000人同时在线压测」这类容量卡是论文量化骨架
// （语境过滤先行）；人员值仅在与人员语境 label 同卡时丢弃。
const FORBIDDEN_LABEL_RE =
  /(团队|人员|员工|成员|岗位|编制|合同|投资|预算|造价|中标|回款|经费|成本|规模|用户量|用户数|注册用户|月活|日活)/
const PERSONNEL_LABEL_RE = /(团队|人员|员工|成员|岗位|编制)/
const FUNDS_VALUE_RE = /[￥¥]|(万|亿)元/

export function isForbiddenStat(item: StatItem): boolean {
  if (FORBIDDEN_LABEL_RE.test(item.label)) return true
  if (FUNDS_VALUE_RE.test(item.value) || FUNDS_VALUE_RE.test(item.trendFrom ?? '')) {
    return true
  }
  // 静态金额卡的「元」落在 unit 上（value='1200万' + unit='元'），补一刀
  if (item.unit === '元') return true
  if (item.unit === '人' && PERSONNEL_LABEL_RE.test(item.label)) return true
  return false
}

function scanTrends(text: string): { range: [number, number]; item: StatItem }[] {
  const out: { range: [number, number]; item: StatItem }[] = []
  for (const m of text.matchAll(TREND_RE)) {
    const from = m[1] ?? ''
    const to = m[5] ?? ''
    if (YEAR_RE.test(from) && YEAR_RE.test(to)) continue // 裸年份区间非指标
    const start = m.index ?? 0
    const end = start + m[0].length
    // 禁词子句内的趋势命中整体丢弃；同子句的静态命中也按同一规则丢弃
    if (clauseForbidden(text, start, end)) continue
    const item: StatItem = {
      trendFrom: stripComma(from) + (m[2] ?? ''),
      value: stripComma(to) + (m[6] ?? ''),
      unit: '',
      label: labelOf(text, start, end),
      direction: m[3] ? 'up' : 'down',
    }
    if (isForbiddenStat(item)) continue
    out.push({ range: [start, end], item })
  }
  return out
}

function scanStatics(text: string, trendRanges: [number, number][]): StatItem[] {
  const out: StatItem[] = []
  for (const m of text.matchAll(STATIC_RE)) {
    const start = m.index ?? 0
    const end = start + m[0].length
    // 与 trend 匹配区间重叠的静态命中跳过，避免同一数字出两张卡
    if (trendRanges.some(([a, b]) => start < b && end > a)) continue
    // 禁词子句内的静态命中整体丢弃（数字本身含禁词语义时连同子句消失）
    if (clauseForbidden(text, start, end)) continue
    const item: StatItem = {
      value: stripComma(m[2] ?? '') + (m[3] ?? ''),
      unit: m[4] ?? '',
      label: labelOf(text, start, end),
    }
    if (isForbiddenStat(item)) continue
    out.push(item)
  }
  return out
}

export function extractEnvStats(background: string): StatItem[] {
  const src = (background || '').slice(0, SCAN_LIMIT)
  const picked: StatItem[] = []
  const seenT = new Set<string>()
  const seenV = new Set<string>()
  const trendRanges: [number, number][] = []
  for (const { range, item } of scanTrends(src)) {
    trendRanges.push(range)
    if (picked.filter((p) => p.trendFrom).length >= 2) continue
    const k = (item.trendFrom ?? '') + item.value
    if (seenT.has(k)) continue
    seenT.add(k)
    picked.push(item)
  }
  for (const item of scanStatics(src, trendRanges)) {
    if (picked.length >= 4) break
    const k = item.value + item.unit
    if (seenV.has(k)) continue
    seenV.add(k)
    picked.push(item)
  }
  return picked
}

// ---------- 技术栈（只扫 tech_background，两轮抽取） ----------

const VER_RE =
  /([A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*(?:\s+[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*)*)\s+(v?\d+(?:\.\d+){0,3})(?![A-Za-z0-9.])/g
const NAME_RE =
  /[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*(?:\s+[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*)*/g

// 词过滤：≤4 词且每词含大写字母或 -.（去除下划线匹配，杀英文半句误吞）
const wordsOk = (name: string) => {
  const ws = name.split(/\s+/)
  return ws.length <= 4 && ws.every((w) => /[A-Z.-]/.test(w))
}

export const DISALLOWED_TECH_NAMES: ReadonlySet<string> = new Set([
  // 数据格式与序列化
  'geojson',
  'json',
  'xml',
  'yaml',
  'yml',
  'protobuf',
  'proto',
  'csv',
  'bson',

  // 空间几何对象类型 (GIS / GeoJSON / WKT)
  'polygon',
  'multipolygon',
  'point',
  'multipoint',
  'linestring',
  'multilinestring',
  'geometry',
  'geometrycollection',
  'feature',
  'featurecollection',

  // 基础数据类型 / 语言及数据库类型
  'string',
  'integer',
  'int',
  'bigdecimal',
  'bigint',
  'tinyint',
  'smallint',
  'long',
  'short',
  'byte',
  'double',
  'float',
  'decimal',
  'numeric',
  'boolean',
  'bool',
  'char',
  'varchar',
  'text',
  'clob',
  'blob',
  'date',
  'datetime',
  'timestamp',

  // DDL / DML / SQL 关键字及表结构名词
  'ddl',
  'dml',
  'dql',
  'dcl',
  'table',
  'database',
  'view',
  'index',
  'trigger',
  'procedure',
  'function',
  'schema',
  'primary key',
  'foreign key',
  'constraint',
  'unique',
  'default',
  'null',
  'not null',
  'create',
  'alter',
  'drop',
  'truncate',
  'select',
  'insert',
  'update',
  'delete',
  'top',

  // 泛化胶水词：单独或拼在真名后都不是技术（用户点名 Key / Web API / Dubbo RPC）
  'key',
  'value',
  'id',
  'token',
  'url',
  'uri',
  'web api',
  'api',
  'rpc',
  'web',
  'sdk',
])

const DISALLOWED_DATA_OR_GEOMETRY_WORDS = new Set([
  'geojson',
  'json',
  'xml',
  'yaml',
  'yml',
  'protobuf',
  'proto',
  'polygon',
  'multipolygon',
  'point',
  'multipoint',
  'linestring',
  'multilinestring',
  'geometry',
  'geometrycollection',
  'string',
  'integer',
  'bigdecimal',
  'bigint',
  'varchar',
  // 胶水词按词匹配：Dubbo RPC / Web API 这类拼接名整条丢弃
  'key',
  'value',
  'id',
  'token',
  'url',
  'uri',
  'api',
  'rpc',
  'web',
  'sdk',
])

const TOP_METRIC_RE = /^top(-[a-z0-9]+)?$/

export function isDisallowedTech(name: string): boolean {
  const trimmed = name.trim()
  if (!trimmed) return true
  if (trimmed.includes('_')) return true
  const lower = trimmed.toLowerCase()
  if (DISALLOWED_TECH_NAMES.has(lower)) return true
  if (TOP_METRIC_RE.test(lower)) return true
  const words = lower.split(/\s+/)
  if (words.some((w) => TOP_METRIC_RE.test(w) || DISALLOWED_DATA_OR_GEOMETRY_WORDS.has(w))) return true
  return false
}

const KIND_MATCHERS: ReadonlyArray<readonly [TechKind, RegExp]> = [
  ['cache', /redis|memcached/],
  ['map', /osrm|postgis|arcgis|valhalla|gis/],
  ['solver', /or-tools|gurobi|cplex|optaplanner/],
  ['model', /qwen|llama|bge|mistral|glm|deepseek|bert|gpt|embed/],
  ['database', /postgres|mysql|mongo|milvus|surreal|clickhouse|sqlite|oracle|elasticsearch|faiss/],
  [
    'framework',
    /spring|vllm|fastapi|django|flask|netty|kafka|rabbitmq|rocketmq|kubernetes|k8s|docker|vue|react|next|agentscope|langchain|autogen|crewai|llamaindex|langgraph|dashscope/,
  ],
]

export function extractTechs(techBackground: string): TechItem[] {
  const text = (techBackground || '').slice(0, SCAN_LIMIT)
  const byName = new Map<string, { name: string; version: string | null; index: number }>()
  const yearBlacklist = new Set<string>()
  for (const m of text.matchAll(VER_RE)) {
    let name: string = m[1] ?? ''
    const version = m[2] ?? ''
    const start = m.index ?? 0
    const end = start + (m[0]?.length ?? 0)

    // 拦截包含下划线的变量名/表名模式
    if ((start > 0 && text[start - 1] === '_') || (end < text.length && text[end] === '_')) {
      continue
    }

    // 版本号本身是年份 → 丢弃，且名称入假名黑名单（防「Spring 2024年度」的 Spring）
    if (/^\d{4}$/.test(version) && +version >= 1900 && +version <= 2099) {
      yearBlacklist.add(name.toLowerCase())
      continue
    }
    if (!wordsOk(name)) name = name.split(/\s+/).pop() ?? name // 半句名退化为末词
    if (!wordsOk(name)) continue
    if (isDisallowedTech(name)) continue
    if (yearBlacklist.has(name.toLowerCase())) continue
    const key = name.toLowerCase()
    if (!byName.has(key)) byName.set(key, { name, version, index: start })
  }
  for (const m of text.matchAll(NAME_RE)) {
    const name = m[0]
    const start = m.index ?? 0
    const end = start + name.length

    // 拦截包含下划线的变量名/表名模式（如 correct_area_map, gis_area_map 等）
    if ((start > 0 && text[start - 1] === '_') || (end < text.length && text[end] === '_')) {
      continue
    }

    if (/^[A-Z]+$/.test(name)) continue // 纯大写缩写（VRPTW/RAG/AI）
    const words = name.split(/\s+/)
    if (words.length > 4) continue
    if (words.some((w) => !/[A-Z.-]/.test(w))) continue
    if (name.length > 40) continue
    if (isDisallowedTech(name)) continue
    if (yearBlacklist.has(name.toLowerCase())) continue
    const key = name.toLowerCase()
    if ([...byName.keys()].some((k) => k.includes(key) || key.includes(k))) continue
    if (!byName.has(key)) byName.set(key, { name, version: null, index: start })
  }
  return [...byName.values()]
    .sort((a, b) => a.index - b.index)
    .slice(0, 12)
    .map(({ name, version }) => {
      const hit = KIND_MATCHERS.find(([, re]) => re.test(name.toLowerCase()))
      return { name, version, kind: hit ? hit[0] : 'other' }
    })
}

// ---------- 调优流程（枚举路径 A / 针对句路径 B） ----------

// 枚举标记边界集（含换行/半角逗号/空白）与 MAJOR 句边界集不同，勿混用：
// 标记按小停顿切，句子只按大停顿切（逗号并入句集，否则 lead 标题会被切成残句）。
const SEP_MARK = '。；：，,\\n！？!?\\s'
const SEP_MAJOR = '。；：！？!?\\n'
const ENUM_MARK = new RegExp('(?<=^|[' + SEP_MARK + '])\\s*(?:其[一二三四五六][，,]?|[一二三四五]是)', 'g')
const MAJOR_SPLIT = new RegExp('(?<=[' + SEP_MAJOR + '])')
const TAIL_MARK = /^(?:随后|最终|至此|复测|经复测)/
// 数字编号列表标记：句首/行首的「1. / 2、」（(?!\d) 排除版本号/日期小数）
const NUM_LIST_MARK = /(?<=^|[\n。；])\s{0,2}(?:[1-9]|10)[.、](?!\d)/g

const sentencesOf = (t: string) => t.split(MAJOR_SPLIT).filter((x) => x.trim())

const TITLE_CAP = 20
const capTitle = (s: string) => (s.length > TITLE_CAP ? s.slice(0, TITLE_CAP) + '…' : s)
const TITLE_SPLIT = /[，。；：\n,;:]/

function splitTitle(seg: string): { title: string; body: string } {
  const first = seg.split(TITLE_SPLIT)[0] ?? ''
  const rest = seg.slice(first.length).replace(/^[，。；：\n,;:]/, '')
  return { title: capTitle(first), body: first.slice(TITLE_CAP) + rest }
}

// 句子边界与 splitTuningSteps 的 MAJOR_SPLIT 同集（。；：！？!?\n），供 chip 溯源
const MAJOR_CHARS = '。；：！？!?\n'

function enclosingSentence(text: string, index: number): string {
  let start = index
  while (start > 0 && !MAJOR_CHARS.includes(text[start - 1])) start--
  let end = index
  while (end < text.length && !MAJOR_CHARS.includes(text[end])) end++
  return text.slice(start, end)
}

function trendChipsSameSentence(body: string): TrendChip[] {
  const out: TrendChip[] = []
  for (const m of body.matchAll(TREND_RE)) {
    const from = m[1] ?? ''
    const to = m[5] ?? ''
    if (YEAR_RE.test(from) && YEAR_RE.test(to)) continue
    out.push({
      label: '',
      from: stripComma(from) + (m[2] ?? ''),
      to: stripComma(to) + (m[6] ?? ''),
      direction: m[3] ? 'up' : 'down',
      context: enclosingSentence(body, m.index ?? 0),
    })
  }
  return out
}

// 跨句同指标配对：前文「X 高达 9秒」+ outcome「X 降至 2.1秒」→ 一枚 chip
function crossSentenceChips(priorText: string, outcomeBody: string): TrendChip[] {
  const chips: TrendChip[] = []
  const seenTok = new Set<string>()
  const U = '(\\d{1,7}(?:\\.\\d{1,3})?)(万|亿)?(元|%|秒|小时|分钟|人|条|家|个|次)?'
  for (const tk of outcomeBody.matchAll(/[A-Za-z][A-Za-z0-9+#-]{0,11}/g)) {
    if (seenTok.has(tk[0].toLowerCase())) continue
    seenTok.add(tk[0].toLowerCase())
    const esc = tk[0].replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    const before = new RegExp(esc + '[^，。；,\\n]{0,8}(高达|仅为|达到)约?' + U).exec(priorText)
    const after = new RegExp(esc + '[^，。；,\\n]{0,8}(降至|降到|提升到|升至)约?' + U).exec(outcomeBody)
    if (before && after) {
      chips.push({
        label: tk[0],
        from: (before[2] ?? '') + (before[3] ?? '') + (before[4] ?? ''),
        to: (after[2] ?? '') + (after[3] ?? '') + (after[4] ?? ''),
        direction: /降|压缩/.test(after[1] ?? '') ? 'down' : 'up',
        context: enclosingSentence(priorText, before.index ?? 0),
      })
    }
    if (chips.length >= 2) break
  }
  return chips
}

function validMarks(text: string): RegExpMatchArray[] {
  return [...text.matchAll(ENUM_MARK)].filter((m) => {
    const after = text[(m.index ?? 0) + m[0].length]
    return after !== undefined && !'，。；：、,\n'.includes(after)
  })
}

export function splitTuningSteps(tuningProcess: string): FlowStep[] {
  const text = (tuningProcess || '').trim()
  if (!text) return []
  const scan = text.slice(0, SCAN_LIMIT)
  const marks = validMarks(scan)
  let head = ''
  const rawActions: Array<string | { title: string; body: string }> = []
  if (marks.length >= 2) {
    head = scan.slice(0, marks[0].index ?? 0)
    for (let i = 0; i < marks.length; i++) {
      const from = (marks[i].index ?? 0) + marks[i][0].length
      const to = i + 1 < marks.length ? (marks[i + 1].index ?? 0) : scan.length
      const seg = scan.slice(from, to).trim()
      if (seg) rawActions.push(seg)
    }
  } else {
    // 路径 B：必须先按 MAJOR 标点切句、再逐句前缀匹配（全文 matchAll 只命中 1 句会恒回退）
    const sents = sentencesOf(scan)
    const hitAt = sents.map((s) => /^针对([^，。]{4,40}?)(?:的)?问题[，,]/.exec(s))
    const idx = hitAt.map((m, i) => (m ? i : -1)).filter((i) => i >= 0)
    if (idx.length >= 2) {
      head = sents.slice(0, idx[0]).join('')
      for (let k = 0; k < idx.length; k++) {
        const from = idx[k]
        const to = k + 1 < idx.length ? idx[k + 1] : sents.length
        const m = hitAt[from]
        const body = sents[from].slice(m?.[0].length ?? 0) + sents.slice(from + 1, to).join('')
        rawActions.push({ title: capTitle(m?.[1] ?? ''), body: body.trim() })
      }
    } else {
      // 路径 C：分号措施列举（如：调优措施包括：步骤A；步骤B；步骤C）
      const listMatch = /(?:调优措施|优化措施|具体措施|解决措施|调优手段|优化策略)(?:包括|如下|主要有|为)?[:：]/.exec(scan)
      if (listMatch) {
        head = scan.slice(0, listMatch.index)
        const afterText = scan.slice(listMatch.index + listMatch[0].length)
        const parts = afterText.split(/[；;]/).map((p) => p.trim()).filter((p) => p.length >= 4)
        if (parts.length >= 2) {
          for (const part of parts) {
            rawActions.push(part)
          }
        }
      }
      if (!rawActions.length) {
        // 路径 D：阿拉伯数字编号列表（LLM 常见「1. 措施；2. 措施」句首/行首形态）
        const numMarks = [...scan.matchAll(NUM_LIST_MARK)].filter((m) => {
          const after = scan[(m.index ?? 0) + m[0].length]
          return after !== undefined && !'，。；：、,\n'.includes(after)
        })
        if (numMarks.length >= 2) {
          head = scan.slice(0, numMarks[0].index ?? 0)
          for (let i = 0; i < numMarks.length; i++) {
            const from = (numMarks[i].index ?? 0) + numMarks[i][0].length
            const to = i + 1 < numMarks.length ? (numMarks[i + 1].index ?? 0) : scan.length
            const seg = scan.slice(from, to).trim()
            if (seg) rawActions.push(seg)
          }
        }
      }
    }
  }
  // 收尾剥离只作用于最后一个 action 的 body（句子级），title 不参与
  let outcomeBody = ''
  const lastIdx = rawActions.length - 1
  if (lastIdx >= 0) {
    const last = rawActions[lastIdx]
    const ls = sentencesOf(typeof last === 'string' ? last : last.body)
    const tailStart = ls.findIndex((s) => TAIL_MARK.test(s))
    if (tailStart > 0) {
      outcomeBody = ls.slice(tailStart).join('')
      rawActions[lastIdx] =
        typeof last === 'string'
          ? ls.slice(0, tailStart).join('')
          : { title: last.title, body: ls.slice(0, tailStart).join('') }
    }
  }
  const nodes: FlowStep[] = []
  const hs = sentencesOf(head.trim())
  if (hs.length) {
    nodes.push({
      kind: 'lead',
      title: capTitle(hs[0].replace(/[。；：！？!?\n]$/, '')),
      body: hs.slice(1).join(''),
    })
  }
  const actions = rawActions
    .map((a) => (typeof a === 'string' ? splitTitle(a) : a))
    .map((a) => ({ title: a.title, body: a.body, kind: 'action' as const }))
    .filter((a) => (a.title + a.body).trim().length >= 2)
  if (actions.length < 2) return []
  nodes.push(...actions.slice(0, 6))
  if (outcomeBody.trim()) {
    let chips = trendChipsSameSentence(outcomeBody)
    if (!chips.length) chips = crossSentenceChips(nodes.map((n) => n.body).join(''), outcomeBody)
    if (!chips.length) chips = trendChipsSameSentence(actions[Math.min(actions.length, 6) - 1].body)
    nodes.push({ kind: 'outcome', title: '', body: outcomeBody.trim(), metrics: chips.slice(0, 3) })
  }
  return nodes
}

// ---------- 问题→解决配对 ----------

const PROBLEM_MARK = new RegExp(
  '(?:(?<=^|[' +
    SEP_MARK +
    '])\\s*(?:问题\\s*([1-9一二三四五六七八九十]|\\d{1,2})\\s*[:：、.，,]?|问题\\s*[:：、])|(?:【|\\(|（|\\[)\\s*问题\\s*([1-9一二三四五六七八九十]|\\d{1,2})?\\s*(?:】|\\)|）|\\]))',
  'g'
)

const Q_MARK = new RegExp(
  '(?:(?<=^|[' +
    SEP_MARK +
    '])\\s*(?:Q\\s*([1-9一二三四五六七八九十]|\\d{1,2})\\s*[:：、.，,]?|Q\\s*[:：、])|(?:【|\\(|（|\\[)\\s*Q\\s*([1-9一二三四五六七八九十]|\\d{1,2})?\\s*(?:】|\\)|）|\\]))',
  'gi'
)

const NUMBERED_MARK = new RegExp(
  '(?:(?<=^[\\s]*|[\\n。；！？!?]\\s*|\\s+)(?:[1-9]|10)[.、](?![0-9])|(?:【|\\(|（|\\[)(?:[1-9]|10)(?:】|\\)|）|\\])|(?<=^[\\s]*|[\\n。；！？!?]\\s*|\\s+)[一二三四五六七八九十]、)',
  'g'
)

const SOLUTION_SEP =
  /(?:(?:【|\(|（|\[)\s*(?:解决对策|解决方案|解决措施|架构方案|优化对策|对策|方案|A|Answer)\s*([1-9一二三四五六七八九十]|\d{1,2})?\s*(?:】|\)|）|\])|(?:(?<=[。；;，,\n\s]|^)\s*(?:解决对策|解决方案|解决措施|架构方案|优化对策|对策|方案|A|Answer)\s*([1-9一二三四五六七八九十]|\d{1,2})?\s*[:：、.是为]))\s*/i

function filterValidMarks(text: string, regex: RegExp): RegExpMatchArray[] {
  return [...text.matchAll(regex)].filter((m) => {
    const after = text[(m.index ?? 0) + m[0].length]
    return after !== undefined && !'，。；：、,\n'.includes(after)
  })
}

function findProblemItemMarks(text: string): RegExpMatchArray[] {
  const pMarks = filterValidMarks(text, PROBLEM_MARK)
  if (pMarks.length >= 2) return pMarks
  const qMarks = filterValidMarks(text, Q_MARK)
  if (qMarks.length >= 2) return qMarks
  const enumMarks = filterValidMarks(text, ENUM_MARK)
  if (enumMarks.length >= 2) return enumMarks
  const numMarks = filterValidMarks(text, NUMBERED_MARK)
  if (numMarks.length >= 2) return numMarks
  return []
}

export function splitProblemPairs(problemsSolutions: string): ProblemPairBlock {
  const text = (problemsSolutions || '').trim()
  if (!text || text.length > SCAN_LIMIT) return { intro: '', pairs: [] }
  const marks = findProblemItemMarks(text)
  if (marks.length < 2) return { intro: '', pairs: [] }
  const intro = text.slice(0, marks[0].index ?? 0).trim()
  const segs: string[] = []
  for (let i = 0; i < marks.length; i++) {
    const from = (marks[i].index ?? 0) + marks[i][0].length
    const to = i + 1 < marks.length ? (marks[i + 1].index ?? 0) : text.length
    const seg = text.slice(from, to).trim()
    if (seg) segs.push(seg) // 空段跳过；非空短段保留走中性单卡（零丢字）
  }
  if (segs.length < 2 || segs.length > 6) return { intro: '', pairs: [] }
  const pairs = segs.map((seg): ProblemPair => {
    // 策略 1：显式对策/方案标记（解决对策 / 解决方案 / 对策1 / A1 等）
    const solMatch = SOLUTION_SEP.exec(seg)
    if (solMatch && solMatch.index !== undefined) {
      let p = seg.slice(0, solMatch.index).trim().replace(/[。；;：:，,]$/, '')
      p = p.replace(
        /^(?:(?:【|\(|（)?\s*(?:问题|Question|Q)\s*([1-9一二三四五六七八九十]|\d{1,2})?\s*(?:】|\)|）)?\s*[:：、.，,]?)\s*/i,
        ''
      )
      const s = seg.slice(solMatch.index + solMatch[0].length).trim()
      if (p.length >= 2 && s.length >= 2) {
        return { problem: p, solution: s }
      }
    }
    // 策略 2：首个句号分隔
    const dot = seg.indexOf('。')
    if (dot > 0) {
      const p = seg.slice(0, dot)
      const s = seg.slice(dot + 1).trim()
      if (p.length >= 6 && s.length >= 6) return { problem: p, solution: s }
    }
    // 策略 3：人称代词转折（我们 / 我）
    const cw = /(，|,|\n)\s*(我们|我)/.exec(seg)
    if (cw && seg.slice(0, cw.index).length >= 6) {
      return { problem: seg.slice(0, cw.index), solution: seg.slice(cw.index + 1).trim() }
    }
    return { problem: seg, solution: null }
  })
  return { intro, pairs }
}

// ---------- 角色头衔 ----------

const ROLE_KEYWORD_RE = /(负责人|架构师|工程师|经理|总监|组长|主管|分析师|专家|顾问|设计师|开发|测试|运维)/

export function extractRoleTitle(myRole: string): string | null {
  const text = (myRole || '').trim()
  if (!text) return null
  const scan = text.slice(0, 120)
  const clauseEnd = scan.search(/[，,。；;！？\n]/)
  const clause = clauseEnd === -1 ? scan : scan.slice(0, clauseEnd)
  const m = /作为|担任/.exec(clause)
  if (!m) return null
  const headline = clause.slice((m.index ?? 0) + m[0].length).trim() // 触发词之后的余文
  if (headline.length < 2 || headline.length > 24) return null
  if (!ROLE_KEYWORD_RE.test(headline)) return null
  if (/(我|我们|本人)/.test(headline)) return null // 切歪信号
  return headline
}
