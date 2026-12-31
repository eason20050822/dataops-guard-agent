import { useId, useState } from 'react'
import type { KeyboardEvent } from 'react'
import {
  Activity,
  BookOpen,
  Brain,
  Check,
  ChevronDown,
  CircleAlert,
  CircleDashed,
  CircleHelp,
  Clock3,
  Code2,
  Copy,
  Database,
  Fingerprint,
  ListChecks,
  ShieldCheck,
  ShieldX,
  Wrench,
  X,
} from 'lucide-react'
import type { Audit, Experience, Match, Metric, Repair, Run, Stage } from '../domain'
import AuditView from '../contracts/AuditView'
import { useRunAudit } from '../contracts/Workbench'
import './evidence.css'

type Props = { metrics: Metric[]; run: Run; selected: number; notify: (message: string) => void }
type Tab = 'trace' | 'metrics' | 'sql' | 'memory' | 'contract'

const stages = ['意图与权限', '口径与表关联', 'SQL 与安全审查', '执行与自愈', '统计分析与可视化']
const states = {
  ok: { label: '完成', icon: Check },
  blocked: { label: '已拦截', icon: X },
  clarify: { label: '需补充', icon: CircleHelp },
  pending: { label: '待确认', icon: Clock3 },
  error: { label: '未完成', icon: CircleAlert },
  idle: { label: '未执行', icon: CircleDashed },
}
const decisions = {
  allow: '只读通过',
  block: '请求已拦截',
  pending: '待人工确认',
  error: '执行未完成',
  clarify: '待补充口径',
}
const layers = {
  intent: '意图检查',
  sql: 'SQL 审查',
  pii: '个人信息保护',
  database: '数据库执行',
  policy: '业务规则',
  model: '模型适配',
}

function duration(ms: number) {
  return ms.toFixed(2) + ' ms'
}

function Trace({ run, selectTab }: { run: Run; selectTab: (tab: Tab) => void }) {
  const [open, setOpen] = useState(run.stages.length - 1)
  const detailId = useId()
  const stage: Stage | undefined = run.stages[open]
  return (
    <>
      <ol className="proof-track" aria-label="五阶段执行记录">
        {stages.map((title, i) => {
          const entry: Stage | undefined = run.stages[i]
          const status = entry?.status ?? 'idle'
          const { icon: Icon, label } = states[status]
          return (
            <li key={title} className={'proof-state-' + status}>
              <button
                type="button"
                aria-expanded={!!entry && open === i}
                disabled={!entry}
                aria-controls={entry ? detailId : undefined}
                onClick={() => setOpen(open === i ? -1 : i)}
              >
                <span className="proof-mark">
                  <Icon size={14} />
                </span>
                <span className="proof-step-text">
                  <strong>{entry?.label ?? title}</strong>
                  <small>
                    {entry ? (
                      <>
                        <span className="sr-only">{label}，</span>
                        {duration(entry.elapsed_ms)}
                      </>
                    ) : (
                      label
                    )}
                  </small>
                </span>
              </button>
            </li>
          )
        })}
      </ol>
      <div id={detailId} hidden={!stage}>
        {stage && (
          <div className="proof-inspect">
            <div>
              <p>{stage.detail}</p>
              <small>{stage.key}</small>
            </div>
            {open === 1 && run.metrics.length > 0 && (
              <button className="btn plain" onClick={() => selectTab('metrics')}>
                查看口径
              </button>
            )}
            {open === 2 && run.sql && (
              <button className="btn plain" onClick={() => selectTab('sql')}>
                核对 SQL
              </button>
            )}
            {open === 3 && run.repairs.length > 0 && (
              <button className="btn plain" onClick={() => selectTab('sql')}>
                查看修复
              </button>
            )}
            {open === 4 && run.analysis.chart.type && (
              <span className="proof-count">
                {run.rows.length} 行结果 · {run.drills.length} 组下钻
              </span>
            )}
          </div>
        )}
      </div>
    </>
  )
}

function Sources({ tables, label = '关联表' }: { tables: string[]; label?: string }) {
  if (!tables.length) return null
  return (
    <div className="proof-sources">
      <span>
        <Database size={13} />
        {label}
      </span>
      {tables.map((name) => (
        <code key={name}>{name}</code>
      ))}
    </div>
  )
}

function MetricCard({ item }: { item: Match }) {
  return (
    <article className="proof-metric">
      <header>
        <h3>{item.title}</h3>
        <span className="tag">{item.category}</span>
      </header>
      <p>{item.definition}</p>
      <code className="proof-formula">{item.formula}</code>
      <p className="proof-pitfall">
        <CircleAlert size={14} />
        <span>{item.pitfall}</span>
      </p>
      <Sources tables={item.tables} />
      <div className="proof-rank">
        {item.score > 0 ? (
          <>
            <span>
              召回分 <b>{item.score.toFixed(4)}</b>
            </span>
            <span>
              BM25 <b>{item.bm25.toFixed(3)}</b>
            </span>
            <span>
              余弦相似度 <b>{item.cosine.toFixed(3)}</b>
            </span>
            <span>
              RRF <b>{item.rrf.toFixed(4)}</b>
            </span>
            <span>
              别名加分 <b>{item.phrase_bonus.toFixed(4)}</b>
            </span>
            <span>
              对象与单位加分 <b>{item.facet_bonus.toFixed(4)}</b>
            </span>
          </>
        ) : (
          <span>按口径关系补充，未返回排序分</span>
        )}
      </div>
    </article>
  )
}

function Metrics({ run }: { run: Run }) {
  if (!run.metrics.length) return <p className="proof-empty">本次没有绑定业务口径。</p>
  return (
    <>
      <div className="proof-context">
        <span>
          召回分为 RRF、别名和对象与单位三项之和，仅用于排序。BM25 与余弦相似度分别决定两路排名。
        </span>
        {run.full_tokens > 0 && (
          <span>
            上下文估算 <b>{run.prompt_tokens}</b> tokens · 全表参考 <b>{run.full_tokens}</b>
          </span>
        )}
      </div>
      <div className="proof-metrics">
        {run.metrics.map((item) => (
          <MetricCard key={item.id} item={item} />
        ))}
      </div>
    </>
  )
}

// This lexer only changes presentation. Copy always uses the exact server response,
// and JSX treats every token (including quoted values and aliases) as plain text.
const sqlToken =
  /'(?:''|[^'])*'|"(?:""|[^"])*"|\x60[^\x60]*\x60|\[[^\]]*\]|\s+|[\p{L}_][\p{L}\d_]*|\d+(?:\.\d+)?|./gu
const keyword =
  /^(?:WITH|SELECT|FROM|AS|ON|GROUP|ORDER|PARTITION|BY|HAVING|JOIN|LEFT|RIGHT|INNER|OUTER|DESC|ASC|CASE|WHEN|THEN|ELSE|END|DISTINCT|WHERE|IN|IS|OVER|NULL|NOT|AND|OR|BETWEEN|LIMIT|OFFSET|LIKE|EXISTS|FILTER|USING|RANGE|ROWS)$/i
const clause = /^(?:SELECT|FROM|LEFT|RIGHT|INNER|WHERE|GROUP|ORDER|HAVING|LIMIT)$/i

function tokenStyle(word: string, next?: string) {
  if (keyword.test(word)) return 'proof-keyword'
  if (word.startsWith("'")) return 'proof-literal'
  if (/^["\x60\[]/.test(word)) return 'proof-identifier'
  if (/^\d/.test(word)) return 'proof-number'
  if (next === '(' && /^[a-z_]+$/i.test(word)) return 'proof-function'
  return ''
}

function highlighted(sql: string, pretty: boolean) {
  const tokens = sql.match(sqlToken) ?? []
  const scopes = [{ depth: 0, list: false }]
  let depth = 0
  let previous = ''
  let space = ''
  return tokens.map((word, index) => {
    if (!word.trim()) {
      space = pretty ? ' ' : word
      return null
    }
    const next = tokens[index + 1]?.trim() || tokens[index + 2]
    const upper = word.toUpperCase()
    if (word === ')') {
      depth -= 1
      if (scopes.length > 1 && depth < scopes[scopes.length - 1].depth) {
        scopes.pop()
        if (pretty) space = '\n' + '  '.repeat(scopes.length - 1)
      }
    }
    if (previous === '(' && (upper === 'SELECT' || upper === 'WITH')) {
      scopes.push({ depth, list: false })
    }
    const scope = scopes[scopes.length - 1]
    if (pretty && previous && depth === scope.depth) {
      const join = upper === 'JOIN' && !/^(LEFT|RIGHT|INNER|OUTER)$/.test(previous)
      const split = clause.test(word) || join || (upper === 'WITH' && previous === '(')
      const comma = previous === ',' && scope.list
      if (split || comma) space = '\n' + '  '.repeat(scopes.length - 1) + (comma ? '       ' : '')
      if (split && upper !== 'LIMIT') scope.list = upper === 'SELECT'
    }
    if (word === '(') depth += 1
    const prefix = space
    space = ''
    previous = upper
    const style = tokenStyle(word, next)
    return (
      <span key={index}>
        {prefix}
        {style ? <span className={style}>{word}</span> : word}
      </span>
    )
  })
}

function SqlText({ sql, notify }: { sql: string; notify: Props['notify'] }) {
  const [pretty, setPretty] = useState(true)
  const cap = sql.match(/\bLIMIT\s+(\d+)(?:\s+OFFSET\s+\d+)?\s*;?\s*$/i)
  async function copy() {
    try {
      await navigator.clipboard.writeText(sql)
      notify('已复制 SQL 原文。')
    } catch {
      setPretty(false)
      notify('浏览器未允许复制，请手动选择 SQL 原文。')
    }
  }
  return (
    <div className="proof-editor">
      <div className="proof-codebar">
        <span>SQLite</span>
        {cap && <span>LIMIT {cap[1]}</span>}
        <button type="button" onClick={() => setPretty(!pretty)}>
          {pretty ? '查看原文' : '排版显示'}
        </button>
        <button type="button" onClick={copy}>
          <Copy size={13} />
          复制原文
        </button>
      </div>
      <pre tabIndex={0} aria-label="SQL 代码">
        <code>{highlighted(sql, pretty)}</code>
      </pre>
    </div>
  )
}

function Repairs({ items }: { items: Repair[] }) {
  if (!items.length) return null
  return (
    <div className="proof-repairs">
      <h3>
        <Wrench size={15} />
        自愈记录
      </h3>
      {items.map((item) => (
        <div key={item.attempt}>
          <b>第 {item.attempt} 次</b>
          <span>
            {item.reason} · {item.change}
          </span>
          <strong className={item.succeeded ? 'proof-success' : 'proof-failure'}>
            {item.succeeded ? '已修复' : '未解决'}
          </strong>
        </div>
      ))}
    </div>
  )
}

function SqlAudit({ run, selected, notify }: Omit<Props, 'metrics'>) {
  const statements = run.sql
    ? [
        { title: run.drills.length ? '周期对比' : '主查询', sql: run.sql, rows: run.rows },
        ...run.drills,
      ]
    : []
  const [index, setIndex] = useState(statements[selected] ? selected : 0)
  const statement = statements[index]
  const waiting = run.status === 'pending'
  const executed =
    run.audit?.decision === 'allow' && (run.status === 'completed' || run.status === 'empty')
  return (
    <>
      {waiting && (
        <p className="proof-wait">
          <Clock3 size={15} />
          请逐条核对计划。人工确认前不会执行任何查询。
        </p>
      )}
      {!statement && (
        <p className="proof-empty">
          {run.status === 'blocked' ? '请求已被拦截，未显示受保护的 SQL。' : '本次没有可展示的 SQL。'}
        </p>
      )}
      {statement && (
        <>
          <div className="proof-picker">
            <div role="group" aria-label="查询分段">
              {statements.map((s, i) => (
                <button type="button" key={i} aria-pressed={i === index} onClick={() => setIndex(i)}>
                  {s.title}
                </button>
              ))}
            </div>
            {executed && <span className="proof-count">返回 {statement.rows.length} 行</span>}
          </div>
          <SqlText key={index} sql={statement.sql} notify={notify} />
          <Sources tables={run.tables} label="整份计划关联表" />
        </>
      )}
      <Repairs items={run.repairs} />
    </>
  )
}

function Memory({
  items,
  metrics,
  notify,
}: {
  items: Experience[]
  metrics: Metric[]
  notify: Props['notify']
}) {
  return (
    <div className="proof-memories">
      {items.map((m) => (
        <article className="proof-memory" key={m.id}>
          <header>
            <h3>{m.question}</h3>
            <span className={'tag' + (m.used ? ' proof-used' : '')}>
              {m.used ? (m.term ? '按口径重编译' : '已复用 SQL') : '仅作参考'}
            </span>
          </header>
          <p>
            {m.kind === 'correction' ? '人工纠偏' : '点赞保留'} · 召回分 {m.score.toFixed(4)}
          </p>
          {m.term && (
            <p className="term-evidence">
              <b>
                {m.term} → {metrics.find((metric) => metric.id === m.metric_id)?.title ?? m.metric_id}
              </b>
              {m.used && '。按本次问题的时间、地区和分组生成查询，实际 SQL 见「SQL 审计」。'}
            </p>
          )}
          {m.note && <p>{m.note}</p>}
          <details>
            <summary>
              <ChevronDown size={14} />
              {m.term ? '查看绑定时的示例 SQL' : '查看记忆 SQL'}
            </summary>
            <SqlText sql={m.sql} notify={notify} />
          </details>
        </article>
      ))}
    </div>
  )
}

function AuditRecord({ audit }: { audit: Audit }) {
  return (
    <details className="proof-record">
      <summary>
        <Fingerprint size={15} />
        审计记录
        <code>{audit.fingerprint}</code>
        <span>{layers[audit.layer]}</span>
        <ChevronDown size={14} />
      </summary>
      <div className="proof-audit-detail">
        <p>{audit.message}</p>
        <dl>
          <div>
            <dt>决策代码</dt>
            <dd>{audit.code}</dd>
          </div>
          <div>
            <dt>记录时间</dt>
            <dd>
              <time dateTime={audit.created_at}>
                {new Date(audit.created_at).toLocaleString('zh-CN', { hour12: false })}
              </time>
            </dd>
          </div>
          <div>
            <dt>审计 ID</dt>
            <dd>{audit.id}</dd>
          </div>
          <div>
            <dt>请求 ID</dt>
            <dd>{audit.run_id}</dd>
          </div>
        </dl>
      </div>
    </details>
  )
}

function EvidencePanel({ run, metrics, selected, notify }: Props) {
  const id = useId()
  const [tab, setTab] = useState<Tab>(run.status === 'pending' ? 'sql' : 'trace')
  const inspection = useRunAudit(run)
  const tabs = [
    { key: 'trace', text: '执行轨迹', icon: Activity, count: null },
    { key: 'metrics', text: '业务口径', icon: BookOpen, count: run.metrics.length },
    { key: 'sql', text: 'SQL 审计', icon: Code2, count: run.sql ? 1 + run.drills.length : 0 },
    { key: 'contract', text: '语义契约', icon: ListChecks, count: inspection?.attempts.length ?? 0 },
    { key: 'memory', text: '召回记忆', icon: Brain, count: run.memories.length },
  ] as const
  const visible = tabs.filter(
    (item) => (item.key !== 'memory' || item.count > 0) && (item.key !== 'contract' || inspection),
  )
  const decision = run.audit?.decision
  const Badge =
    decision === 'allow'
      ? ShieldCheck
      : decision === 'block'
        ? ShieldX
        : decision === 'pending'
          ? Clock3
          : CircleAlert

  function activate(next: Tab) {
    setTab(next)
    document.getElementById(id + '-' + next)?.focus({ preventScroll: true })
  }
  function navigate(event: KeyboardEvent<HTMLButtonElement>, current: number) {
    const last = visible.length - 1
    const target = {
      ArrowLeft: current === 0 ? last : current - 1,
      ArrowRight: current === last ? 0 : current + 1,
      Home: 0,
      End: last,
    }[event.key]
    if (target !== undefined) {
      event.preventDefault()
      activate(visible[target].key)
      document
        .getElementById(id + '-' + visible[target].key)
        ?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
  }

  return (
    <section className="surface proof-panel" aria-label="分析依据与审计">
      <header className="proof-header">
        <div className="proof-tabs" role="tablist" aria-label="分析依据">
          {visible.map(({ key, text, icon: Icon, count }, index) => (
            <button
              type="button"
              key={key}
              role="tab"
              id={id + '-' + key}
              aria-label={text}
              aria-selected={tab === key}
              aria-controls={id + '-body'}
              tabIndex={tab === key ? 0 : -1}
              onClick={() => setTab(key)}
              onKeyDown={(event) => navigate(event, index)}
            >
              <Icon size={15} />
              {text}
              {count !== null && <span>{count}</span>}
            </button>
          ))}
        </div>
        <div className="proof-meta">
          {decision && (
            <span className={'proof-badge proof-' + decision}>
              <Badge size={15} />
              {decisions[decision]}
            </span>
          )}
          <span className="proof-duration">
            <Clock3 size={13} />
            {duration(run.elapsed_ms)}
          </span>
        </div>
      </header>
      <div className="proof-body" role="tabpanel" id={id + '-body'} aria-labelledby={id + '-' + tab}>
        {tab === 'trace' && <Trace run={run} selectTab={activate} />}
        {tab === 'metrics' && <Metrics run={run} />}
        {tab === 'sql' && <SqlAudit key={selected} run={run} selected={selected} notify={notify} />}
        {tab === 'contract' && inspection && <AuditView {...inspection} />}
        {tab === 'memory' && <Memory items={run.memories} metrics={metrics} notify={notify} />}
      </div>
      {run.audit && <AuditRecord audit={run.audit} />}
    </section>
  )
}

export default function Evidence(props: Props) {
  return <EvidencePanel key={props.run.id + props.run.status} {...props} />
}
