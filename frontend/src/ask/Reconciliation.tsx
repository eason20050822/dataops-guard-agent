import { useState } from 'react'
import { CheckCheck } from 'lucide-react'
import type { BatchComparison, BatchStats, Drill, NetBridge, Row, Run } from '../domain'
import { numeric } from '../format'
import './reconciliation.css'

export type EvidenceView = Drill & {
  sourceIndex: number
  bridge?: NetBridge
  peer?: BatchComparison
}

const asYuan = (cents: number) => cents / 100
const fullMoney = (cents: number, plus = false) =>
  (cents < 0 ? '−' : plus && cents > 0 ? '+' : '') + '¥' + numeric(asYuan(Math.abs(cents)), 2)
const signed = (value: number) => (value > 0 ? '+' : '') + numeric(value, 2)

function columns(b: NetBridge) {
  const subtotal = b.opening_cents + b.paid_change_cents
  return [
    { name: '上期净额', start: 0, end: b.opening_cents, cents: b.opening_cents, period: b.prior },
    {
      name: '实付变动',
      start: b.opening_cents,
      end: subtotal,
      cents: b.paid_change_cents,
      period: '本期实付 − 上期实付',
    },
    {
      name: '退款影响',
      start: subtotal,
      end: b.closing_cents,
      cents: b.refund_effect_cents,
      period: '上期退款 − 本期退款',
    },
    { name: '本期净额', start: 0, end: b.closing_cents, cents: b.closing_cents, period: b.current },
  ]
}

function bridgeRows(b: NetBridge): Row[] {
  return columns(b).map((v) => ({
    项目: v.name,
    期间或公式: v.period,
    金额影响或余额: asYuan(v.cents),
    阶段净额: asYuan(v.end),
  }))
}

function peerRows(peer: BatchComparison): Row[] {
  return [peer.focus, peer.peer].map((p) => ({
    SKU: peer.sku,
    批次: p.batch,
    支付订单数: p.orders,
    退款单数: p.refunded,
    退款率: p.refund_rate,
    延迟单数: p.delayed,
    履约延迟率: p.delay_rate,
    平均配送天数: p.mean_days,
  }))
}

// A derived view always points back to its actual statement. The number and
// order of SQL executions, and their original rows, do not change.
export function evidenceViews(run: Run): EvidenceView[] {
  const primary: Drill = {
    title: run.drills.length ? '周期对比' : run.analysis.chart.title || '查询结果',
    sql: run.sql,
    rows: run.rows,
    chart: run.analysis.chart,
    insight: '',
  }
  const result: EvidenceView[] = [primary, ...run.drills].map((d, sourceIndex) => ({
    ...d,
    sourceIndex,
  }))
  const bridge = run.analysis.bridge
  if (
    bridge &&
    bridge.opening_cents + bridge.paid_change_cents + bridge.refund_effect_cents ===
      bridge.closing_cents &&
    bridge.change_cents === bridge.closing_cents - bridge.opening_cents
  ) {
    result.push({
      title: '净额拆解',
      bridge,
      sourceIndex: 0,
      sql: run.sql,
      rows: bridgeRows(bridge),
      chart: { type: 'bar', title: '净 GMV 变动', unit: '元', x: '项目', series: ['阶段净额'] },
      insight: '',
    })
  }
  const peer = run.analysis.peer
  const sourceIndex = result.findIndex((d) => d.title === '批次与商品')
  if (peer && sourceIndex > 0) {
    result.push({
      title: '同款对照',
      peer,
      sourceIndex,
      sql: result[sourceIndex].sql,
      rows: peerRows(peer),
      chart: {
        type: 'bar',
        title: peer.sku + ' · 批次差异',
        unit: '%',
        x: '批次',
        series: ['退款率', '履约延迟率'],
      },
      insight: '',
    })
  }
  return result
}

export function Waterfall({ bridge: b }: { bridge: NetBridge }) {
  const [active, setActive] = useState<number | null>(null)
  const bars = columns(b)
  const low = Math.min(0, ...bars.map((v) => v.end))
  const high = Math.max(0, ...bars.map((v) => v.end))
  const y = (value: number) => ((value - low) / (high - low || 1)) * 100 + '%'
  const pct = (value: number) => (Math.abs(value) / (high - low || 1)) * 100 + '%'
  const selected = active === null ? null : bars[active]
  return (
    <div className="cash-bridge" role="group" aria-label="净 GMV 变动瀑布图">
      <div className="cash-head">
        <span>
          净额变化{' '}
          <b className={b.change_cents < 0 ? 'cash-minus' : 'cash-plus'}>
            {fullMoney(b.change_cents, true)}
          </b>
        </span>
        <span>
          <CheckCheck size={14} /> 已对账到分
        </span>
      </div>
      <div className="cash-chart" onMouseLeave={() => setActive(null)}>
        <div className="cash-grid" aria-hidden="true">
          <i style={{ bottom: y(0) }} />
          {[0.25, 0.5, 0.75, 1].map((n) => (
            <i key={n} style={{ bottom: n * 100 + '%' }} />
          ))}
        </div>
        {bars.map((bar, index) => {
          const flow = index === 1 || index === 2
          const tone = flow ? (bar.cents >= 0 ? 'positive' : 'negative') : 'level'
          const label = fullMoney(bar.cents, flow)
          const short =
            (bar.cents < 0 ? '−' : flow && bar.cents > 0 ? '+' : '') +
            (Math.abs(bar.cents) >= 1_000_000
              ? numeric(Math.abs(bar.cents) / 1_000_000, 2) + '万'
              : numeric(Math.abs(bar.cents) / 100, 2))
          return (
            <button
              key={bar.name}
              type="button"
              className={'cash-column ' + tone + (active === index ? ' active' : '')}
              aria-label={bar.name + ' ' + label + '，' + bar.period}
              onMouseEnter={() => setActive(index)}
              onFocus={() => setActive(index)}
              onBlur={() => setActive(null)}
              onClick={() => setActive(index)}
            >
              <span className="cash-height" aria-hidden="true">
                <span
                  className="cash-bar"
                  style={{ bottom: y(Math.min(bar.start, bar.end)), height: pct(bar.cents) }}
                />
                {index < 3 && <i className="cash-connector" style={{ bottom: y(bar.end) }} />}
                <b style={{ bottom: y(Math.max(bar.start, bar.end)) }}>
                  <span className="cash-full">{label}</span>
                  <span className="cash-short">{short}</span>
                </b>
              </span>
              <span className="cash-label">{bar.name}</span>
            </button>
          )
        })}
      </div>
      <div className="cash-detail" aria-live="polite">
        {selected ? (
          <>
            <span>{selected.period}</span>{' '}
            <strong>{fullMoney(selected.cents, active === 1 || active === 2)}</strong>
          </>
        ) : (
          <>
            <span>
              {b.prior} → {b.current}
            </span>
            <span>退款增加会减少净额</span>
          </>
        )}
      </div>
    </div>
  )
}

function PercentBar({ item, metric }: { item: BatchStats; metric: 'refund' | 'delay' }) {
  const value = metric === 'refund' ? item.refund_rate : item.delay_rate
  const count = metric === 'refund' ? item.refunded : item.delayed
  return (
    <div className="peer-factor">
      <div className="peer-mark">
        <span>{item.batch}</span>
        <span>
          {count} / {item.orders} 单
        </span>
        <b>{numeric(value, 2)}%</b>
      </div>
      <div className="peer-track" aria-hidden="true">
        <i style={{ width: value + '%' }} />
      </div>
    </div>
  )
}

export function PeerChart({ peer: p }: { peer: BatchComparison }) {
  return (
    <div className="peer-chart" role="group" aria-label={p.sku + ' 同一季度两个批次对比'}>
      {(['refund', 'delay'] as const).map((metric) => {
        const gap = metric === 'refund' ? p.refund_gap_pp : p.delay_gap_pp
        return (
          <section className="peer-pair" key={metric}>
            <header>
              <b>{metric === 'refund' ? '订单退款率' : '履约延迟率'}</b>
              <span>
                差值 <strong>{signed(gap)}</strong> 个百分点
              </span>
            </header>
            <PercentBar item={p.focus} metric={metric} />
            <PercentBar item={p.peer} metric={metric} />
          </section>
        )
      })}
      <div className="peer-foot">
        差值按 {p.focus.batch} 减 {p.peer.batch} 计算。延迟与退款可发生在同一单。
      </div>
    </div>
  )
}
