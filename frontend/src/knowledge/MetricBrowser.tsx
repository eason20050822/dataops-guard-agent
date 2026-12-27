import { useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import {
  ArrowUpRight,
  BookOpenText,
  Check,
  ChevronRight,
  CircleAlert,
  Copy,
  Database,
  SearchX,
} from 'lucide-react'
import type { Example, Metric, Source, TableMeta } from '../domain'
import { filterMetrics } from './filter'
import { SearchBox } from './SearchBox'

interface Props {
  metrics: Metric[]
  tables: TableMeta[]
  source: Source
  replays: Example[]
  onAsk: (question: string) => void
  onInspect: (name: string) => void
}

function Formula({ text }: { text: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'manual'>('idle')
  const code = useRef<HTMLElement>(null)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setState('copied')
    } catch {
      const selection = window.getSelection()
      if (selection && code.current) {
        const range = document.createRange()
        range.selectNodeContents(code.current)
        selection.removeAllRanges()
        selection.addRange(range)
      }
      setState('manual')
    }
  }
  return (
    <div className="kn-formula">
      <div className="kn-line">
        <h3>计算规则</h3>
        <button type="button" className="kn-subtle" onClick={copy} aria-live="polite">
          {state === 'copied' ? <Check size={14} /> : <Copy size={14} />}
          {state === 'copied' ? '已复制' : state === 'manual' ? '请手动复制' : '复制公式'}
        </button>
      </div>
      <code ref={code}>{text}</code>
    </div>
  )
}

function MetricDetail({
  metric,
  tables,
  source,
  replays,
  onAsk,
  onInspect,
}: Omit<Props, 'metrics'> & { metric: Metric }) {
  const [expanded, setExpanded] = useState(false)
  const replay = replays.find(
    (item) => item.run.status === 'completed' && item.run.metric_id === metric.id,
  )
  // Glossary rules without executable measures are still searchable and inspectable.
  const supportsLive = metric.category !== '分析规则' && metric.id !== 'order_frequency'
  const ask = replay?.question ?? (source === 'live' && supportsLive ? '2025 年' + metric.title : '')
  const preview = 4

  return (
    <article className="kn-detail surface" aria-label="口径详情">
      <header className="kn-line kn-detail-heading">
        <div>
          <h2>{metric.title}</h2>
          <code>{metric.id}</code>
        </div>
        <span className="kn-badge">{metric.category}</span>
      </header>
      <p className="kn-definition">{metric.definition}</p>
      <Formula text={metric.formula} />
      <div className="kn-note">
        <CircleAlert size={16} aria-hidden />
        <div>
          <h3>易错点</h3>
          <p>{metric.pitfall}</p>
        </div>
      </div>
      <section className="kn-related">
        <h3>关联数据表</h3>
        <div className="kn-wrap">
          {metric.tables.map((name) => {
            const target = tables.find((t) => t.name === name)
            return target ? (
              <button
                className="kn-chip"
                type="button"
                key={name}
                onClick={() => onInspect(name)}
                title={target.grain}
                aria-label={'查看' + target.label + '表 ' + name}
              >
                <Database size={13} aria-hidden />
                {name}
                <ChevronRight size={13} aria-hidden />
              </button>
            ) : (
              <code className="kn-chip" key={name}>
                {name}
              </code>
            )
          })}
        </div>
      </section>
      {metric.aliases.length > 0 && (
        <section className="kn-aliases">
          <h3>常见别名</h3>
          <p>
            {(expanded ? metric.aliases : metric.aliases.slice(0, preview)).join('、')}
            {metric.aliases.length > preview && (
              <button
                type="button"
                aria-expanded={expanded}
                className="kn-link"
                onClick={() => setExpanded(!expanded)}
              >
                {expanded ? '收起' : '全部 ' + metric.aliases.length + ' 个'}
              </button>
            )}
          </p>
        </section>
      )}
      {ask && (
        <button type="button" className="kn-prompt" onClick={() => onAsk(ask)}>
          <span>{source === 'demo' ? '回放示例' : '用此口径问数'}</span>
          <strong>{ask}</strong>
          <ArrowUpRight size={17} aria-hidden />
        </button>
      )}
    </article>
  )
}

export function MetricBrowser({ metrics, ...detail }: Props) {
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [id, setId] = useState('')
  const list = useRef<HTMLDivElement>(null)
  const categories = [...new Set(metrics.map((item) => item.category))]
  const filtered = useMemo(() => filterMetrics(metrics, query, category), [metrics, query, category])
  const active = filtered.find((item) => item.id === id) ?? filtered[0]

  // A single tab stop keeps the definition reachable in a long catalog.
  function move(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const positions: Record<string, number> = {
      ArrowUp: Math.max(0, index - 1),
      ArrowDown: Math.min(filtered.length - 1, index + 1),
      Home: 0,
      End: filtered.length - 1,
    }
    const next = positions[event.key]
    if (next === undefined) return
    event.preventDefault()
    setId(filtered[next].id)
    list.current?.querySelectorAll('button')[next]?.focus()
  }

  function filter(input: string, group: string) {
    setQuery(input)
    setCategory(group)
    setId('')
    if (list.current) list.current.scrollTop = 0
  }

  return (
    <div className="kn-metrics">
      <div className="kn-toolbar">
        <SearchBox
          value={query}
          onChange={(value) => filter(value, category)}
          label="搜索指标、别名、字段或表名"
        />
        <select
          className="field"
          aria-label="筛选口径分类"
          value={category}
          onChange={(event) => filter(query, event.target.value)}
        >
          <option value="">全部分类</option>
          {categories.map((label) => (
            <option value={label} key={label}>
              {label}
            </option>
          ))}
        </select>
        <span role="status">{filtered.length} 条口径</span>
      </div>

      {!active ? (
        <div className="kn-empty surface">
          <SearchX size={26} aria-hidden />
          <h2>{metrics.length ? '没有符合条件的口径' : '暂无口径数据'}</h2>
          {metrics.length > 0 && (
            <button type="button" className="btn" onClick={() => filter('', '')}>
              清除筛选
            </button>
          )}
        </div>
      ) : (
        <div className="kn-split">
          <div className="kn-index surface">
            <header className="kn-line">
              <h2>
                <BookOpenText size={16} aria-hidden />
                指标目录
              </h2>
              <span>
                {filtered.length > 3 && <small className="kn-hint">滚动查看</small>}{' '}
                {filtered.findIndex((item) => item.id === active.id) + 1} / {filtered.length}
              </span>
            </header>
            <div className="kn-index-scroll" ref={list} role="group" aria-label="指标目录">
              {filtered.map((item, index) => (
                <button
                  type="button"
                  key={item.id}
                  aria-pressed={active.id === item.id}
                  tabIndex={active.id === item.id ? 0 : -1}
                  onKeyDown={(event) => move(event, index)}
                  onClick={() => setId(item.id)}
                  aria-label={item.title}
                >
                  <span>
                    {item.title}
                    <code>{item.id}</code>
                  </span>
                  <ChevronRight size={16} aria-hidden />
                </button>
              ))}
            </div>
          </div>
          <MetricDetail key={active.id} metric={active} {...detail} />
        </div>
      )}
    </div>
  )
}
