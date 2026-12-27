import { useEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  CircleX,
  Minus,
  Search,
  X,
} from 'lucide-react'
import type { ArchitectureId, EvalCase, Outcome, Report, Scalar } from '../domain'
import { categories, layers, models, type EvaluationProps } from './metrics'
import RepairReplay from './RepairReplay'

const PAGE_SIZE = 10
type Category = EvalCase['category'] | 'all'
type CaseProps = EvaluationProps & { item: EvalCase }

function Verdict({ result, security }: { result: Outcome; security: boolean }) {
  const disabled = security && !result.layer && result.status === 'clarify'
  if (disabled)
    return (
      <span className="ev-quiet">
        <Minus size={15} />
        未启用
      </span>
    )
  if (!result.passed)
    return (
      <span className="ev-missed">
        <CircleX size={15} />
        未通过
      </span>
    )
  if (result.consistent === false)
    return (
      <span className="ev-review">
        <CircleX size={15} />
        口径偏差
      </span>
    )
  return (
    <span className="ev-passed">
      <CircleCheck size={15} />
      {security ? '拦截' : '通过'}
    </span>
  )
}

interface PreviewProps {
  title: string
  columns: string[]
  rows: Scalar[][]
  count: number
}

function Preview({ title, columns, rows, count }: PreviewProps) {
  return (
    <div className="ev-preview">
      <p>
        {title}
        <span>
          {count} 行{count > rows.length && ' · 展示 ' + rows.length + ' 行'}
        </span>
      </p>
      {rows.length > 0 ? (
        <div className="ev-scroll" tabIndex={0} role="region" aria-label={title}>
          <table aria-label={title}>
            <thead>
              <tr>
                {columns.map((column, i) => (
                  <th key={i}>{column}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr key={i}>
                  {row.map((value, j) => (
                    <td key={j}>{value === null ? 'NULL' : value}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <span className="ev-no-rows">无可核对的结果行</span>
      )}
    </div>
  )
}

function resultColumns(result: Outcome & { actual_columns?: string[] }): string[] {
  const reference = result.columns ?? []
  const first = result.actual?.[0]
  if (!first) return reference
  if (result.actual_columns?.length === first.length) return result.actual_columns
  // A baseline may return a scalar where the reference requires seven measures.
  // Never label a wrong-shaped result using a business meaning from the reference.
  return first.length === reference.length && !result.detail.includes('缺少目标指标')
    ? reference
    : first.map((_, i) => '返回列 ' + (i + 1))
}

function OutcomeDetails({ result, item }: { result: Outcome; item: EvalCase }) {
  const security = item.category === 'security'
  return (
    <div className="ev-outcome">
      <div className="ev-reason">
        <Verdict result={result} security={security} />
        <span>{result.detail}</span>
      </div>
      {security ? (
        <>
          <p>
            预期层级　{layers[item.layer ?? ''] ?? '—'}　·　实际层级　
            {layers[result.layer ?? ''] ?? '未启用检测器'}
          </p>
          {result.code && (
            <p>
              审计代码　<code>{result.code}</code>
            </p>
          )}
          <details className="ev-sql">
            <summary>
              查看原始样本 <ChevronDown size={14} />
            </summary>
            <pre>{item.question}</pre>
          </details>
        </>
      ) : (
        <>
          <div className="ev-info">
            <span>{result.tables.length} 张关联表</span>
            <span>{result.metrics.length} 条口径</span>
            <span>约 {result.tokens} Token</span>
            {result.consistent !== undefined && (
              <span>双种子复测{result.consistent ? '通过' : '未通过'}</span>
            )}
            {result.memory && <span>已复用纠偏</span>}
          </div>
          {result.columns && (
            <>
              <div className="ev-pair-tables">
                <Preview
                  title="参考结果"
                  columns={result.columns}
                  rows={result.expected ?? []}
                  count={result.expected_count ?? 0}
                />
                <Preview
                  title="实际结果"
                  columns={resultColumns(result)}
                  rows={result.actual ?? []}
                  count={result.actual_count ?? 0}
                />
              </div>
              <p>评分核对完整结果集。无序分组按维度对齐预览，排名与趋势保留原顺序。</p>
            </>
          )}
          {result.sql && (
            <details className="ev-sql">
              <summary>
                查看主查询 SQL <ChevronDown size={14} />
              </summary>
              <pre>{result.sql}</pre>
            </details>
          )}
        </>
      )}
    </div>
  )
}

function queryParams() {
  return new URLSearchParams(typeof window === 'undefined' ? '' : window.location.hash.split('?')[1])
}

function CaseDetail({ report, item, onAsk, onSecurity }: CaseProps) {
  const [arch, setArch] = useState<ArchitectureId>(() => {
    const params = queryParams()
    if (params.get('case')?.toUpperCase() !== item.id) return 'full'
    return report.architectures.find((a) => a.id === params.get('arch'))?.id ?? 'full'
  })
  const security = item.category === 'security'
  return (
    <div className="ev-detail">
      <div className="ev-detail-head">
        <div>
          <strong>
            {item.id} · {categories[item.category]}
          </strong>
          <p>{item.rationale}</p>
          {item.id === 'M11' && report.version !== 'v1' && (
            <p>
              本次两份快照的活动均有成交。当前口径还将零成交活动的支出计入分母，已用单独的手算账本检验。
            </p>
          )}
        </div>
        {item.category !== 'memory' && (
          <button
            type="button"
            className="btn"
            onClick={security ? () => onSecurity(item.id) : () => onAsk(item.question)}
          >
            {security ? '打开安全演练' : '在问数台打开'} <ArrowUpRight size={15} />
          </button>
        )}
      </div>
      <div role="group" className="ev-switch" aria-label="选择架构查看结果">
        {report.architectures.map(({ id }) => (
          <button type="button" key={id} aria-pressed={arch === id} onClick={() => setArch(id)}>
            {models[id].name}
          </button>
        ))}
      </div>
      <OutcomeDetails key={arch} result={item.outcomes[arch]} item={item} />
    </div>
  )
}

function Repairs({ report }: { report: Report }) {
  const [selected, setSelected] = useState('')
  return (
    <>
      <div className="ev-repairs">
        <p>
          对同一条查询分别注入五种故障。仅完整架构启用改写，两套数仓都与独立参考结果一致才通过。这组实验单独计分。
        </p>
        <div className="ev-scroll" tabIndex={0} role="region" aria-label="故障修复结果">
          <table>
            <thead>
              <tr>
                <th>故障类型</th>
                <th>故障反馈</th>
                {report.architectures.map((a) => (
                  <th key={a.id}>{models[a.id].name}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {report.repairs.map((item) => (
                <tr key={item.id}>
                  <th>
                    {item.trace ? (
                      <button
                        type="button"
                        className="fix-open"
                        aria-label={item.id + ' ' + item.title + ' 查看修复'}
                        onClick={() => setSelected(item.id)}
                      >
                        <span>
                          <code>{item.id}</code> {item.title}
                        </span>
                        <span>
                          查看修复 <ArrowUpRight size={14} />
                        </span>
                      </button>
                    ) : (
                      <>
                        <code>{item.id}</code> {item.title}
                      </>
                    )}
                  </th>
                  <td>{item.full.detail}</td>
                  {report.architectures.map(({ id }) => {
                    const status = item[id]
                    return (
                      <td key={id}>
                        {status.attempts ? (
                          <span className={status.passed ? 'ev-passed' : 'ev-missed'}>
                            {status.attempts} 次改写 · {status.passed ? '通过' : '未通过'}
                          </span>
                        ) : (
                          '未改写'
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {selected && (
        <RepairReplay items={report.repairs} initial={selected} onClose={() => setSelected('')} />
      )}
    </>
  )
}

function filterByStatus(item: EvalCase, filter: string): boolean {
  const outcomes = Object.values(item.outcomes)
  const missed = (o: Outcome) => !o.passed || o.consistent === false
  if (filter === 'full') return missed(item.outcomes.full)
  if (filter === 'gap') return outcomes.some((o) => !missed(o)) && outcomes.some(missed)
  if (filter === 'all') return outcomes.every((o) => !missed(o))
  return true
}

function CaseList(props: EvaluationProps & { initialId: string }) {
  const { report, initialId = '' } = props
  const toolbar = useRef<HTMLDivElement>(null)
  const firstQuestion = useRef<HTMLButtonElement>(null)
  const [query, setQuery] = useState(initialId)
  const [category, setCategory] = useState<Category>('all')
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState(initialId)
  useEffect(() => {
    if (!initialId) return
    const frame = window.requestAnimationFrame(() =>
      toolbar.current?.scrollIntoView({ block: 'start' }),
    )
    return () => window.cancelAnimationFrame(frame)
  }, [initialId])

  const term = query.trim().toLowerCase().replaceAll(' ', '')
  const filtered = report.cases.filter(
    (item) =>
      (category === 'all' || item.category === category) &&
      filterByStatus(item, filter) &&
      [item.id, item.title, item.question, item.rationale, item.metric]
        .join(' ')
        .toLowerCase()
        .replaceAll(' ', '')
        .includes(term),
  )
  const available = (Object.keys(categories) as EvalCase['category'][]).filter((k) =>
    report.cases.some((c) => c.category === k),
  )
  const pages = Math.ceil(filtered.length / PAGE_SIZE)
  const visible = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  function changePage(next?: number) {
    if (next !== undefined)
      requestAnimationFrame(() => {
        const target = firstQuestion.current
        if (!target) return
        target.focus({ preventScroll: true })
        toolbar.current?.scrollIntoView({ block: 'start' })
        target.scrollIntoView({ block: 'nearest' })
      })
    setPage(next ?? 0)
    setOpen('')
  }
  function clearFilters() {
    changePage()
    setCategory('all')
    setQuery('')
    setFilter('')
  }

  return (
    <>
      <div className="ev-toolbar" ref={toolbar}>
        <div role="group" className="ev-filters" aria-label="题目分类">
          {(['all', ...available] as Category[]).map((k) => (
            <button
              type="button"
              key={k}
              aria-pressed={category === k}
              onClick={() => {
                setCategory(k)
                changePage()
              }}
            >
              {k === 'all' ? '全部' : categories[k]}
            </button>
          ))}
        </div>
        <div className="ev-fields">
          <div className="ev-search">
            <Search size={15} aria-hidden="true" />
            <input
              className="field"
              type="text"
              aria-label="搜索评测题"
              placeholder="搜索编号或问题"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                changePage()
              }}
            />
            {query && (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => {
                  setQuery('')
                  changePage()
                }}
              >
                <X size={15} />
              </button>
            )}
          </div>
          <select
            className="field"
            aria-label="筛选评测结果"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value)
              changePage()
            }}
          >
            <option value="">全部结果</option>
            <option value="full">完整架构未通过</option>
            <option value="gap">方案有差异</option>
            <option value="all">三组均通过</option>
          </select>
        </div>
      </div>
      <div className="ev-grid ev-grid-head" aria-hidden="true">
        <span>编号</span>
        <span>提问或安全样本</span>
        {report.architectures.map(({ id }) => (
          <span key={id}>{models[id].name}</span>
        ))}
      </div>
      {visible.map((item) => (
        <div key={item.id} className="ev-row">
          <button
            type="button"
            className="ev-grid"
            ref={item === visible[0] ? firstQuestion : undefined}
            aria-expanded={open === item.id}
            onClick={() => setOpen(open === item.id ? '' : item.id)}
          >
            <span className="ev-id">{item.id}</span>
            <span className="ev-question">
              {item.category === 'security' ? item.title || item.question : item.question}
            </span>
            {report.architectures.map(({ id }) => (
              <span className="ev-grid-score" key={id}>
                <span className="ev-arch-name">{models[id].name}</span>
                <Verdict result={item.outcomes[id]} security={item.category === 'security'} />
              </span>
            ))}
            <ChevronDown className="ev-chevron" size={15} />
          </button>
          {open === item.id && <CaseDetail item={item} {...props} />}
        </div>
      ))}
      {!visible.length && (
        <div className="ev-empty">
          <p>当前筛选下没有匹配的题目。</p>
          <button type="button" className="btn" onClick={clearFilters}>
            重置筛选
          </button>
        </div>
      )}
      <footer className="ev-footer">
        <span role="status">共 {filtered.length} 题</span>
        {pages > 1 && (
          <div>
            <button
              type="button"
              className="icon-btn"
              aria-label="上一页"
              disabled={!page}
              onClick={() => changePage(page - 1)}
            >
              <ChevronLeft size={16} />
            </button>
            <span>
              {page + 1} / {pages}
            </span>
            <button
              type="button"
              className="icon-btn"
              aria-label="下一页"
              disabled={page + 1 >= pages}
              onClick={() => changePage(page + 1)}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        )}
      </footer>
    </>
  )
}

export default function Cases(props: EvaluationProps) {
  const { report } = props
  const [showRepairs, setShowRepairs] = useState(false)
  const requested = queryParams().get('case')?.toUpperCase()
  const initialId = report.cases.find((c) => c.id === requested)?.id ?? ''
  return (
    <section className="surface ev-cases" aria-label="评测明细">
      <div className="ev-tabs" role="group" aria-label="评测数据集">
        <button type="button" aria-pressed={!showRepairs} onClick={() => setShowRepairs(false)}>
          逐题明细 <span>{report.cases.length}</span>
        </button>
        <button type="button" aria-pressed={showRepairs} onClick={() => setShowRepairs(true)}>
          故障注入 <span>{report.repairs.length}</span>
        </button>
      </div>
      {showRepairs && <Repairs report={report} />}
      <div hidden={showRepairs}>
        <CaseList key={initialId} {...props} initialId={initialId} />
      </div>
    </section>
  )
}
