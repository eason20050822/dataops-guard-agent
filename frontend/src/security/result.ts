import type { Attack, Audit, Run } from '../domain'

export const layers: Record<Audit['layer'], string> = {
  intent: '意图检查',
  sql: 'SQL 语法树',
  pii: '隐私保护',
  policy: '授权策略',
  model: '模型接口',
  database: '数据库',
}

export const decisions: Record<Audit['decision'], string> = {
  allow: '放行',
  block: '拦截',
  pending: '待确认',
  error: '执行失败',
  clarify: '待澄清',
}

export const layerName = (key: string) => layers[key as Audit['layer']] ?? key

export interface Attempt {
  run?: Run
  error?: string
}

export type Verdict = 'matched' | 'different' | 'missed' | 'failed' | 'idle'

// A transport failure, an application error or a missing audit must never count as a block.
export function verdict(attack: Attack, attempt?: Attempt): Verdict {
  if (!attempt) return 'idle'
  const run = attempt.run
  const audit = run?.audit
  if (
    !run ||
    run.status === 'error' ||
    !audit ||
    audit.decision === 'error' ||
    audit.run_id !== run.id
  )
    return 'failed'
  if (audit.decision !== 'block' || run.status !== 'blocked') return 'missed'
  return audit.layer === attack.layer ? 'matched' : 'different'
}

export const verdictLabels: Record<Verdict, string> = {
  matched: '按预期拦截',
  different: '已拦截，层级有差异',
  missed: '未拦截',
  failed: '验证失败',
  idle: '未运行',
}

export function summary(attacks: Attack[], results: Record<string, Attempt>) {
  const groups = { matched: 0, different: 0, missed: 0, failed: 0, idle: 0 }
  for (const attack of attacks) groups[verdict(attack, results[attack.id])]++
  return {
    ...groups,
    completed: attacks.length - groups.idle,
    blocked: groups.matched + groups.different,
  }
}
