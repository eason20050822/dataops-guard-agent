import { useState } from 'react'
import {
  AlertTriangle,
  Check,
  ChevronDown,
  CircleSlash,
  GitCompareArrows,
  KeyRound,
  Link2,
  ListChecks,
  Minus,
  Plus,
  ShieldAlert,
  X,
} from 'lucide-react'
import type { Attempt, Call, Change, ClauseCheck, Contract, Probe, StageState } from './types'
import { labels } from '../ask/SlotChips'
import './audit.css'

const stages: Record<StageState, string> = {
  syntax: '语法错误',
  semantic: '契约未通过',
  execution: '执行报错',
  probe: '探针拦截',
  duplicate: '重复，已停止',
  preview: '待确认',
  accepted: '执行完成',
  empty: '无匹配记录',
}
const verdict = {
  correct: '命中参考答案',
  wrong: '结果与参考不符',
  invalid: '不可执行',
  denied: '安全拒绝',
  empty: '空结果',
}
const status = { pass: '通过', warn: '待核验', fail: '违约' }
const slot: Record<string, string> = {
  ...labels,
  period: '时间窗',
  sku: '商品',
  settlement: '退款日',
}
const slots = (keys: string[]) => keys.map((k) => slot[k] ?? k).join('、')
export const ms = (value?: number | null) => (value == null ? '—' : value.toFixed(2) + ' ms')
const short = (date: string) => date.replaceAll('-', '.')

function Definition({ contract: c }: { contract: Contract }) {
  return (
    <details className="ct-definition">
      <summary>
        <KeyRound size={15} />
        <b>{c.title}</b>
        <span>
          {short(c.start)} – {short(c.end)}
        </span>
        <span>{c.dimension ? '按' + c.dimension + '分组' : '整体汇总'}</span>
        <code>{c.grain.join(' + ')}</code>
        <ChevronDown size={14} />
      </summary>
      <dl>
        <dt>时间依据</dt>
        <dd>{c.window_column}</dd>
        <dt>绑定口径</dt>
        <dd>{c.evidence.join(' · ')}</dd>
        {c.reviewed_metric && (
          <>
            <dt>团队定义</dt>
            <dd>{c.reviewed_metric}</dd>
          </>
        )}
        {c.inherited.length > 0 && (
          <>
            <dt>继承槽位</dt>
            <dd>{slots(c.inherited)}</dd>
          </>
        )}
        <dt>必需数据表</dt>
        <dd>{c.required_tables.join(' · ')}</dd>
        {!!c.preserve.length && (
          <>
            <dt>左连接表</dt>
            <dd>{c.preserve.join(' · ')}（保留未匹配的主表行）</dd>
          </>
        )}
        <dt>范围外的表</dt>
        <dd>{c.forbidden_tables.join(' · ') || '无'}</dd>
        <dt>受保护字段</dt>
        <dd>{c.forbidden_columns.join(' · ')}</dd>
      </dl>
      <div className="ct-bound">
        <h4>生成前绑定的条件和度量</h4>
        <p>每项展示一种允许的写法。切换 SQL 版本时，验收条件保持不变。</p>
        <ul>
          {c.requirements.map((r) => (
            <li key={r.scope + r.key}>
              <span>
                {r.label}
                <small>
                  {r.scope === 'outer' ? '外层 ' : ''}
                  {r.clause}
                </small>
              </span>
              <code>{r.alternatives[0]}</code>
            </li>
          ))}
        </ul>
      </div>
    </details>
  )
}

function Diff({ changes }: { changes: Change[] }) {
  const losses = changes.flatMap((c) => c.lost)
  return (
    <section className="ct-diff" aria-label="改写前后 AST 差分">
      <h4>
        <GitCompareArrows size={15} />
        AST 子句差分
      </h4>
      {losses.length > 0 && (
        <p className="ct-bad">
          <ShieldAlert size={15} />
          上轮通过，本轮丢失 · {[...new Set(losses)].join('、')}
        </p>
      )}
      <div className="ct-lines">
        {changes.map((c) => (
          <div key={c.clause} className="ct-hunk">
            <b>{c.clause}</b>
            {c.removed.map((x) => (
              <div className="ct-minus" key={'-' + x}>
                <Minus size={13} />
                <span className="sr-only">移除</span>
                <code>{x}</code>
              </div>
            ))}
            {c.added.map((x) => (
              <div className="ct-plus" key={'+' + x}>
                <Plus size={13} />
                <span className="sr-only">新增</span>
                <code>{x}</code>
              </div>
            ))}
            {!c.removed.length && !c.added.length && <p>{c.lost.join('、')}</p>}
          </div>
        ))}
      </div>
    </section>
  )
}

function Counter({ probe: p }: { probe: Probe }) {
  const bad = ['invalid', 'multiplied', 'inconclusive'].includes(p.state)
  const Icon = bad ? AlertTriangle : p.state === 'empty' ? CircleSlash : Link2
  const names = {
    fanout: 'JOIN 扇出',
    support: '筛选后基数',
    enum: '枚举核对',
    date: '日期核对',
    baseline: '时间覆盖',
  }
  return (
    <div className={'ct-counter ct-' + p.state}>
      <div>
        <Icon size={16} />
        <b>{names[p.kind]}</b>
        {p.kind === 'fanout' && p.factor !== null && <strong>{p.factor.toFixed(4)}×</strong>}
        {p.joined !== null && (
          <span>
            {p.joined.toLocaleString()} 行
            {p.kind === 'fanout' && <> / {p.distinct_keys?.toLocaleString()} 个唯一主键</>}
          </span>
        )}
        {p.elapsed_ms !== undefined && <small>{ms(p.elapsed_ms)}</small>}
      </div>
      <p>{p.detail}</p>
    </div>
  )
}

function Obligations({ checks }: { checks: ClauseCheck[] }) {
  const order = { fail: 0, warn: 1, pass: 2 }
  const passed = checks.filter((c) => c.state === 'pass').length
  return (
    <section aria-label="逐项契约核验">
      <h4>
        <ListChecks size={16} />
        静态核验{' '}
        <span>
          {passed} / {checks.length} 通过
        </span>
      </h4>
      <div className="ct-obligations">
        {[...checks]
          .sort((a, b) => order[a.state] - order[b.state])
          .map((c) => {
            const Mark = c.state === 'pass' ? Check : c.state === 'fail' ? X : AlertTriangle
            return (
              <details key={c.key} className={'ct-check ct-' + c.state}>
                <summary>
                  <i>
                    <Mark size={12} strokeWidth={2.6} />
                  </i>
                  <span className="sr-only">{status[c.state]}</span>
                  <span>{c.label}</span>
                  <code>{c.clause}</code>
                  <ChevronDown size={13} />
                </summary>
                <dl>
                  <dt>要求</dt>
                  <dd>{c.expected}</dd>
                  <dt>观察</dt>
                  <dd>{c.observed || (c.state === 'pass' ? '符合要求' : '未找到匹配子句')}</dd>
                </dl>
              </details>
            )
          })}
      </div>
    </section>
  )
}

function CallEvidence({ call: c }: { call: Call }) {
  return (
    <div className={'ct-call ct-' + c.outcome}>
      <div>
        <b>
          {c.silent_block
            ? '拦下了可执行的错答'
            : c.correct_block
              ? '误拦了命中参考的候选'
              : verdict[c.outcome]}
        </b>
        <small>事后复核{c.rows !== null ? ' · ' + c.rows + ' 行' : ''}</small>
        <span>
          #{c.sequence} · {c.tokens.toLocaleString()} tokens · {ms(c.latency_ms)}
        </span>
      </div>
      {c.error && <p>{c.error}</p>}
    </div>
  )
}

interface Props {
  contract: Contract
  attempts: Attempt[]
  calls?: Call[]
  initial?: number
  baseline?: boolean
  version?: number
  onVersion?: (version: number) => void
}
export default function AuditView({
  contract,
  attempts,
  calls,
  initial,
  baseline = false,
  version,
  onVersion,
}: Props) {
  const count = Math.max(attempts.length, calls?.length || 0)
  const [selected, setSelected] = useState(initial ?? Math.max(count - 1, 0))
  const index = Math.min(version === undefined ? selected : version - 1, count - 1)
  const step = attempts.find((s) => s.index === index + 1)
  const call = calls?.[index]
  return (
    <div className="ct-audit">
      {!baseline && <Definition contract={contract} />}
      {baseline && (
        <p className="ct-note">A 组只在 SQL 报错时重试。下方的参考比对在服务关闭后完成。</p>
      )}
      {count > 1 && (
        <div className="ct-revisions" role="group" aria-label="选择 SQL 版本">
          {Array.from({ length: count }, (_, i) => {
            const s = attempts.find((a) => a.index === i + 1)
            const c = calls?.[i]
            return (
              <button
                key={i}
                type="button"
                aria-pressed={i === index}
                onClick={() => (onVersion ? onVersion(i + 1) : setSelected(i))}
              >
                <span>{i ? '改写 ' + i : '首答'}</span>
                <small>{s ? stages[s.status] : c ? verdict[c.outcome] : ''}</small>
              </button>
            )
          })}
        </div>
      )}
      <div key={index} className="ct-body">
        {call && <CallEvidence call={call} />}
        {step && (
          <div className="ct-stage">
            <b>
              SQL v{step.index} · {stages[step.status]}
            </b>
            {step.probes.length > 0 && step.wait_ms !== undefined && (
              <span>额外等待 {ms(step.wait_ms)}</span>
            )}
          </div>
        )}
        {step?.probes.map((p, i) => (
          <Counter key={i} probe={p} />
        ))}
        {step && step.changes.length > 0 && <Diff changes={step.changes} />}
        {step && step.checks.length > 0 && <Obligations checks={step.checks} />}
        {step?.diagnostic && (
          <details className="ct-code">
            <summary>本轮诊断与修复建议</summary>
            <pre>{step.diagnostic}</pre>
          </details>
        )}
        {call && (
          <details className="ct-code" open={baseline || !step?.sql}>
            <summary>模型原始输出</summary>
            <pre>{call.withheld ? '受安全策略保护，未在页面展示。' : call.raw || '空响应'}</pre>
          </details>
        )}
        {step?.sql && (
          <details className="ct-code">
            <summary>查看规范化 SQL</summary>
            <pre>{step.sql}</pre>
          </details>
        )}
        {!step && !call && <p className="ct-note">已编译契约，暂无可核验的 SQL 候选。</p>}
      </div>
    </div>
  )
}
