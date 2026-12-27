import { Fragment, useState } from 'react'
import { ArrowRight, Check, CircleAlert, FileCode2, ShieldCheck } from 'lucide-react'
import type { Report, RepairTrace } from '../domain'
import { numeric } from '../format'
import Modal from '../Modal'
import './repair-replay.css'

type Probe = Report['repairs'][number]
type SqlField = 'fault_sql' | 'generated_sql' | 'approved_sql' | 'reference_sql'
const sources: [SqlField, string][] = [
  ['fault_sql', '故障 SQL'],
  ['generated_sql', '改写候选'],
  ['approved_sql', '实际执行'],
  ['reference_sql', '独立参考'],
]

function Highlight({ sql, fragment }: { sql: string; fragment: string }) {
  if (!fragment) return <>{sql}</>
  return (
    <>
      {sql.split(fragment).map((part, i) => (
        <Fragment key={i}>
          {i > 0 && <mark>{fragment}</mark>}
          {part}
        </Fragment>
      ))}
    </>
  )
}

function SourceCode({ trace }: { trace: RepairTrace }) {
  const [field, setField] = useState<SqlField>('fault_sql')
  const highlight =
    field === 'fault_sql' ? trace.before : field === 'reference_sql' ? '' : trace.after
  return (
    <details className="fix-source">
      <summary>
        <FileCode2 size={15} /> 查看四份 SQL
      </summary>
      <div role="group" aria-label="SQL 来源" className="fix-sources">
        {sources.map(([id, label]) => (
          <button type="button" aria-pressed={field === id} key={id} onClick={() => setField(id)}>
            {label}
          </button>
        ))}
      </div>
      <pre className={field === 'fault_sql' ? 'faulty' : ''} tabIndex={0} aria-label="修复实验 SQL">
        <code>
          <Highlight sql={trace[field]} fragment={highlight} />
        </code>
      </pre>
    </details>
  )
}

function CheckAmounts({ trace }: { trace: RepairTrace }) {
  const [index, setIndex] = useState(0)
  const sample = trace.samples[index] || trace.samples[0]
  if (!sample) return null
  const expected = sample.expected
  const actual = sample.actual
  return (
    <section className="fix-check">
      <div className="fix-check-heading">
        <h3>
          逐月对账 <span>有效 GMV · 元</span>
        </h3>
        <div role="group" aria-label="切换数仓种子" className="fix-seeds">
          {trace.samples.map((s, i) => (
            <button
              type="button"
              key={s.seed}
              aria-pressed={s === sample}
              onClick={() => setIndex(i)}
            >
              种子 {s.seed}
            </button>
          ))}
        </div>
      </div>
      <div aria-live="polite">
        <table aria-label={'种子 ' + sample.seed + ' 逐月金额核对'}>
          <thead>
            <tr>
              <th>月份</th>
              <th>改写结果</th>
              <th>独立参考</th>
              <th>差额</th>
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: Math.max(expected.length, actual.length) }, (_, i) => {
              const row = actual[i],
                other = expected[i]
              const aligned = row && other && row.月份 === other.月份
              const diff = aligned
                ? (Math.round(row.有效GMV * 100) - Math.round(other.有效GMV * 100)) / 100
                : null
              return (
                <tr key={i}>
                  <th scope="row">{other?.月份 ?? row?.月份}</th>
                  <td>{row ? numeric(row.有效GMV) : '—'}</td>
                  <td>{other ? numeric(other.有效GMV) : '—'}</td>
                  <td className={diff === 0 ? 'matched' : 'mismatch'}>
                    {diff === null ? '未匹配' : numeric(diff)}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
        <p className={'fix-status ' + (sample.passed ? 'matched' : 'mismatch')}>
          {sample.passed ? <ShieldCheck size={15} /> : <CircleAlert size={15} />}
          {sample.attempts} 次改写 ·{' '}
          {sample.passed ? '复审通过，所有月份与金额一致' : '未通过结果核对'}
        </p>
      </div>
    </section>
  )
}

export default function RepairReplay({
  items,
  initial,
  onClose,
}: {
  items: Probe[]
  initial: string
  onClose: () => void
}) {
  const [selected, setSelected] = useState(initial)
  const current = items.find((p) => p.id === selected)
  if (!current?.trace) return null
  const trace = current.trace
  const verified = trace.samples.filter((s) => s.passed).length
  return (
    <Modal title="SQL 自愈实录" wide onClose={onClose}>
      <div className="fix-replay">
        <div role="group" className="fix-probes" aria-label="选择故障">
          {items
            .filter((p) => p.trace)
            .map((p) => (
              <button
                key={p.id}
                type="button"
                aria-label={p.id + ' ' + p.title}
                aria-pressed={p.id === selected}
                onClick={() => setSelected(p.id)}
              >
                <span>{p.id}</span>
                <span>{p.title}</span>
              </button>
            ))}
        </div>
        <div className="fix-meta">
          <h3>{current.title}</h3>
          <span className={current.full.passed ? 'matched' : 'mismatch'}>
            {current.full.passed && <Check size={14} />} {verified}/{trace.samples.length} 份快照通过
          </span>
        </div>
        <p className="fix-question">{trace.question}</p>
        <div className="fix-compare">
          <div>
            <span>故障片段</span>
            <code>{trace.before}</code>
          </div>
          <ArrowRight size={17} aria-hidden="true" />
          <div>
            <span>重编译后</span>
            <code>{trace.after}</code>
          </div>
        </div>
        <p className="fix-explanation">
          <strong>{current.full.detail}</strong>
          {trace.repairs[0] && <> · {trace.repairs[0].change}</>}
        </p>
        <CheckAmounts trace={trace} />
        <SourceCode trace={trace} />
        <p className="fix-method">
          固定查询每次只引入一种故障。应用从已确认的指标、时间和地区重新生成查询。独立参考逐单转为整数分，再排除全额退款单并按月合计。
        </p>
      </div>
    </Modal>
  )
}
