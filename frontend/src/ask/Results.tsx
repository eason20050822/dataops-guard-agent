import { useState } from 'react'
import {
  ArrowDownRight,
  ArrowUpRight,
  ArrowRight,
  ArrowUpDown,
  Boxes,
  ChartColumn,
  ChevronRight,
  CircleCheck,
  Coins,
  ListChecks,
  PencilLine,
  Percent,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  ThumbsUp,
  Wallet,
} from 'lucide-react'
import type { Experience, Indicator, Run } from '../domain'
import { displayName, numeric, readError, valueOf } from '../format'
import { source } from '../client'
import Modal from '../Modal'
import Visualization, { Spark } from './Visualization'
import Evidence from './Evidence'

export type FeedbackFn = (
  run: Run,
  kind: Experience['kind'],
  note: string,
  sql?: string,
) => Promise<void>

function MetricTile({ item, run, index }: { item: Indicator; run: Run; index: number }) {
  const data = run.drills.find((d) => d.title === '逐月拆解')?.rows ?? []
  const points = data.map((row) => row[item.label]).filter((v): v is number => typeof v === 'number')
  const Icon = /退款金额/.test(item.label)
    ? RotateCcw
    : /率|%/.test(item.unit + item.label)
      ? Percent
      : /净GMV/.test(item.label)
        ? Wallet
        : /元/.test(item.unit)
          ? Coins
          : ChartColumn
  const delta = item.delta
  const badGrowth = /退款|延迟|配送天数|解决时长|取消/.test(item.label)
  const gain = delta === null || delta === 0 ? undefined : badGrowth ? delta < 0 : delta > 0
  const Direction = delta !== null && delta < 0 ? ArrowDownRight : ArrowUpRight
  const title = displayName(item.label)
  return (
    <article className={'metric-tile metric-' + index} title={item.hint}>
      <header>
        <span className="kpi-label">{title}</span>
        <Icon size={15} />
      </header>
      <div className="kpi-value">{valueOf(item.value, item.unit)}</div>
      <div className="kpi-foot">
        {delta !== null ? (
          <>
            <span className={'kpi-delta ' + (gain === undefined ? '' : gain ? 'good' : 'bad')}>
              {delta !== 0 && <Direction size={13} />}
              {numeric(Math.abs(delta), 2)}
              {item.delta_unit === '个百分点' ? ' 个百分点' : item.delta_unit}
            </span>
            <span className="kpi-ref">{item.hint.includes('同比') ? '同比' : '环比'}</span>
          </>
        ) : (
          <span>{item.hint || '查询范围内'}</span>
        )}
      </div>
      {points.length > 2 && <Spark values={points} positive={gain !== false} />}
    </article>
  )
}

function Summary({ run, choose }: { run: Run; choose: (index: number) => void }) {
  const [show, setShow] = useState(false)
  const [ref, now] = run.rows
  const reason = run.drills.findIndex((d) => d.title === '退款原因')
  const batch = run.drills.findIndex((d) => d.title === '批次与商品')
  const r = run.drills[reason]?.rows[0],
    s = run.drills[batch]?.rows[0]
  const bridge = run.metric_id === 'net_gmv' && run.drills.length > 0 && now && ref
  const paid = bridge ? Number(now['实付GMV']) - Number(ref['实付GMV']) : 0
  const refund = bridge ? Number(now['退款金额']) - Number(ref['退款金额']) : 0
  const showBridge = bridge && paid > 0 && refund > paid && r && s
  const summary = run.analysis
  return (
    <aside className="surface bi-insights">
      <header>
        <h2>
          <Sparkles size={17} />
          分析洞察
        </h2>
        <button
          className="icon-btn"
          title="完整结论与建议"
          aria-label="完整结论与建议"
          onClick={() => setShow(true)}
        >
          <ArrowUpRight size={17} />
        </button>
      </header>
      {showBridge ? (
        <>
          <h3>退款增量超过实付增长</h3>
          <p>
            实付增长 <b>{numeric(paid / 10000)} 万元</b>，同期退款增加{' '}
            <b>{numeric(refund / 10000)} 万元</b>，净 GMV 因此减少{' '}
            <b className="negative">{numeric((refund - paid) / 10000)} 万元</b>。
          </p>
          <div className="evidence-bars">
            {[
              [reason, '退款原因 · ' + String(r['退款原因']), Number(r['退款额占比'])],
              [
                batch,
                '批次 · ' + String(s['SKU']) + ' / ' + String(s['批次']),
                Number(s['退款额占比']),
              ],
            ].map(([id, label, ratio]) => (
              <button key={id} onClick={() => choose(Number(id) + 1)} title="查看对应明细">
                <span>
                  {label}
                  <ChevronRight size={12} />
                  <strong>{numeric(Number(ratio))}%</strong>
                </span>
                <i>
                  <span style={{ width: Math.max(0, Math.min(100, Number(ratio))) + '%' }} />
                </i>
              </button>
            ))}
            <small>各占本期退款金额的比例，两个维度不可相加。</small>
          </div>
        </>
      ) : (
        <>
          <p className="insight-plain">{summary.summary}</p>
          {summary.actions.length > 0 && (
            <div className="next-move">
              <b>建议跟进</b>
              <p>{summary.actions[0]}</p>
            </div>
          )}
        </>
      )}
      <button className="insight-open" onClick={() => setShow(true)}>
        查看分析与行动建议 <ArrowRight size={14} />
      </button>
      {show && (
        <Modal title="分析与行动建议" onClose={() => setShow(false)}>
          <h3>经营结论</h3>
          <p>{summary.summary}</p>
          {summary.actions.length > 0 && (
            <>
              <h3>建议跟进</h3>
              <ol className="recommendations">
                {summary.actions.map((a, i) => (
                  <li key={i}>{a}</li>
                ))}
              </ol>
            </>
          )}
          {summary.caveat && (
            <>
              <h3>解读边界</h3>
              <p>{summary.caveat}</p>
            </>
          )}
        </Modal>
      )}
    </aside>
  )
}

function Review({
  run,
  saved,
  onFeedback,
  notify,
}: {
  run: Run
  saved: boolean
  onFeedback: FeedbackFn
  notify: (message: string) => void
}) {
  const [dialog, setDialog] = useState(false)
  const [note, setNote] = useState('')
  const [sql, setSql] = useState(run.sql)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const canEdit = source === 'live' && !run.drills.length
  const ready = run.status === 'completed'
  async function submit(kind: Experience['kind']) {
    if (pending) return
    setPending(true)
    setError('')
    try {
      await onFeedback(
        run,
        kind,
        kind === 'correction' ? note.trim() : '',
        kind === 'correction' && canEdit ? sql : undefined,
      )
      setDialog(false)
    } catch (e) {
      if (kind === 'like') notify(readError(e))
      else setError(readError(e))
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="bi-review">
      {ready && (
        <button
          type="button"
          className={'btn plain' + (saved ? ' saved' : '')}
          disabled={pending || saved}
          onClick={() => submit('like')}
        >
          {saved ? <CircleCheck size={14} /> : <ThumbsUp size={14} />}
          {saved ? '已存入记忆' : '赞同并记住'}
        </button>
      )}
      <button
        type="button"
        className="btn plain"
        onClick={() => {
          setDialog(true)
          setError('')
        }}
      >
        <PencilLine size={14} />
        纠偏
      </button>
      {dialog && (
        <Modal wide={canEdit} title="纠正口径与查询" onClose={() => setDialog(false)}>
          <p>{run.question}</p>
          {canEdit && (
            <label className="review-input">
              修订只读 SQL
              <textarea
                className="field mono"
                value={sql}
                maxLength={8000}
                onChange={(e) => setSql(e.target.value)}
                aria-label="修订只读 SQL"
                rows={8}
              />
            </label>
          )}
          <label className="review-input">
            口径说明
            <textarea
              className="field"
              rows={3}
              placeholder="补充正确的业务规则或筛选条件"
              aria-label="口径说明"
              value={note}
              maxLength={500}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          <p>
            {source === 'demo'
              ? '静态回放仅在本浏览器存储说明，不会改变已录制的结果。'
              : canEdit
                ? '系统会复核并试运行 SQL，再把通过审查的案例写入本机。仅改说明不会改变查询结果。'
                : '归因查询与下钻必须保持一致。可修订说明，不能单独更换主查询。'}
          </p>
          {error && (
            <p role="alert" className="negative">
              {error}
            </p>
          )}
          <div className="dialog-foot">
            <button className="btn" onClick={() => setDialog(false)}>
              取消
            </button>
            <button
              className="btn primary"
              onClick={() => submit('correction')}
              disabled={pending || (!note.trim() && sql === run.sql) || (canEdit && !sql.trim())}
            >
              {pending ? '验证中…' : '保存纠偏'}
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}

export default function Results({
  run,
  memories,
  onFeedback,
  notify,
  onConfirm,
  confirming,
}: {
  run: Run
  memories: Experience[]
  onFeedback: FeedbackFn
  notify: (message: string) => void
  onConfirm: () => void
  confirming: boolean
}) {
  const initial = run.drills.findIndex((d) => d.title === '逐月拆解')
  const [selected, setSelected] = useState(
    initial >= 0 && run.metric_id === 'net_gmv' ? initial + 1 : 0,
  )
  const saved = memories.some((m) => m.question === run.question)
  const ready = run.status === 'completed'
  const approved = run.status === 'pending'
  const method = run.memories.some((m) => m.used)
    ? '记忆复用'
    : run.mode === 'remote'
      ? run.model
      : source === 'demo'
        ? '回放记录'
        : '本机执行'
  const review = <Review run={run} saved={saved} onFeedback={onFeedback} notify={notify} />
  return (
    <>
      {ready ? (
        <>
          <div className="result-summary">
            <div className="result-title">
              <h2>{run.drills.length ? '归因分析' : '查询结果'}</h2>
              {run.period && <span className="scope-tag">{run.period}</span>}
              <span className="run-details">
                <ShieldCheck size={14} />
                只读通过 <i /> {method} · {run.elapsed_ms.toFixed(1)} ms
              </span>
            </div>
            {review}
          </div>
          {run.analysis.indicators.length > 0 && (
            <div className={'bi-kpis tiles-' + run.analysis.indicators.length}>
              {run.analysis.indicators.map((item, i) => (
                <MetricTile key={item.label + i} item={item} index={i} run={run} />
              ))}
            </div>
          )}
          <div className="result-pair">
            <Visualization run={run} selected={selected} onSelect={setSelected} />
            <Summary run={run} choose={setSelected} />
          </div>
          {run.truncated && <div className="tag">已到 200 行上限，请收窄范围后核对。</div>}
        </>
      ) : (
        <section className={'surface status-card ' + run.status} role="status">
          {approved ? (
            <ListChecks />
          ) : run.status === 'blocked' ? (
            <ShieldCheck />
          ) : run.status === 'empty' ? (
            <Boxes />
          ) : (
            <ArrowUpDown />
          )}
          <div>
            <h2>
              {
                {
                  pending: '待确认查询',
                  blocked: '请求已拦截',
                  error: '本次查询未完成',
                  clarify: '需要补充口径',
                  empty: '没有匹配的记录',
                }[run.status as Exclude<Run['status'], 'completed'>]
              }
            </h2>
            <p>{run.message}</p>
          </div>
          {approved && (
            <button className="btn primary" onClick={onConfirm} disabled={confirming}>
              {confirming ? '执行中…' : '确认执行'}
            </button>
          )}
          {run.status === 'clarify' && source === 'live' && review}
        </section>
      )}
      <Evidence run={run} notify={notify} selected={selected} />
    </>
  )
}
