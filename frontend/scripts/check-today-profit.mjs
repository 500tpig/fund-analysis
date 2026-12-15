import assert from 'node:assert/strict'
import { Buffer } from 'node:buffer'
import { readFileSync } from 'node:fs'
import ts from 'typescript'

// Exercise the same presentation functions imported by the list and drawer.
const source = readFileSync(new URL('../src/shared/todayProfit.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } })
const {
  buildValuationSummaryView,
  rowEstimateView,
  rowSessionProfitView,
  rowTodayDisplay,
  rowValuationView,
  todayHeroCopy,
} = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const summary = (changes = {}) => ({ monitoring: {
  profit: 0, return_date: '2026-09-09', count: 1, total: 2,
  official_count: 0, estimate_count: 1, ...changes,
} })
assert.equal(todayHeroCopy(summary()).amount, 0)
assert.equal(todayHeroCopy(summary()).label, '今日盘中预估')
assert.match(todayHeroCopy(summary()).hint, /部分预估.*1\/2/)
assert.equal(todayHeroCopy(summary({ official_count: 1 })).label, '今日更新合计')
assert.equal(todayHeroCopy(summary({ profit: null, count: 0 })).amount, null)
assert.equal(todayHeroCopy(undefined).amount, null)

// display_session 模式测试
const dsToday = {
  display_session: {
    date: '2026-09-24', is_today: true, mode: 'today', profit: -123.45, rate_pct: -0.5,
    count: 17, total: 19, official_count: 15, estimate_count: 2, amount: 100000, updated_at: null,
  },
}
assert.equal(todayHeroCopy(dsToday).label, '今日变动 · 已更新 17/19')
assert.equal(todayHeroCopy(dsToday).amount, -123.45)
assert.equal(todayHeroCopy(dsToday).ratePct, -0.5)

const dsTodayFull = {
  display_session: {
    date: '2026-09-24', is_today: true, mode: 'today', profit: 100, rate_pct: 1.0,
    count: 19, total: 19, official_count: 19, estimate_count: 0, amount: 100000, updated_at: null,
  },
}
assert.equal(todayHeroCopy(dsTodayFull).label, '今日变动')

const dsOfficialPartial = {
  display_session: {
    date: '2026-09-24', is_today: false, mode: 'latest_official', profit: -2042.3, rate_pct: -1.26,
    count: 17, total: 19, official_count: 17, estimate_count: 0, amount: 158000, updated_at: null,
  },
}
assert.equal(todayHeroCopy(dsOfficialPartial).label, '09-24 当日收益 · 已更新 17/19')
assert.equal(todayHeroCopy(dsOfficialPartial).amount, -2042.3)

const dsOfficialFull = {
  display_session: {
    date: '2026-09-24', is_today: false, mode: 'latest_official', profit: 500, rate_pct: 0.8,
    count: 19, total: 19, official_count: 19, estimate_count: 0, amount: 158000, updated_at: null,
  },
}
assert.equal(todayHeroCopy(dsOfficialFull).label, '09-24 当日收益')

const base = { today_profit: { amount: null }, daily_profit: 999, estimate_scenario: { amount: 500 } }
assert.equal(rowTodayDisplay(base).amount, null)
assert.equal(rowTodayDisplay({ ...base, overseas_recent: {} }).label, '海外日期待确认')
assert.equal(rowTodayDisplay({ ...base, monitoring_profit: { amount: 0, kind: 'estimate' } }).amount, 0)
assert.equal(rowTodayDisplay({ ...base, monitoring_profit: { amount: 100, kind: 'official_measurement' } }).label, '官方测算')

// 行内标记测试
const rowQDII = {
  ...base,
  session_profit: { amount: -50, return_pct: -1.2, return_date: '2026-09-23', kind: 'official_measurement', in_session: false },
  estimated_status: 'none',
}
const viewQdiiOfficial = rowSessionProfitView(rowQDII, dsOfficialPartial.display_session)
assert.deepEqual(viewQdiiOfficial.badges, ['官方', '09-23'])
assert.equal(viewQdiiOfficial.amount, -50)

const viewQdiiToday = rowSessionProfitView(rowQDII, dsToday.display_session)
assert.deepEqual(viewQdiiToday.badges, ['官方', '09-23'])
assert.deepEqual(rowSessionProfitView({ ...rowQDII, updated_nav_date_today: '2026-09-23' }, dsToday.display_session).badges,
  ['已更新', '09-23'])
assert.deepEqual(rowSessionProfitView({ ...base, updated_nav_date_today: '2026-09-23' }, dsToday.display_session).badges,
  ['净值已更新'])

// 预估标签独立于汇总区是否同时有官方净值。
const rowEstimate = {
  ...base,
  session_profit: { amount: 30, return_pct: 0.6, return_date: '2026-09-24', kind: 'estimate', in_session: true },
  estimated_status: 'available',
}
const viewEstimateToday = rowSessionProfitView(rowEstimate, dsToday.display_session)
assert.deepEqual(viewEstimateToday.badges, ['预估'])
assert.deepEqual(rowSessionProfitView({ ...rowEstimate, nav_update_status: 'pending' }, {
  ...dsToday.display_session, official_count: 0,
}).badges, ['预估', '待更新'])

// 延迟行在 today 模式下显示「延迟」
const rowStale = {
  ...base,
  session_profit: { amount: 10, return_pct: 0.2, return_date: '2026-09-24', kind: 'estimate', in_session: true },
  estimated_status: 'stale',
}
const viewStaleToday = rowSessionProfitView(rowStale, dsToday.display_session)
assert.deepEqual(viewStaleToday.badges, ['预估', '延迟'])

// 但在 latest_official 模式下不显示「延迟」
const viewStaleOfficial = rowSessionProfitView(rowStale, dsOfficialPartial.display_session)
assert.deepEqual(viewStaleOfficial.badges, ['预估'])

// 现金行不显示
const rowCash = { is_cash_asset: true }
assert.equal(rowSessionProfitView(rowCash, dsToday.display_session).isCash, true)
assert.deepEqual(rowSessionProfitView(rowCash, dsToday.display_session).badges, [])

// 海外行展示最近来源估值（可能非今日），不借用当日字段；境内行只用当日估值。
const overseasRow = {
  ...base,
  estimated_nav: null, estimated_return_pct: null, estimated_return_state: 'muted',
  estimated_at: '2026-09-26 04:00:00', estimated_source: 'sina_fund_estimate',
  overseas_recent: {
    return_pct: -0.8758, estimated_nav: 4.1736, estimated_at: '2026-09-26 04:00:00',
    source: 'sina_fund_estimate', previous_nav: 4.2105, previous_nav_date: '2026-09-23',
    basis_status: 'consistent', is_current: false,
  },
}
const overseasView = rowEstimateView(overseasRow)
assert.equal(overseasView.overseas, true)
assert.equal(overseasView.pct, -0.8758)
assert.equal(overseasView.state, 'fall')
assert.equal(overseasView.basisDate, '2026-09-23')
assert.equal(overseasView.conflict, false)
assert.equal(rowEstimateView({ ...overseasRow, overseas_recent: { ...overseasRow.overseas_recent, basis_status: 'conflict' } }).conflict, true)
const domesticView = rowEstimateView({ ...overseasRow, overseas_recent: null, estimated_return_pct: 0.5, estimated_return_state: 'rise' })
assert.equal(domesticView.overseas, false)
assert.equal(domesticView.pct, 0.5)
assert.equal(domesticView.basisDate, null)

// 新版估值页汇总与行视图三场景走查
// 场景 1：盘中只有预估（0 新净值），预估占主位，不再显示大号暂无
const intradaySummary = buildValuationSummaryView({
  fund_holding_count: 19,
  total_amount: 112730.87,
  total_holding_profit: -13898.34,
  return_date: '2026-12-02',
  today: {
    change: { profit: 21.81, rate_pct: 0.05, items: [{ code: 'E', status: 'estimate', amount: 21.81 }] },
    return_date: '2026-12-02',
    display_session: { date: '2026-12-02', is_today: true, mode: 'today', profit: 21.81, rate_pct: 0.05, count: 8, total: 19, official_count: 0, estimate_count: 8, amount: 43000, updated_at: null },
    monitoring: { estimate: { profit: 21.81, rate_pct: 0.05, count: 8, amount: 43000 } },
    nav_updates: { profit: null, count: 0, received_count: 0, pending_count: 0, expected_count: 14, awaiting_count: 14, by_nav_date: [] },
  },
}, [{ code: 'E', monitoring_profit: { kind: 'estimate', amount: 21.81, return_pct: 0.5 } }], { marketSessionStatus: 'trading' })
assert.equal(intradaySummary.mode, 'today')
assert.equal(intradaySummary.title, '今日变动')
assert.equal(intradaySummary.badge, '盘中估算')
assert.equal(intradaySummary.amount, 21.81)
assert.equal(intradaySummary.contributions[0].amount, 21.81)
assert.equal(intradaySummary.contributions[0].isEstimated, true)
assert.equal(intradaySummary.valueToneLevel, 'muted')
assert.match(intradaySummary.hint, /覆盖 8\/19 只.*预估 8/)
assert.equal(intradaySummary.secondary?.kind, 'disclosure_progress')
assert.equal(intradaySummary.secondary?.progressText, '0/14 只')

// 场景 2a：晚间部分已核对 + 待核对 + 未披露预估
const eveningSummary = buildValuationSummaryView({
  fund_holding_count: 19,
  total_amount: 112917.27,
  total_holding_profit: -13711.94,
  return_date: '2026-12-02',
  today: {
    change: { profit: 152.2, rate_pct: 0.15, items: Array.from({ length: 6 }, () => ({ status: 'verified', amount: 0 })) },
    return_date: '2026-12-02',
    display_session: { date: '2026-12-02', is_today: true, mode: 'today', profit: 152.2, rate_pct: 0.15, count: 11, total: 19, official_count: 8, estimate_count: 3, amount: 90000, updated_at: null },
    monitoring: { estimate: { profit: -34.2, rate_pct: -0.18, count: 3, amount: 19000 } },
    nav_updates: {
      profit: 186.4, count: 6, received_count: 8, pending_count: 2, expected_count: 14, awaiting_count: 6,
      by_nav_date: [{ nav_date: '2026-12-02', received_count: 8, verified_count: 6, pending_count: 2, profit: 186.4 }],
    },
  },
}, [
  ...Array.from({ length: 6 }, (_, i) => ({
    code: String(i), today_nav_update: { verified_profit: i ? 0 : 186.4 },
    monitoring_profit: { kind: 'official_measurement', amount: i ? 0 : 186.4 },
  })),
  ...[1, -1].map(amount => ({ monitoring_profit: { kind: 'official_measurement', amount } })),
  ...[-34.2, 0, 0].map(amount => ({ monitoring_profit: { kind: 'estimate', amount } })),
], { marketSessionStatus: 'closed' })
assert.equal(eveningSummary.mode, 'today')
assert.equal(eveningSummary.title, '今日变动')
assert.equal(eveningSummary.amount, 152.2)
assert.equal(eveningSummary.valueToneLevel, 'muted')
assert.match(eveningSummary.hint, /已核对 6.*测算 2.*预估 3/)
assert.match(eveningSummary.infoDetails[0], /186.40/)
assert.equal(eveningSummary.secondary?.progressText, '8/14 只')

// 场景 2b：三态区分 —— 全待核对(暂无金额 null) vs 收益确实为 0 (0.0)
const allPendingSummary = buildValuationSummaryView({
  fund_holding_count: 19,
  return_date: '2026-12-02',
  today: {
    change: { profit: null, items: [] },
    return_date: '2026-12-02',
    display_session: { mode: "today", profit: null, count: 0, official_count: 0, estimate_count: 0 },
    nav_updates: { profit: null, count: 0, received_count: 2, pending_count: 2, expected_count: 14, awaiting_count: 12, by_nav_date: [] },
  },
}, [])
assert.equal(allPendingSummary.amount, null)
assert.equal(allPendingSummary.isZero, false)
assert.match(allPendingSummary.infoDetails[0], /已核对收益 —/)

const zeroProfitSummary = buildValuationSummaryView({
  fund_holding_count: 19,
  return_date: '2026-12-02',
  today: {
    change: { profit: 0, items: [{ status: 'verified', amount: 0 }] },
    return_date: '2026-12-02',
    display_session: { mode: 'today', profit: 0, count: 1, official_count: 1, estimate_count: 0 },
    nav_updates: {
      profit: 0, count: 1, received_count: 1, pending_count: 0, expected_count: 1, awaiting_count: 0,
      by_nav_date: [{ nav_date: '2026-12-02', received_count: 1, verified_count: 1, pending_count: 0, profit: 0 }],
    },
  },
}, [{ today_nav_update: { verified_profit: 0 }, monitoring_profit: { kind: 'official_measurement', amount: 0 } }])
assert.equal(zeroProfitSummary.amount, 0)
assert.equal(zeroProfitSummary.isZero, true)
assert.equal(zeroProfitSummary.badge, undefined)
assert.match(zeroProfitSummary.hint, /持平/)

// 场景 3：QDII 跨日披露 + 跨日补核对提示
const crossDaySummary = buildValuationSummaryView({
  fund_holding_count: 19,
  return_date: '2026-12-02',
  today: {
    change: { profit: 352.34, items: [] },
    return_date: '2026-12-02',
    display_session: { mode: 'today', profit: 352.34, count: 11, official_count: 11, estimate_count: 0 },
    nav_updates: {
      profit: 352.34, count: 11, received_count: 12, pending_count: 1, expected_count: 14, awaiting_count: 2,
      by_nav_date: [
        { nav_date: '2026-12-02', received_count: 10, verified_count: 10, pending_count: 0, profit: 150 },
        { nav_date: '2026-12-01', received_count: 2, verified_count: 1, pending_count: 1, profit: 202.34 },
      ],
    },
    retroactive_verifications: [{ code: '016702', nav_date: '2026-11-30', first_seen_date: '2026-12-01', verified_at: '2026-12-02T14:00:00+08:00', profit: 84.75 }],
  },
}, [])
assert.match(crossDaySummary.infoDetails.join(" "), /12-01 净值.*已核对 1 只/)
assert.ok(crossDaySummary.infoDetails.some((line) => line.includes('另补核对 1 笔历史净值（11-30）')))

// 贡献按主位口径选取，跨日新披露、官方测算与收盘估算逐只计入。
const session = { mode: 'latest_official', date: '2026-12-11', total: 3, count: 2, profit: 7, rate_pct: 2 }
const official = (code, amount, ready) => ({
  code, name: code, amount: 110,
  session_profit: { kind: 'official_measurement', in_session: true, return_date: session.date, amount, return_pct: 10 },
  nav_tracking: ready ? { status: 'ready', latest: { nav_date: session.date, amount: '110.00' } } : { status: 'blocked' },
})
const confirmed = official('A', 10, true)
const pending = official('B', -3, false)
const overseas = {
  code: 'Q', name: '海外',
  session_profit: { in_session: false, return_date: '2026-12-10', amount: -20 },
  today_nav_update: { received_today: true, nav_date: '2026-12-10', verified_profit: -20,
    verification_status: 'verified', update_count: 1, return_pct: -2 },
}
const mixed = [
  { ...overseas, monitoring_profit: { kind: 'official_measurement', amount: -20, return_date: '2026-12-10' } },
  { ...pending, today_nav_update: { received_today: true, verified_profit: null, estimated_official_profit: -3 },
    monitoring_profit: { kind: 'official_measurement', amount: -3, return_date: session.date } },
  { code: 'C', overseas_recent: {}, monitoring_profit: { kind: 'estimate', amount: 8, return_date: '2026-12-10' } },
  { code: '017731', overseas_recent: { source: 'sina_fund_estimate', estimated_at: session.date, return_pct: 1.2 } },
]
const active = { ...session, mode: 'today', count: 3, total: 4, profit: -15, official_count: 2, estimate_count: 1 }
const disclosure = buildValuationSummaryView({ today: {
    change: {
    ...active, items: [
      { code: 'Q', amount: -20, status: 'verified', return_date: '2026-12-10' },
      { code: 'B', amount: -3, status: 'measured', return_date: session.date },
      { code: 'C', amount: 8, status: 'estimate', return_date: '2026-12-10' },
    ],
  },
  return_date: session.date, display_session: active,
  nav_updates: { received_count: 2, count: 1, pending_count: 1, profit: -20 },
} }, mixed)
assert.deepEqual(disclosure.contributions.map(item => [item.code, item.amount, item.isEstimated]),
  [['Q', -20, false], ['B', -3, true], ['C', 8, true]])
assert.equal(disclosure.contributions[2].dateLabel, '12-10')
assert.equal(disclosure.amount, -15)
assert.deepEqual(mixed.map(row => rowValuationView(row, active).amount), [-20, -3, 8, null])
assert.match(rowValuationView(mixed[3], active).mobileStatusLabel, /参考.*1.20%/)

// 同日收到两期，最新一期待核对，较早一期仍应进入主数和排行。
const multi = {
  ...mixed[0],
  today_nav_update: {
    ...overseas.today_nav_update, update_count: 2, verification_status: 'pending_basis',
    estimated_official_profit: 30,
  },
}
const multiView = rowValuationView(multi, null, session.date)
assert.equal(multiView.amount, -20)
assert.equal(multiView.returnPct, null)
assert.equal(multiView.isPendingVerify, true)
const multiSummary = buildValuationSummaryView({ today: {
    change: { profit: -20, items: [{ code: 'Q', amount: -20, status: 'verified', return_pct: null, return_date: null }] },
  return_date: session.date, display_session: active,
  nav_updates: { received_count: 1, count: 1, pending_count: 1, profit: -20 },
} }, [multi])
assert.equal(multiSummary.contributions[0].returnPct, null)
assert.equal(multiSummary.contributions[0].dateLabel, '多日')

const recent = (rows, profit = 10, count = 1) => buildValuationSummaryView({ today: {
  display_session: session,
  change: { count, profit, amount: 100, rate_pct: profit, date: session.date,
    items: rows.slice(0, count).map(row => ({ code: row.code, status: 'verified', ...row.session_profit })) },
} }, rows)
const weekend = recent([confirmed, pending, { ...overseas, today_nav_update: null }])
assert.equal(weekend.amount, 10)
assert.equal(weekend.ratePct, 10)
assert.equal(rowValuationView(pending, session).isEstimatedAmount, true)
assert.equal(rowValuationView(confirmed, session).isEstimatedAmount, false)
assert.deepEqual(weekend.contributions.map(item => item.code), ['A'])
assert.match(weekend.hint, /1\/3 只.*测算.*-3.00/)
assert.equal(recent([pending], null, 0).amount, null)
assert.equal(recent([pending], null, 0).ratePct, null)
assert.equal(recent([official('F', 0, true)], 0).isZero, true)
assert.equal(recent([official('F', 0, true)], 0).contributions.length, 0)
assert.equal(recent([official('F', 0.1, true), official('G', 0.2, true)], 0.3, 2).amount, 0.3)

// 行视图：跨日已核对 vs 跨日待核对(官方测算) vs 未披露QDII(主位为 null 绝不冒充今日)
const dsDec02 = { date: '2026-12-02', is_today: true, mode: 'today' }
const cdbEstimate = rowValuationView({
  ...base,
  nav_update_status: 'pending',
  next_disclosure_date: '2026-12-02',
  monitoring_profit: { kind: 'estimate', amount: 0, return_pct: 0, source: 'cfets_cdb_curve_estimate' },
}, dsDec02, '2026-12-02')
assert.equal(cdbEstimate.amount, 0)
assert.equal(cdbEstimate.statusLabel, '国开债曲线估算 · 待更新')
assert.equal(cdbEstimate.mobileStatusLabel, '国开债曲线估算 · 待更新')

const qdiiVerified = rowValuationView({
  ...base,
  today_nav_update: {
    received_today: true, nav_date: '2026-12-01', first_seen_at: '2026-12-02T21:18:00+08:00',
    update_count: 1, verification_status: 'verified', verification_reason: null,
    verified_profit: 202.34, estimated_official_profit: null, return_pct: 1.6,
  },
}, dsDec02, '2026-12-02')
assert.equal(qdiiVerified.bucket, 'updated_verified')
assert.equal(qdiiVerified.amount, 202.34)
assert.equal(qdiiVerified.amountToneLevel, 'strong')
assert.equal(qdiiVerified.statusLabel, '已核对 · 12-01净值')
assert.equal(qdiiVerified.mobileStatusLabel, '已核对 12-01')

const qdiiPending = rowValuationView({
  ...base,
  today_nav_update: {
    received_today: true, nav_date: '2026-12-01', first_seen_at: '2026-12-02T21:20:00+08:00',
    update_count: 1, verification_status: 'pending_basis', verification_reason: 'basis_unconfirmed',
    verified_profit: null, estimated_official_profit: 0.56, return_pct: 0.02,
  },
}, dsDec02, '2026-12-02')
assert.equal(qdiiPending.bucket, 'updated_pending')
assert.equal(qdiiPending.amount, 0.56)
assert.equal(qdiiPending.amountToneLevel, 'muted')
assert.equal(qdiiPending.returnPctToneLevel, 'strong')
assert.equal(qdiiPending.isEstimatedAmount, true)
assert.equal(qdiiPending.statusLabel, '待核对 · 12-01净值')

const qdiiAwaiting = rowValuationView({
  ...base,
  nav_date: '2026-11-30',
  daily_return_pct: 2.45,
  nav_update_status: 'pending',
  target_nav_date: '2026-12-01',
  next_disclosure_date: '2026-12-02',
  session_profit: { amount: 278.25, return_pct: 2.45, return_date: '2026-11-30', kind: 'official_measurement', in_session: false },
}, dsDec02, '2026-12-02')
assert.equal(qdiiAwaiting.bucket, 'awaiting')
assert.equal(qdiiAwaiting.amount, null)
assert.equal(qdiiAwaiting.returnPct, null)
assert.equal(qdiiAwaiting.statusLabel, '待更新 · 今晚披12-01')
assert.equal(qdiiAwaiting.priorNote, '上期 11-30 +2.45%')

const qdiiLatestNoDisclosure = rowValuationView({
  ...base,
  nav_date: '2026-12-01',
  daily_return_pct: 1.6,
  nav_update_status: 'updated',
  next_disclosure_date: '2026-12-03',
}, dsDec02, '2026-12-02')
assert.equal(qdiiLatestNoDisclosure.bucket, 'latest')
assert.equal(qdiiLatestNoDisclosure.amount, null)
assert.equal(qdiiLatestNoDisclosure.statusLabel, '已最新 · 12-01净值')
assert.equal(qdiiLatestNoDisclosure.statusSubLabel, '下次 12-03 晚间')

console.log('Today profit presentation checks passed')
