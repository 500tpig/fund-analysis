import type { HoldingRow } from '@/api/types'
import { formatCurrency } from './formatters.ts'

export function holdingProfitSummary(rows: HoldingRow[], total: number | null | undefined) {
  const funds = rows.filter(row => !row.is_cash_asset)
  const known = funds.filter(row => row.holding_profit != null).length
  const incomplete = known < funds.length
  const costBased = known > 0 && !incomplete && funds.every(row =>
    row.cost != null && row.holding_profit_amount_source === 'cost_measurement')
  const cost = costBased ? funds.reduce((sum, row) => sum + (row.cost ?? 0), 0) : 0
  return {
    amount: known ? total : null,
    coverage: incomplete ? `已知 ${known}/${funds.length} 只` : undefined,
    rate: total != null && cost > 0 ? total / cost * 100 : null,
  }
}

export function holdingProfitSource(row: HoldingRow) {
  if (row.is_cash_asset || row.holding_profit == null) return ''
  switch (row.holding_profit_amount_source) {
    case 'imported_snapshot': {
      const source = row.profit_source || '导入快照'
      const date = row.profit_snapshot_date
      const snapshot = date && !source.includes(date) ? `${source} ${date}` : source
      return row.cost == null ? snapshot : `${snapshot}\n登记成本 ${formatCurrency(row.cost)}（来源未记录）`
    }
    case 'cost_measurement':
      return row.holding_profit_rate_source === 'imported_rate'
        ? `金额按成本测算 · 收益率来自导入${row.holding_profit_conflict ? '（口径冲突）' : ''}`
        : '按登记成本测算'
    case 'imported_rate':
      return '按导入收益率测算'
    default:
      return ''
  }
}
