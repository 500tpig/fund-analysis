import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import postcss from 'postcss'
import {
  parseBeijingTime,
  toTradingMinute,
  computeTradingAxisLayout,
  mapTradingMinuteToX,
  splitTradingSessions,
  getLatestValidPoint,
} from '../src/shared/tradingSession.ts'
import {
  formatCompactCurrency,
  formatCompactMoney,
  signedCompactMoney,
} from '../src/shared/formatters.ts'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const rootDir = path.resolve(__dirname, '..')

console.log('=== Step 1: Verifying Trading Session Logic ===')
assert.deepEqual(parseBeijingTime('13:48:00'), [13, 48, 0])

// 1. A-share 240-minute trading layout with 36px lunch break gap
const layout = computeTradingAxisLayout(720, 62, 18, 36)
assert.equal(layout.breakGap, 36)
assert.equal(layout.morningStartX, 62)
assert.equal(layout.morningEndX, 364)
assert.equal(layout.afternoonStartX, 400)
assert.equal(layout.afternoonEndX, 702)
assert.equal(layout.afternoonStartX - layout.morningEndX, 36, 'Break gap must be exactly 36px')

// Morning & Afternoon mappings
const m0930 = toTradingMinute('09:30')
const m1130 = toTradingMinute('11:30')
const m1300 = toTradingMinute('13:00')
const m1500 = toTradingMinute('15:00')
const m1348 = toTradingMinute('13:48')

assert.equal(mapTradingMinuteToX(m0930, layout), 62)
assert.equal(mapTradingMinuteToX(m1130, layout), 364)
assert.equal(mapTradingMinuteToX(m1300, layout), 400)
assert.equal(mapTradingMinuteToX(m1500, layout), 702)
assert.ok(mapTradingMinuteToX(m1348, layout) > 400 && mapTradingMinuteToX(m1348, layout) < 702)

// Lunch break filtering
const points = [
  { x: '09:30', y: 0.1 },
  { x: '11:30', y: -0.3 },
  { x: '11:45', y: -0.32 }, // break
  { x: '12:30', y: -0.33 }, // break
  { x: '13:00', y: -0.25 },
  { x: '13:48', y: -0.18, nav: 1.2345 },
]
const { morning, afternoon } = splitTradingSessions(points)
assert.equal(morning.length, 2)
assert.equal(afternoon.length, 2)
assert.equal(afternoon[1].x, '13:48')
assert.equal(afternoon[1].y, -0.18)

// Latest valid point
const latest = getLatestValidPoint(points)
assert.equal(latest?.x, '13:48')
assert.equal(latest?.y, -0.18)
assert.equal(latest?.nav, 1.2345)

console.log('✓ Trading session logic verified.')

assert.equal(formatCompactMoney(99_999_999), '99,999,999.00')
assert.equal(formatCompactMoney(123_456_789), '1.23亿')
assert.equal(formatCompactCurrency(123_456_789), '¥1.23亿')
assert.equal(signedCompactMoney(-1_234_567_890), '-12.35亿')

console.log('=== Step 2: Verifying main.css Color Tokens & Classes ===')
const mainCss = fs.readFileSync(path.join(rootDir, 'src/assets/main.css'), 'utf-8')

// 两套主题都要提供完整的配色。实际对比度和背景明暗层次由 check-contrast.mjs 检查。
const requiredTokens = [
  'bg-canvas', 'bg-sidebar', 'bg-surface', 'bg-surface-hover', 'bg-elevated', 'bg-elevated-hover',
  'border-subtle', 'border-strong', 'text-primary', 'text-secondary', 'text-tertiary', 'text-disabled',
  'brand-accent', 'status-warning', 'status-live', 'market-up-strong', 'market-up-muted',
  'market-down-strong', 'market-down-muted', 'chart-line-primary', 'chart-grid', 'chart-zero-line',
  'chart-benchmark',
]
const sheet = postcss.parse(mainCss)
for (const [selector, scheme] of [[':root', 'light'], [':root[data-theme="dark"]', 'dark']]) {
  const rule = sheet.nodes.find(node => node.type === 'rule' && node.selector === selector)
  assert.ok(rule, `Missing theme: ${selector}`)
  const declarations = new Map(rule.nodes.filter(node => node.type === 'decl').map(node => [node.prop, node.value]))
  assert.equal(declarations.get('color-scheme'), scheme)
  for (const token of requiredTokens) {
    assert.ok(declarations.get(`--${token}`), `Missing ${scheme} theme token: --${token}`)
  }
}

assert.ok(mainCss.includes('.currency-symbol'), 'Missing .currency-symbol class')
assert.ok(mainCss.includes('.value-rise-muted'), 'Missing .value-rise-muted class')
assert.ok(mainCss.includes('.value-fall-muted'), 'Missing .value-fall-muted class')
assert.ok(mainCss.includes('--focus-ring: 2px solid var(--brand-accent);'), 'Missing 2px focus ring token')
assert.ok(mainCss.includes('outline: var(--focus-ring);'), 'Global focus-visible must use the focus ring token')
assert.ok(mainCss.includes('background: var(--bg-sidebar);'), 'Missing rail background var(--bg-sidebar)')

console.log('✓ main.css tokens and classes verified.')

console.log('=== Step 3: Verifying theme/index.ts Token Single Source ===')
const themeTs = fs.readFileSync(path.join(rootDir, 'src/theme/index.ts'), 'utf-8')
assert.ok(themeTs.includes('var(--chart-line-primary)'), 'theme/index.ts must reference CSS variables')
assert.ok(themeTs.includes('var(--market-up-strong)'), 'theme/index.ts must reference CSS variables')
assert.ok(themeTs.includes('var(--market-down-strong)'), 'theme/index.ts must reference CSS variables')
console.log('✓ theme/index.ts verified.')

console.log('=== Step 4: Verifying Views and Components ===')
const fundsView = fs.readFileSync(path.join(rootDir, 'src/views/FundsView.vue'), 'utf-8')
const fundDetailDrawer = fs.readFileSync(path.join(rootDir, 'src/components/FundDetailDrawer.vue'), 'utf-8')
const fundDetailPanel = fs.readFileSync(path.join(rootDir, 'src/components/FundDetailPanel.vue'), 'utf-8')
const holdingsView = fs.readFileSync(path.join(rootDir, 'src/views/HoldingsView.vue'), 'utf-8')
const chartVue = fs.readFileSync(path.join(rootDir, 'src/components/FundCurveChart.vue'), 'utf-8')
const heroMetricsVue = fs.readFileSync(path.join(rootDir, 'src/components/HeroMetrics.vue'), 'utf-8')
const dataStatusVue = fs.readFileSync(path.join(rootDir, 'src/shared/dataStatus.ts'), 'utf-8')

// FundsView
const summary = fs.readFileSync(path.join(rootDir, 'src/components/ValuationSummary.vue'), 'utf-8')
assert.match(fundsView, /<ValuationSummary\s+:view="valuationSummaryView"/)
assert.match(summary, /class="currency-symbol">¥<\/span>\s*{{ formatCompactMoney\(view\.totalAmount\) }}/)
assert.match(summary, /class="valuation-summary__main-value[^"]*"[\s\S]*?signedCompactMoney\(view\.amount\)/)
assert.match(fundsView, /<MarketValue\s+:value="row\.holding_profit"[^>]*tone-level="muted"/)
assert.ok(fundDetailPanel.includes('分时估值'), 'FundDetailPanel must show intraday curve source caption')
assert.ok(fundDetailPanel.includes('持有收益'), 'FundDetailPanel must show 持有收益 metric')
assert.ok(fundDetailPanel.includes('今日预估'), 'FundDetailPanel must show 今日预估 metric')
assert.ok(fundDetailPanel.includes("activeCurveTab = ref<'performance' | 'intraday'>('intraday')"), 'FundDetailPanel default tab must be intraday')
assert.ok(fundsView.includes('hasActiveFilterOrSort'), 'FundsView must support hasActiveFilterOrSort')
assert.ok(fundsView.includes('resetFiltersAndSort'), 'FundsView must support resetFiltersAndSort')
assert.ok(fundDetailDrawer.includes('<FundDetailPanel'), 'Drawer must reuse FundDetailPanel')
assert.match(fundsView, /<FundDetailDrawer[^>]*:rows="displayRows"/, 'Reader must use the filtered and sorted holdings')
assert.ok(fundDetailDrawer.includes('<template #sidebar>'), 'Reader must provide the holdings sidebar')
assert.ok(!fundsView.includes('<FundDetailPanel'), 'The valuation table must not embed a second detail panel')
assert.ok(fundDetailPanel.includes(':session-type="intradaySessionType(fund, intradayCurve.points)"'), 'Detail must select the session from fund and quote points')
assert.ok(fundDetailPanel.includes('sourceDisplayName(intradayCurve.source, true)'), 'FundDetailPanel must label the intraday curve source')

// HoldingsView
assert.ok(holdingsView.includes("prefix: '¥'"), 'HoldingsView must use prefix: ¥ for total amount')
assert.ok(holdingsView.includes("deltaToneLevel: 'muted'"), 'HoldingsView must use deltaToneLevel: muted')
assert.ok(holdingsView.includes("tone-level=\"muted\""), 'HoldingsView holding profit must use tone-level=muted')
assert.ok(holdingsView.includes('hasActiveFilterOrSort'), 'HoldingsView must support hasActiveFilterOrSort')

// FundCurveChart
assert.ok(chartVue.includes('computeTradingAxisLayout'), 'Chart must use computeTradingAxisLayout')
assert.ok(chartVue.includes('curve-chart__break-zone'), 'Chart must render lunch break zone')
assert.ok(chartVue.includes('curve-chart__break-border'), 'Chart must render lunch break borders')
assert.ok(chartVue.includes('morningPolyline'), 'Chart must split morning and afternoon polylines')
assert.ok(chartVue.includes('seriesDisplayLabel'), 'Chart must use seriesDisplayLabel for dynamic legend')
assert.ok(chartVue.includes('item.nav'), 'Chart tooltip must support nav')
assert.ok(chartVue.includes("sessionType: 'raw'"), 'Chart must default unknown sessions to the raw axis')

// HeroMetrics
assert.ok(heroMetricsVue.includes('metric-strip__item--featured'), 'HeroMetrics must mark its featured item')
assert.ok(mainCss.includes('grid-column: 1 / -1;'), 'Featured mobile metric must span the full row')

// dataStatus.ts
assert.ok(dataStatusVue.includes('最新官方净值日'), 'dataStatus.ts must use 最新官方净值日')
assert.ok(dataStatusVue.includes('各基金实际净值日以表格行内数据为准'), 'dataStatus.ts must have tooltip hint')

console.log('✓ All Views, Components, and Formatters verified.')
console.log('=== ALL VERIFICATIONS PASSED ===')
