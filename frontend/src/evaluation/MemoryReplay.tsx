import { useId, useRef, useState, type SyntheticEvent } from 'react'
import {
  ArrowRight,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CirclePlay,
  Code2,
  RotateCcw,
} from 'lucide-react'
import type { Outcome, Report, Row } from '../domain'
import Modal from '../Modal'
import { displayName, valueOf } from '../format'
import { delta, fraction, percent } from './metrics'
import './memory-replay.css'

type Trial = NonNullable<Report['memory']>
type Example = Trial['examples'][number]
type Props = { report: Report; memory: Trial }

function reveal(event: SyntheticEvent<HTMLDetailsElement>) {
  if (event.currentTarget.open) event.currentTarget.scrollIntoView({ block: 'start' })
}

function question(text: string, term: string) {
  const pos = text.indexOf(term)
  if (pos < 0) return text
  return (
    <>
      {text.slice(0, pos)}
      <mark>{term}</mark>
      {text.slice(pos + term.length)}
    </>
  )
}

function ColdStart({ examples }: Pick<Trial, 'examples'>) {
  return (
    <section>
      <h3>尚未绑定的团队叫法</h3>
      <ul className="mr-cold">
        {examples.map((item) => (
          <li key={item.id}>
            <code>{item.id}</code>
            <span>{question(item.question, item.term)}</span>
            <small>{item.cold === 'clarify' ? '待澄清' : item.cold_passed ? '通过' : '未通过'}</small>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Results({ outcome, warehouse }: { outcome: Outcome; warehouse: Report['warehouse'] }) {
  const primary = outcome.preview ?? []
  const secondary = outcome.secondary_preview ?? []
  const [group, column] = outcome.actual_columns ?? []
  if (!group || !column || !primary.length) return <p>{outcome.detail}</p>
  // Ranking order and even the set of observed groups may vary between snapshots.
  const values = (rows: Row[]) => new Map(rows.map((row) => [row[group], row[column]]))
  const left = values(primary)
  const right = values(secondary)
  const groups = [...new Set([...left.keys(), ...right.keys()])]
  const unit = column.endsWith('率') ? '%' : column.endsWith('GMV') ? '元' : ''
  return (
    <table className="mr-result" aria-label={'回访结果 · ' + column}>
      <thead>
        <tr>
          <th scope="col">{group}</th>
          <th scope="col">种子 {warehouse.seed}</th>
          {!!right.size && <th scope="col">种子 {warehouse.secondary_seed}</th>}
        </tr>
      </thead>
      <tbody>
        {groups.map((key) => (
          <tr key={String(key)}>
            <th scope="row">{key}</th>
            <td>{valueOf(left.get(key) ?? null, unit)}</td>
            {!!right.size && <td>{valueOf(right.get(key) ?? null, unit)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Statement({ label, sql, other }: { label: string; sql: string; other: string }) {
  // Keep the exported statement byte for byte. Only highlight changed literals.
  const parts = sql.split(/('(?:''|[^'])*')/g)
  return (
    <div>
      <h4>{label}</h4>
      <pre aria-label={label}>
        {parts.map((part, i) =>
          i % 2 && !other.includes(part) ? <mark key={i}>{part}</mark> : part,
        )}
      </pre>
    </div>
  )
}

function Revisit({ item, report }: { item: Example; report: Report }) {
  const outcome = report.cases.find((c) => c.id === item.id)?.outcomes.full
  if (!outcome) return <p>本次回放缺少回访记录。</p>
  return (
    <section>
      <h3 className="mr-binding">
        <code>{item.id}</code> {item.term} <ArrowRight size={16} /> <strong>{item.metric}</strong>
      </h3>
      <div className="mr-split">
        <dl className="mr-questions">
          <dt>纠偏时提问</dt>
          <dd>{question(item.training_question, item.term)}</dd>
          <dt>更换条件后回访</dt>
          <dd>{question(item.question, item.term)}</dd>
        </dl>
        <div>
          <h4>
            {displayName(outcome.actual_columns?.[1] ?? item.metric)} · 最终复测
            {item.paired ? '通过' : '待核对'}
          </h4>
          <Results outcome={outcome} warehouse={report.warehouse} />
        </div>
      </div>
      {outcome.sql && item.training_sql && (
        <details className="mr-disclosure" onToggle={reveal}>
          <summary>
            <Code2 size={16} /> 对照两次 SQL
            <span>{item.recompiled ? '按新条件重编译' : '查看执行记录'}</span>
            <ChevronDown size={15} />
          </summary>
          <div className="mr-split mr-code">
            <Statement label="绑定时 SQL" sql={item.training_sql} other={outcome.sql} />
            <Statement label="回访时 SQL" sql={outcome.sql} other={item.training_sql} />
          </div>
        </details>
      )}
    </section>
  )
}

function ReplayDialog({ report, memory, close }: Props & { close: () => void }) {
  const group = useId()
  const [step, setStep] = useState(0)
  const { curve, examples, controls, all_cold, all_warm, core_replay } = memory
  const point = curve[step]
  const last = step === curve.length - 1
  // Earlier recordings only expose the newly correct IDs. Never guess based on row order.
  const gained = point.correct.filter((id) => !curve[step - 1]?.correct.includes(id))
  const current = examples.find((e) =>
    point.term ? e.term === point.term : gained.length === 1 && e.id === gained[0],
  )
  return (
    <Modal title="纠偏实验回放" wide onClose={close}>
      <div className="mr-steps" role="radiogroup" aria-label="选择纠偏轮次">
        {curve.map((p, i) => (
          <label key={p.count}>
            <input
              type="radio"
              name={group}
              checked={step === i}
              onChange={() => setStep(i)}
              aria-label={
                (p.count ? '第 ' + p.count + ' 轮' : '冷启动') + '，主快照答对 ' + percent(p.accuracy)
              }
            />
            {p.count ? p.count + ' 条' : '冷启动'}
            <b>{percent(p.accuracy)}</b>
          </label>
        ))}
      </div>
      <div className="mr-round" role="status" aria-live="polite" aria-atomic="true">
        <span>
          主快照答对 <strong>{point.correct.join('、') || '0 题'}</strong>
        </span>
        <span>
          两份快照均答对 <strong>{fraction(point.both)}</strong>
        </span>
      </div>
      <div key={step} className="mr-content" role="region" aria-label="本轮证据" tabIndex={0}>
        {point.count === 0 ? (
          <ColdStart examples={examples} />
        ) : current ? (
          <Revisit report={report} item={current} />
        ) : (
          <p>本轮新增的叫法未单独记录。</p>
        )}
        <div className="mr-summary">
          <p>
            全部业务题 {fraction(all_cold)} → {fraction(all_warm)}，准确率
            <strong>{delta(all_cold, all_warm)}</strong>。
          </p>
          <details className="mr-checks" onToggle={reveal}>
            <summary>
              <span>
                <span>原题保持一致 {fraction(core_replay.unchanged)}</span> ·{' '}
                <span>防误用对照 {fraction(controls)}</span>
              </span>
              <ChevronDown size={15} />
            </summary>
            <p>
              原题复测核对主查询 SQL
              与评分是否改变。以下对照检查关掉记忆、使用标准名称、条件冲突和删除后重启的行为。
            </p>
            <ul aria-label="逐项防误用对照">
              {memory.control_cases.map((check) => (
                <li key={check.name + check.question}>
                  <span>{check.name}</span>
                  <span>{check.question}</span>
                  <b data-passed={check.passed}>{check.passed ? '通过' : '未通过'}</b>
                </li>
              ))}
            </ul>
          </details>
        </div>
      </div>
      <div className="mr-footer">
        <p>只读回放 · 人工确认 {examples.length} 个叫法，模型权重未变</p>
        <div>
          <button
            type="button"
            className="btn plain"
            disabled={step === 0}
            onClick={() => setStep(step - 1)}
          >
            <ChevronLeft size={15} /> 上一轮
          </button>
          <button type="button" className="btn primary" onClick={() => setStep(last ? 0 : step + 1)}>
            {last ? (
              <>
                <RotateCcw size={14} /> 回到开头
              </>
            ) : (
              <>
                下一轮 <ChevronRight size={15} />
              </>
            )}
          </button>
        </div>
      </div>
    </Modal>
  )
}

export default function MemoryReplay({ report, memory }: Props) {
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  function close() {
    setOpen(false)
    requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }))
  }
  if (
    !memory.examples?.length ||
    !memory.curve.length ||
    !memory.core_replay ||
    !memory.control_cases
  )
    return null
  return (
    <>
      <button
        type="button"
        className="mr-open"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
        ref={trigger}
      >
        <CirclePlay size={16} /> 回放纠偏实验 <ChevronRight size={15} />
      </button>
      {open && <ReplayDialog report={report} memory={memory} close={close} />}
    </>
  )
}
