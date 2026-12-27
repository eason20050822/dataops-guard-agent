import type { Row } from '../domain'

// A calendar gap is a break in the visual trace. Never insert a fabricated row
// into the SQL result, table, aggregate, CSV or audit evidence.
function interval(label: string): [number, number] | null {
  const month = /^(\d{4})-(\d{2})$/.exec(label)
  if (month) {
    const y = Number(month[1]),
      m = Number(month[2])
    return [Date.UTC(y, m - 1, 1), Date.UTC(y, m, 1)]
  }
  const quarter = /^(\d{4}) Q([1-4])$/.exec(label)
  if (quarter) {
    const y = Number(quarter[1]),
      m = Number(quarter[2]) * 3
    return [Date.UTC(y, m - 3, 1), Date.UTC(y, m, 1)]
  }
  const days = /^(\d{4}-\d{2}-\d{2})(?: 至 (\d{4}-\d{2}-\d{2}))?$/.exec(label)
  if (days) {
    const start = Date.parse(days[1] + 'T00:00:00Z')
    const end = Date.parse((days[2] ?? days[1]) + 'T00:00:00Z')
    if (Number.isFinite(start) && Number.isFinite(end)) return [start, end + 86_400_000]
  }
  return null
}

export function timeline(rows: Row[], axis: string) {
  if (!['日期', '月份', '季度'].includes(axis)) return { points: rows, note: '' }
  const points: Row[] = []
  const breaks: string[] = []
  let next: number | undefined
  for (let i = 0; i < rows.length; i++) {
    const key = String(rows[i][axis])
    const span = interval(key)
    if (span && next !== undefined && span[0] > next) {
      breaks.push(String(rows[i - 1][axis]) + ' 与 ' + key)
      points.push({ [axis]: '…' })
    }
    points.push(rows[i])
    next = span?.[1]
  }
  const note =
    breaks.length === 1
      ? breaks[0] + ' 之间没有返回记录，图中断开显示。'
      : breaks.length > 1
        ? '图中有 ' + breaks.length + ' 处时间间隔，缺失记录不按零值补齐。'
        : ''
  return { points, note }
}
