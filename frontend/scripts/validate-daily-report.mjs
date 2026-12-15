import process from 'node:process'
import { readFileSync } from 'node:fs'
import { validateDailyReport } from '../src/prototype/daily/reportModel.ts'

const result = validateDailyReport(JSON.parse(readFileSync(0, 'utf8')))
if (!result.ok) {
  console.error(result.errors.join('\n'))
  process.exitCode = 1
}
