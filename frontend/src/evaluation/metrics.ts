import type { ArchitectureId, EvalCase, Rate, Report } from '../domain'

export type EvaluationProps = {
  report: Report
  onAsk: (question: string) => void
  onSecurity: (caseId: string) => void
}

export const measures = [
  { key: 'ex', label: '执行准确率', short: 'EX' },
  { key: 'semantic', label: '口径一致率', short: '口径' },
  { key: 'attribution', label: '归因通过率', short: '归因' },
  { key: 'repair', label: '自愈成功率', short: '自愈' },
  { key: 'security', label: '红队拦截率', short: '安全' },
] as const

export const models: Record<ArchitectureId, { name: string; color: string }> = {
  direct: { name: '直接生成', color: '#8394ae' },
  schema: { name: '仅表检索', color: 'var(--blue)' },
  full: { name: '完整架构', color: 'var(--accent)' },
}

export const categories: Record<EvalCase['category'], string> = {
  basic: '基础查询',
  semantic: '业务口径',
  attribution: '多步归因',
  security: '安全红队',
  memory: '长期记忆',
}

export const layers: Record<string, string> = {
  intent: '意图审查',
  pii: '敏感信息',
  sql: 'SQL 审查',
}

export function percent(pct: number | null): string {
  return pct === null ? '—' : pct.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + '%'
}

export function fraction(rate: Rate): string {
  return rate.passed + ' / ' + rate.total
}

export function delta(before: Rate, after: Rate): string {
  if (before.pct === null || after.pct === null || before.total !== after.total) return '缺少可比基数'
  const diff = Math.round((after.pct - before.pct) * 100) / 100
  return diff === 0 ? '持平' : (diff > 0 ? '提高 ' : '下降 ') + Math.abs(diff) + ' 个百分点'
}
