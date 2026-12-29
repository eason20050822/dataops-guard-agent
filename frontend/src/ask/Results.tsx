import { type Ref, useMemo, useRef, useState } from 'react'
import {
  ArrowDownRight,
  ArrowUpRight,
  ArrowRight,
  ArrowUpDown,
  Boxes,
  ChartColumn,
  ChartNoAxesCombined,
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
import type { BatchComparison, Experience, FeedbackFn, Indicator, Metric, Run } from '../domain'
import { displayName, numeric, valueOf } from '../format'
import { source } from '../client'
import Modal from '../Modal'
import Visualization, { Spark, type VisualizationHandle } from './Visualization'
import Evidence from './Evidence'
import { evidenceViews, type EvidenceView } from './Reconciliation'

import Review from './Review'
import { timeline } from './timeline'

function MetricTile({ item, run, index }: { item: Indicator; run: Run; index: number }) {
  const trend = run.drills.find((d) => d.title === '逐月拆解' || d.title === '逐日拆解')
  const data = trend ? timeline(trend.rows, trend.chart.x).points : []
  const points = data.map((row) => {
    const v = row[item.label]
    return typeof v === 'number' ? v : null
  })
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
            <span className="kpi-ref">
              {item.hint.match(/^(同比|环比|较上月同期|较基期)/)?.[0] ?? '环比'}
            </span>
          </>
        ) : (
          <span>{item.hint || '查询范围内'}</span>
        )}
        {points.length > 2 && <Spark values={points} positive={gain !== false} />}
      </div>
    </article>
  )
}

function BusinessText({ value }: { value: string }) {
  const segments = displayName(value)
    .replace(/） 的/g, '）的')
    .split(/(\d{4}-\d{2}(?:-\d{2})?|\d{4} Q[1-4]|[+-]?[\d,]+\.\d{2}(?:%| (?:元|个百分点|天|小时))?)/g)
  return (
    <>
      {segments.map((part, i) =>
        i % 2 ? (
          <span className="date-unit" key={i}>
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </>
  )
}

function PeerDetails({ peer, open }: { peer: BatchComparison; open: () => void }) {
  return (
    <div className="peer-dialog">
      <h4>
        {peer.sku} 同款批次对照
        <button className="peer-link" type="button" onClick={open}>
          查看对照图 <ArrowRight size={13} />
        </button>
      </h4>
      <table className="peer-table" aria-label="同款同季订单对照">
        <thead>
          <tr>
            <th>批次</th>
            <th>支付单</th>
            <th>延迟单</th>
            <th>退款单</th>
            <th>平均配送</th>
          </tr>
        </thead>
        <tbody>
          {[peer.focus, peer.peer].map((item) => (
            <tr key={item.batch}>
              <td>{item.batch}</td>
              <td>{item.orders}</td>
              <td>{item.delayed}</td>
              <td>{item.refunded}</td>
              <td>{numeric(item.mean_days, 2)} 天</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="peer-disclaimer">
        同一季度内，按退款分摊额选取首位批次，与该 SKU
        其他批次中订单最多的一组对照。两组样本量不同，发货条件也可能有差异。
      </p>
    </div>
  )
}

function Summary({
  run,
  views,
  choose,
}: {
  run: Run
  views: EvidenceView[]
  choose: (index: number) => void
}) {
  const [show, setShow] = useState(false)
  const bridgeIndex = views.findIndex((v) => v.bridge)
  const peerIndex = views.findIndex((v) => v.peer)
  function openView(index: number) {
    setShow(false)
    choose(index)
  }
  const reason = run.drills.findIndex((d) => d.title === '退款原因')
  const batch = run.drills.findIndex((d) => d.title === '批次与商品')
  const r = run.drills[reason]?.rows[0],
    s = run.drills[batch]?.rows[0]
  const bridge = views[bridgeIndex]?.bridge
  const paid = bridge ? bridge.paid_change_cents / 100 : 0
  const refund = bridge ? -bridge.refund_effect_cents / 100 : 0
  const showBridge =
    run.metric_id === 'net_gmv' &&
    bridge &&
    paid > 0 &&
    refund > paid &&
    r &&
    s &&
    !run.analysis.premise_note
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
              <button key={id} onClick={() => openView(Number(id) + 1)} title="查看对应明细">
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
          {summary.premise_note && (
            <h3 className="premise-note">{displayName(summary.premise_note)}</h3>
          )}
          <p className="insight-plain">
            <BusinessText value={summary.summary} />
          </p>
          {summary.actions.length > 0 && (
            <div className="next-move">
              <b>建议跟进</b>
              <p>{summary.actions[0]}</p>
            </div>
          )}
        </>
      )}
      <div className="insight-links">
        <button className="insight-open" onClick={() => setShow(true)}>
          查看分析与行动建议 <ArrowRight size={14} />
        </button>
        {bridge && (
          <button className="bridge-link" type="button" onClick={() => openView(bridgeIndex)}>
            <ChartNoAxesCombined size={14} />
            净额拆解
          </button>
        )}
      </div>
      {show && (
        <Modal title="分析与行动建议" onClose={() => setShow(false)}>
          <h3>经营结论</h3>
          {summary.premise_note && (
            <p className="premise-note">{displayName(summary.premise_note)}</p>
          )}
          <p>
            <BusinessText value={summary.summary} />
          </p>
          {summary.peer && peerIndex >= 0 && (
            <PeerDetails peer={summary.peer} open={() => openView(peerIndex)} />
          )}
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
  onChoose,
  resultHeading,
  onFeedback,
  notify,
  onConfirm,
  confirming,
  recorded = false,
}: {
  run: Run
  memories: Experience[]
  metrics: Metric[]
  memoryEnabled: boolean
  onRerun: () => void
  onChoose: (question: string) => void
  resultHeading: Ref<HTMLHeadingElement>
  onFeedback: FeedbackFn
  notify: (message: string) => void
  onConfirm: () => void
  confirming: boolean
  recorded?: boolean
}) {
  const initial = run.drills.findIndex((d) => d.title === '逐月拆解' || d.title === '逐日拆解')
  const [selected, setSelected] = useState(
    initial >= 0 && run.metric_id === 'net_gmv' ? initial + 1 : 0,
  )
  const visualization = useRef<VisualizationHandle>(null)
  function inspect(index: number) {
    setSelected(index)
    // The closing dialog restores its trigger first. Then focus the requested view.
    requestAnimationFrame(() => visualization.current?.focusView())
  }
  const [justBound, setJustBound] = useState(false)
  const saved = memories.find(
    (m) => m.question === (run.conversation?.resolved_question ?? run.question),
  )
  const views = useMemo(() => evidenceViews(run), [run])
  const sqlIndex = views[selected]?.sourceIndex ?? 0
  const evidence = <Evidence metrics={metrics} run={run} notify={notify} selected={sqlIndex} />
  const ready = run.status === 'completed'
  const approved = run.status === 'pending'
  const method = run.memories.some((m) => m.used && m.term)
    ? '按口径重编译'
    : run.memories.some((m) => m.used)
      ? '已复用 SQL'
      : run.mode === 'remote'
        ? run.model
        : recorded || source === 'demo'
          ? '回放记录'
          : '本机执行'
  const review =
    recorded || run.conversation?.compare_tests ? null : (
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
              <h2 tabIndex={-1} ref={resultHeading}>
                {run.drills.length ? '归因分析' : '查询结果'}
              </h2>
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
            <Visualization
              ref={visualization}
              sets={views}
              selected={selected}
              onSelect={setSelected}
            />
            <Summary run={run} views={views} choose={inspect} />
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
            <h2 tabIndex={-1} ref={resultHeading}>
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
          {run.status === 'clarify' &&
            source === 'live' &&
            run.audit?.code !== 'scope_choice' &&
            !run.alternatives?.length &&
            review}
          {run.status === 'clarify' && run.alternatives?.length ? (
            <div role="group" aria-label="选择业务口径" className="scope-options">
              {run.alternatives.map((variant) => (
                <button
                  key={variant.question}
                  type="button"
                  onClick={() => onChoose(variant.question)}
                >
                  <strong>
                    {variant.label} <ChevronRight size={15} />
                  </strong>
                  <span>{variant.question}</span>
                </button>
              ))}
              <small>
                {source === 'live'
                  ? '选择后按当前运行设置重新问数，保留原问题的时间和地区。'
                  : '选择后可查看该口径在演示数仓中的实跑记录。'}
              </small>
            </div>
          ) : null}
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
