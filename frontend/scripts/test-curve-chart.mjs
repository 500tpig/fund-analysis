import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { setImmediate } from 'node:timers/promises'
import { createContext, runInContext } from 'node:vm'
import { computed, nextTick, reactive, ref, watch } from 'vue'
import ts from 'typescript'

import * as tradingSession from '../src/shared/tradingSession.ts'
import { formatMonthDay, signedMoney } from '../src/shared/formatters.ts'

// 执行组件真实的 setup 与事件处理，不另写一份手势逻辑。
const source = readFileSync(new URL('../src/components/FundCurveChart.vue', import.meta.url), 'utf8')
function compileSetup(component) {
  const setup = component.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1]
  const ast = ts.createSourceFile('chart.ts', setup, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
  return ts.transpile(ast.statements.filter((node) => !ts.isImportDeclaration(node))
    .map((node) => node.getFullText(ast)).join(''), {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ESNext,
  })
}
const script = compileSetup(source)

function mount(points, options = {}) {
  const props = reactive({ series: [{ name: '基金', color: 'gold', points }], xMode: 'time', ...options })
  let mounted
  let resized
  const emitted = []
  const context = createContext({
    ...tradingSession, computed, reactive, ref, watch, formatMonthDay, signedMoney,
    chartColors: {}, exports: {},
    defineProps: () => props,
    withDefaults: (value, defaults) => {
      for (const [key, fallback] of Object.entries(defaults)) {
        if (value[key] === undefined) value[key] = typeof fallback === 'function' ? fallback() : fallback
      }
      return value
    },
    defineEmits: () => (event) => emitted.push(event),
    onMounted: (callback) => { mounted = callback },
    onBeforeUnmount: () => {},
    getComputedStyle: (el) => ({ getPropertyValue: () => el.clientHeight === 240 ? '48' : '68' }),
    ResizeObserver: class {
      constructor(callback) { resized = callback }
      observe() {}
      disconnect() {}
    },
  })
  runInContext(script, context)
  const state = runInContext(`({ chart, containerRef, height, plot, uniqueXList, activeHover,
    activeXKey, legendItems, formatTooltipTime, formatValue, formatAxisValue, handlePointerDown, handlePointerMove,
    handlePointerUp, handlePointerCancel, handlePointerLeave, handleKeydown })`, context)
  const element = {
    clientWidth: 358, clientHeight: 240,
    getBoundingClientRect() { return { left: 0, top: 0, width: this.clientWidth } },
    setPointerCapture: () => {},
  }
  state.containerRef.value = element
  mounted()
  return {
    ...state, props, element, emitted, resize: () => resized(),
    event(xKey, extra = {}) {
      return {
        pointerType: 'touch', pointerId: 1, isPrimary: true, button: 0,
        clientX: state.chart.value.scaleX(xKey), clientY: 100, ...extra,
      }
    },
  }
}

const points = [
  { x: '09:30', y: -0.2, nav: 1.2345 },
  { x: '09:31', y: 0 },
  { x: '09:32', y: 0.3 },
  { x: '09:40', y: 0.5 },
]
const chart = mount(points)
assert.equal(chart.height.value, 240)
assert.equal(chart.plot.left, 48)
chart.element.clientHeight = 290
chart.resize()
assert.equal(chart.height.value, 290)
assert.equal(chart.plot.left, 68)

// 空数据移除绘图区后重新出现，必须重新绑定尺寸观察。
chart.containerRef.value = null
await nextTick()
chart.element.clientHeight = 240
chart.containerRef.value = chart.element
await nextTick()
assert.equal(chart.height.value, 240)
assert.equal(chart.plot.left, 48)

// 轻触即读，横向跟手，松手及触摸离开后保留；鼠标离开恢复最新值。
chart.handlePointerDown(chart.event('09:30'))
assert.deepEqual(chart.emitted, ['inspect'])
assert.equal(chart.activeHover.value.xKey, '09:30')
assert.equal(chart.activeHover.value.items[0].nav, 1.2345)
chart.handlePointerMove(chart.event('09:32'))
chart.handlePointerUp(chart.event('09:32'))
chart.handlePointerLeave(chart.event('09:32'))
chart.handlePointerLeave(chart.event('09:32', { pointerType: 'mouse' }))
assert.equal(chart.activeHover.value.xKey, '09:32')
chart.handlePointerMove(chart.event('09:40'))
assert.equal(chart.activeHover.value.xKey, '09:32', '松手后的触摸移动不得改读数')

// 纵向滚动的 pointercancel 撤销本次按下；第二指不接管选点。
chart.handlePointerDown(chart.event('09:30'))
chart.handlePointerMove(chart.event('09:31', { pointerId: 2, isPrimary: false }))
assert.equal(chart.activeHover.value.xKey, '09:30')
chart.handlePointerCancel(chart.event('09:30'))
assert.equal(chart.activeHover.value.xKey, '09:32')
chart.handlePointerMove(chart.event('09:31', { pointerType: 'mouse' }))
assert.equal(chart.activeHover.value.xKey, '09:31')
chart.handlePointerLeave(chart.event('09:31', { pointerType: 'mouse' }))
assert.equal(chart.activeHover.value, null)
assert.equal(chart.legendItems.value[0].point.value, 0.5)

// 轴区、单点、分时缺口与午休不产生读数，也不回填其他序列的前值。
chart.handlePointerDown(chart.event('09:30', { clientX: 10 }))
assert.equal(chart.activeHover.value, null)
chart.handlePointerDown(chart.event('09:36'))
assert.equal(chart.activeHover.value, null)
assert.equal(chart.legendItems.value[0].point, undefined)
chart.handlePointerUp(chart.event('09:36'))
const single = mount(points.slice(0, 1))
single.handlePointerDown(single.event('09:30'))
assert.equal(single.activeHover.value, null)
const comparison = mount(points, { series: [
  { name: '基金', points },
  { name: '基准', points: [points[0], points[3]] },
] })
comparison.handlePointerDown(comparison.event('09:32'))
assert.equal(comparison.activeHover.value.items.length, 1)
assert.equal(comparison.legendItems.value[1].point, undefined)
const cnA = mount([
  { x: '09:30', y: 0 }, { x: '11:30', y: 1 },
  { x: '13:00', y: 2 }, { x: '15:00', y: 3 },
], { sessionType: 'cn-a' })
cnA.handlePointerDown(cnA.event('12:00', { clientX: cnA.chart.value.layout.breakCenterX }))
assert.equal(cnA.activeHover.value, null)

// 黄金联接开盘初期（带 timeRanges）：补齐完整全天轴，未来空白区与午休区不得产生虚假读数。
const goldMorning = mount([
  { x: '2026-12-15 09:30:00', y: -0.78, nav: 1.7042 },
  { x: '2026-12-15 09:36:00', y: -0.81, nav: 1.7036 },
  { x: '2026-12-15 09:39:00', y: -0.89, nav: 1.7024 },
  { x: '2026-12-15 10:09:00', y: 0.0, nav: 1.7176 },
], {
  sessionType: 'raw',
  timeRanges: [['09:30', '11:30'], ['13:00', '15:00']],
})
assert.equal(goldMorning.chart.value.isSession, true)
assert.ok(goldMorning.chart.value.scaleX('2026-12-15 10:09:00') < goldMorning.chart.value.layout.morningEndX)
goldMorning.handlePointerMove(goldMorning.event('2026-12-15 09:36:00', {
  pointerType: 'mouse',
  clientX: goldMorning.chart.value.scaleX('2026-12-15 14:00:00'),
}))
assert.equal(goldMorning.activeHover.value, null, '未来未开盘区间不得产生虚假读数')

// 美股跨午夜连续区间：不画虚假休市带，未来区不产生读数。
const usNight = mount([
  { x: '2026-09-25 21:30:00', y: -0.25 },
  { x: '2026-09-25 23:30:00', y: 0.12 },
  { x: '2026-09-26 00:30:00', y: 0.35 },
], {
  sessionType: 'raw',
  timeRanges: [['21:30', '00:30'], ['00:30', '04:00']],
})
assert.equal(usNight.chart.value.isSession, true)
assert.equal(usNight.chart.value.layout.breaks.length, 0)
usNight.handlePointerMove(usNight.event('2026-09-25 21:30:00', {
  pointerType: 'mouse',
  clientX: usNight.chart.value.scaleX('2026-09-26 03:30:00'),
}))
assert.equal(usNight.activeHover.value, null, '跨午夜未来区不得产生虚假读数')

// 027138 周日回放周五数据，交易轴取决于持仓市场及实际点位，不取请求日。
const cnFund = { valuation_market: 'CN', market_calendar: 'CN_STOCK', fund_type: 'domestic_index' }
const replay = ['09:30', '11:28', '13:02', '15:00'].map(time => ({ date: '2026-12-11', time }))
const sessionType = tradingSession.intradaySessionType(cnFund, replay)
assert.equal(sessionType, 'cn-a')
const replayChart = mount(replay.map(({ date, time }, i) => ({ x: `${date} ${time}:00`, y: i })), { sessionType })
const [line] = replayChart.chart.value.lines
assert.equal(line.polyline, '')
assert.equal(line.morningPolyline.split(' ').length, 2)
assert.equal(line.afternoonPolyline.split(' ').length, 2)
for (const fund of [
  {}, { ...cnFund, fund_type: 'domestic_commodity' }, { ...cnFund, fund_type: 'domestic_bond' },
  { ...cnFund, valuation_market: 'HK', market_calendar: 'HK_STOCK' },
  { ...cnFund, valuation_market: 'US', market_calendar: 'US_STOCK', fund_type: 'qdii_equity' },
]) assert.equal(tradingSession.intradaySessionType(fund, replay), 'raw')
assert.equal(tradingSession.intradaySessionType(cnFund, [...replay, { date: '2026-12-11', time: '12:05' }]), 'raw')
assert.equal(tradingSession.intradaySessionType(cnFund, [...replay, { date: '2026-12-12', time: '09:30' }]), 'raw')

// 跨日原始时间轴与金额格式保持，键盘可逐点读取；数据移除后不保留旧点。
const overnight = mount([
  { x: '2026-10-28 23:59:00', y: -1 },
  { x: '2026-10-29 00:00:00', y: 2 },
])
overnight.handlePointerDown(overnight.event('2026-10-29 00:00:00'))
assert.equal(overnight.formatTooltipTime(overnight.activeHover.value.xKey), '10-29 00:00')
const money = mount([
  { x: '2026-10-28', y: -12.34 }, { x: '2026-10-29', y: 20 },
], { xMode: 'date', valueKind: 'money' })
assert.equal(money.formatAxisValue(128.2), '+128.2')
assert.equal(money.formatAxisValue(1234.56), '+1.23K')
assert.equal(money.formatAxisValue(-12345678), '-12.3M')
assert.equal(money.formatValue(1234.56), '+1,234.56')
money.element.clientHeight = 290
money.resize()
assert.equal(money.formatAxisValue(1234.56), '+1,234.56')
money.handleKeydown({ key: 'Home', preventDefault() {} })
assert.equal(money.formatValue(money.activeHover.value.items[0].value), '-12.34')
money.handleKeydown({ key: 'ArrowRight', preventDefault() {} })
assert.equal(money.activeHover.value.xKey, '2026-10-29')
money.props.series = []
assert.equal(money.activeHover.value, null)

// 详情只让当前可读曲线占用手机吸顶区；单点、空数据与桌面保留原位图例。
const panel = readFileSync(new URL('../src/components/FundDetailPanel.vue', import.meta.url), 'utf8')
const targetSetup = panel.slice(panel.indexOf('const mainReadoutTarget'), panel.indexOf('const officialProfitDaysDesc'))
const readoutContext = createContext({
  computed,
  compact: ref(true), activeReadout: ref('main'), activeCurveTab: ref('intraday'),
  readoutHost: ref({ name: 'readout-host' }),
  intradaySeries: ref([{ points }]), performanceSeries: ref([]),
  officialProfitSeries: ref([{ points: points.slice(0, 1) }]),
})
runInContext(ts.transpile(targetSetup), readoutContext)
const targets = runInContext('({ mainReadoutTarget, officialReadoutTarget })', readoutContext)
assert.equal(targets.mainReadoutTarget.value, readoutContext.readoutHost.value)
assert.equal(targets.officialReadoutTarget.value, null)
readoutContext.activeReadout.value = 'official'
assert.equal(targets.mainReadoutTarget.value, null)
assert.equal(targets.officialReadoutTarget.value, null)
readoutContext.officialProfitSeries.value[0].points = points
assert.equal(targets.officialReadoutTarget.value, readoutContext.readoutHost.value)
readoutContext.activeReadout.value = 'main'
readoutContext.activeCurveTab.value = 'performance'
assert.equal(targets.mainReadoutTarget.value, null)
readoutContext.performanceSeries.value = [{ points }]
assert.equal(targets.mainReadoutTarget.value, readoutContext.readoutHost.value)
readoutContext.compact.value = false
assert.equal(targets.mainReadoutTarget.value, null)
assert.equal(targets.officialReadoutTarget.value, null)

// 请求未完成时仍显示最后成功的曲线及其选项。缓存切回后，迟到结果不能占用当前图例。
const requests = []
const fund = { code: '000001', is_fund_asset: true, is_unheld_lookup: true, benchmark_code: '000300' }
const detailContext = createContext({
  computed, ref, watch, nextTick, onMounted() {}, defineProps: () => ({ fund }), defineEmits: () => {},
  window: { matchMedia: () => ({ matches: false }) },
  PERFORMANCE_BENCHMARKS: [{ code: '000300' }, { code: 'HSI' }],
  fetchFundPerformance: (code, range, benchmark) => new Promise((resolve, reject) => {
    requests.push({ range, benchmark, reject, finish: (available = true) => resolve({
      code, range, points: [], benchmark: available && benchmark ? { code: benchmark, points: [] } : null,
    }) })
  }),
})
runInContext(compileSetup(panel), detailContext)
const detail = runInContext(`({ performance, performanceRange, selectedBenchmark, performanceLoading,
  selectBenchmark, selectPerformanceRange, onDossierLoaded })`, detailContext)
requests[0].finish()
await setImmediate()
detail.selectBenchmark('HSI')
assert.equal(detail.selectedBenchmark.value, '000300')
requests[1].reject(new Error('timeout'))
await setImmediate()
assert.equal(detail.selectedBenchmark.value, detail.performance.value.benchmark.code)
detail.selectPerformanceRange('1y')
assert.equal(detail.performanceRange.value, '3m')
requests[2].reject(new Error('timeout'))
await setImmediate()
assert.equal(detail.performanceRange.value, detail.performance.value.range)
detail.selectPerformanceRange('1y')
detail.selectPerformanceRange('3m')
assert.equal(detail.performanceLoading.value, false)
requests[3].finish()
await setImmediate()
assert.equal(detail.performance.value.range, '3m')
detail.selectBenchmark('HSI')
requests[4].finish(false)
await setImmediate()
assert.equal(detail.performance.value.benchmark, null)
detail.selectBenchmark('HSI')
requests[5].finish()
await setImmediate()
assert.equal(detail.performance.value.benchmark.code, 'HSI')
detail.selectBenchmark('')
requests[6].finish()
await setImmediate()
detail.onDossierLoaded({ code: fund.code, market_linkage: { default_perf_benchmark: '000300' } })
assert.equal(detail.selectedBenchmark.value, '')

console.log('Curve chart: sizing, input, gaps, readout, benchmark and range switching passed')
