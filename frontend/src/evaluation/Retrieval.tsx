import { useId, useState } from 'react'
import { ArrowRight, Check, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react'
import type { Rate, RetrievalExperiment, RetrievalMethod, RetrievalProbe } from '../domain'
import { delta, fraction, percent } from './metrics'
import './retrieval.css'

const methods: [RetrievalMethod, string][] = [
  ['bm25', 'BM25'],
  ['cosine', '余弦'],
  ['rrf', 'RRF'],
  ['previous', '旧版'],
  ['full', '新版'],
]
type Split = 'holdout' | 'development'

function Score({ rate }: { rate: Rate }) {
  return (
    <td>
      <span>{fraction(rate)}</span>
      <div className="rg-track" aria-hidden="true">
        <i style={{ width: percent(rate.pct ?? 0) }} />
      </div>
    </td>
  )
}

function MethodTable({ probe }: { probe: RetrievalProbe }) {
  const { previous, full } = probe.methods
  return (
    <div className="rg-methods">
      <table aria-label="五种检索方式的命中情况">
        <thead>
          <tr>
            <th scope="col">方法</th>
            <th scope="col">首位命中</th>
            <th scope="col">前三命中</th>
            <th scope="col">MRR</th>
          </tr>
        </thead>
        <tbody>
          {methods.map(([key, title]) => {
            const scores = probe.methods[key]
            return (
              <tr key={key} className={'rg-' + key}>
                <th scope="row">{title}</th>
                <Score rate={scores.top1} />
                <Score rate={scores.recall_at_3} />
                <td>{scores.mrr.toFixed(4)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <p className="ev-caption">
        新版按业务对象和统计单位重排，首位命中率从 {percent(previous.top1.pct)} 变为{' '}
        {percent(full.top1.pct)}，{delta(previous.top1, full.top1)}。
      </p>
      <p className="ev-caption">
        RRF 融合 BM25 和余弦排名。每题只有一个目标口径，MRR 是目标名次倒数的平均值。没有召回的题记 0
        分。
      </p>
    </div>
  )
}

function Candidates({ probe, titles }: { probe: RetrievalProbe; titles: Record<string, string> }) {
  const { cases } = probe
  const misses = cases.filter(({ rank }) => rank.full === null || rank.full > 3)
  const offTop = cases.filter(({ rank }) => rank.full !== 1)
  const groups = { 未进前三: misses, 未排首位: offTop, 全部: cases }
  const [filter, setFilter] = useState<keyof typeof groups>(
    misses.length ? '未进前三' : offTop.length ? '未排首位' : '全部',
  )
  const [index, setIndex] = useState(0)
  const rows = groups[filter]
  const row = rows[index]
  const name = (id: string) => titles[id] ?? id
  return (
    <div className="rg-inspect">
      <div role="group" aria-label="按新版排名筛选" className="ev-filters">
        {(Object.keys(groups) as (keyof typeof groups)[]).map((label) => (
          <button
            type="button"
            key={label}
            disabled={!groups[label].length}
            aria-pressed={filter === label}
            onClick={() => {
              setFilter(label)
              setIndex(0)
            }}
          >
            {label} {groups[label].length}
          </button>
        ))}
      </div>
      <div className="rg-picker">
        <select
          aria-label="选择检索题"
          className="field"
          value={row.id}
          onChange={(event) => setIndex(event.target.selectedIndex)}
        >
          {rows.map(({ id, target }) => (
            <option key={id} value={id}>
              {id} · {name(target)}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="icon-btn"
          aria-label="上一道检索题"
          disabled={index === 0}
          onClick={() => setIndex(index - 1)}
        >
          <ChevronLeft size={16} />
        </button>
        <span>
          {index + 1} / {rows.length}
        </span>
        <button
          type="button"
          className="icon-btn"
          aria-label="下一道检索题"
          disabled={index + 1 === rows.length}
          onClick={() => setIndex(index + 1)}
        >
          <ChevronRight size={16} />
        </button>
      </div>
      <div className="rg-question" role="status">
        <p>{row.question}</p>
        <span>
          目标口径 <b>{name(row.target)}</b>
        </span>
        <span>新版{row.rank.full === null ? '未召回' : '排第 ' + row.rank.full + ' 位'}</span>
      </div>
      <div className="rg-list" role="group" aria-label="目标排名与各方法前三条候选">
        {methods.map(([key, title]) => {
          const rank = row.rank[key]
          return (
            <div key={key} className="rg-rank">
              <strong>{title}</strong>
              <span className={rank && rank <= 3 ? 'ev-passed' : 'ev-review'}>
                {rank === null ? '未召回' : '第 ' + rank + ' 位'}
              </span>
              <ol aria-label={title + '前三候选'}>
                {row.top3[key].map((id) => (
                  <li key={id} className={id === row.target ? 'rg-target' : ''}>
                    {id === row.target && <Check size={12} aria-label="目标口径" />}
                    {name(id)}
                  </li>
                ))}
              </ol>
            </div>
          )
        })}
      </div>
    </div>
  )
}

export default function Retrieval({ experiment }: { experiment: RetrievalExperiment }) {
  const [open, setOpen] = useState(false)
  const [split, setSplit] = useState<Split>('holdout')
  const probe = experiment[split]
  const { previous, full } = probe.methods
  const details = useId()
  return (
    <section className="surface rg-panel" aria-label="独立口径检索">
      <header className="rg-head">
        <div>
          <h2>独立口径检索</h2>
          <p className="ev-caption">
            {split === 'holdout' ? '保留集' : '开发集'} · {probe.total} 题 · 不计入 EX
          </p>
        </div>
        <dl>
          <div>
            <dt>首位命中 · 旧版到新版</dt>
            <dd>
              {fraction(previous.top1)} <ArrowRight size={14} aria-label="提高到" />{' '}
              <strong>{fraction(full.top1)}</strong>
            </dd>
          </div>
          <div>
            <dt>前三召回率</dt>
            <dd>{percent(full.recall_at_3.pct)}</dd>
          </div>
          <div>
            <dt>未进前三</dt>
            <dd className={full.misses.length ? 'rg-warning' : ''}>{full.misses.length} 题</dd>
          </div>
        </dl>
        <button
          type="button"
          className="btn plain"
          aria-expanded={open}
          aria-controls={details}
          onClick={() => {
            setOpen(!open)
            if (open) setSplit('holdout')
          }}
        >
          {open ? '收起明细' : '检索明细'} <ChevronDown size={15} />
        </button>
      </header>
      <div id={details} hidden={!open} className="rg-body">
        {open && (
          <>
            <div className="rg-context">
              <div role="group" aria-label="检索题集" className="ev-switch">
                <button
                  type="button"
                  aria-pressed={split === 'holdout'}
                  onClick={() => setSplit('holdout')}
                >
                  保留集
                </button>
                <button
                  type="button"
                  aria-pressed={split === 'development'}
                  onClick={() => setSplit('development')}
                >
                  开发集
                </button>
              </div>
              <p className="ev-caption">
                {split === 'holdout'
                  ? '保留集在重排规则锁定后首次打开。'
                  : '开发集用于调整重排规则，成绩仅供调试。'}
                仅对 {probe.corpus_size} 份口径文档排序，未使用记忆、规则补齐或 SQL 执行结果。
              </p>
            </div>
            <div className="rg-grid">
              <MethodTable probe={probe} />
              <Candidates key={split} probe={probe} titles={experiment.titles} />
            </div>
            <footer className="ev-caption">
              <span>
                旧版 <code>{experiment.baseline_commit.slice(0, 7)}</code>
              </span>
              <span>
                新版 <code>{experiment.reranker_commit.slice(0, 7)}</code>
              </span>
              <span>
                题集 SHA-256 <code title={probe.sha256}>{probe.sha256.slice(0, 12)}…</code>
              </span>
            </footer>
          </>
        )}
      </div>
    </section>
  )
}
