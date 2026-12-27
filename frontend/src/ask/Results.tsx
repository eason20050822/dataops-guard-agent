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
  Percent,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Wallet,
} from 'lucide-react'
import type { Experience, FeedbackFn, Indicator, Metric, Run } from '../domain'
import { displayName, numeric, valueOf } from '../format'
import { source } from '../client'
import Modal from '../Modal'
import Visualization, { Spark } from './Visualization'
import Evidence from './Evidence'

import Review from './Review'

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
        {points.length > 2 && <Spark values={points} positive={gain !== false} />}
      </div>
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
              <button
                key={id}
                onClick={(event) => {
                  choose(Number(id) + 1)
                  const block = event.currentTarget
                    .closest('.result-pair')
                    ?.querySelector<HTMLElement>('.visualization')
                  if (window.matchMedia('(max-width: 880px)').matches) {
                    requestAnimationFrame(() => block?.scrollIntoView({ block: 'center' }))
                  }
                }}
                title="查看对应明细"
              >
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

export default function Results({
  run,
  memories,
  metrics,
  memoryEnabled,
  onRerun,
  onFeedback,
  notify,
  onConfirm,
  confirming,
}: {
  run: Run
  memories: Experience[]
  metrics: Metric[]
  memoryEnabled: boolean
  onRerun: () => void
  onFeedback: FeedbackFn
  notify: (message: string) => void
  onConfirm: () => void
  confirming: boolean
}) {
  const initial = run.drills.findIndex((d) => d.title === '逐月拆解')
  const [selected, setSelected] = useState(
    initial >= 0 && run.metric_id === 'net_gmv' ? initial + 1 : 0,
  )
  const [justBound, setJustBound] = useState(false)
  const saved = memories.find((m) => m.question === run.question)
  const evidence = <Evidence metrics={metrics} run={run} notify={notify} selected={selected} />
  const ready = run.status === 'completed'
  const approved = run.status === 'pending'
  const method =
    run.model === 'reviewed-term'
      ? '按口径重编译'
      : run.memories.some((m) => m.used)
        ? '已复用 SQL'
        : run.mode === 'remote'
          ? run.model
          : source === 'demo'
            ? '回放记录'
            : '本机执行'
  const review = (
    <Review
      run={run}
      saved={saved}
      metrics={metrics}
      memoryEnabled={memoryEnabled}
      onBound={() => setJustBound(true)}
      onFeedback={onFeedback}
      notify={notify}
    />
  )
  return (
    <>
      {justBound && saved?.term ? (
        <section className="surface status-card term-confirmed" role="status">
          <CircleCheck />
          <div>
            <h2>团队叫法已绑定</h2>
            <p>
              「{saved.term}」将按「
              {metrics.find((m) => m.id === saved.metric_id)?.title ?? saved.metric_id}」统计。
              {memoryEnabled
                ? '现在可以重新问数，或换个时间、地区和分组。'
                : '请先在「运行设置」中开启记忆召回。'}
            </p>
          </div>
          <div className="bi-review">
            <a className="btn plain term-manage" href="#/knowledge?tab=memory">
              管理叫法
            </a>
            {memoryEnabled && (
              <button type="button" className="btn primary" onClick={onRerun}>
                重新问数
                <ArrowRight size={14} />
              </button>
            )}
          </div>
        </section>
      ) : ready ? (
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
      {justBound ? (
        <details className="term-original">
          <summary>查看绑定前的执行轨迹</summary>
          {evidence}
        </details>
      ) : (
        evidence
      )}
    </>
  )
}
