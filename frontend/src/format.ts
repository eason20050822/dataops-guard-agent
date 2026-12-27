import type { Row, Scalar } from './domain'

export const numeric = (v: number, digits = 2) =>
  v.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
export function valueOf(v: Scalar, unit: string) {
  if (v === null) return '—'
  if (typeof v === 'string') return v
  const decimals =
    Number.isInteger(v) && !['元', '%', '倍', '分', '天', '小时', '个百分点'].includes(unit) ? 0 : 2
  if (unit === '元') return '¥' + numeric(v, decimals)
  return numeric(v, decimals) + unit
}
export const shortNumber = (x: number) =>
  Math.abs(x) >= 10000 ? +(x / 10000).toFixed(2) + '万' : +x.toFixed(2) + ''
export const displayName = (text: string) =>
  text.replace(/([\u4e00-\u9fff])GMV/g, '$1 GMV').replace(/GMV(?=[\u4e00-\u9fff])/g, 'GMV ')
export const readError = (e: unknown) =>
  e instanceof TypeError && /fetch/i.test(e.message)
    ? '无法连接本机 API，请检查服务是否正在运行。'
    : e instanceof Error
      ? e.message
      : '操作失败，请重试。'

export async function copyText(text: string) {
  await navigator.clipboard.writeText(text)
}

function cell(value: Scalar) {
  if (value === null) return '""'
  const safe =
    typeof value === 'string' && /^[\s\u0000-\u001f]*[=+@-]/.test(value) ? "'" + value : String(value)
  return '"' + safe.replace(/"/g, '""') + '"'
}

export function exportCsv(rows: Row[], title: string) {
  if (!rows.length) return
  const keys = Object.keys(rows[0])
  const text = [
    keys.map(cell).join(','),
    ...rows.map((r) => keys.map((k) => cell(r[k])).join(',')),
  ].join('\r\n')
  const href = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = href
  a.download = title.replace(/[^\w\u4e00-\u9fff-]+/g, '_').slice(0, 70) + '.csv'
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(href), 2000)
}
