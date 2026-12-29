import {
  ChevronLeft,
  ChevronRight,
  History,
  MessagesSquare,
  Plus,
  ShieldCheck,
  X,
} from 'lucide-react'
import type { Dialogue, Run } from '../domain'
import './conversation.css'

const labels: Record<string, string> = {
  period: '时间',
  region: '区域',
  channel: '渠道',
  metric: '指标',
  dimension: '分组',
  entity: '对象',
  category: '品类',
  sku: 'SKU',
  batch: '批次',
  cohort: '客群',
  day_class: '星期',
  bound: '门槛',
  reason: '退款原因',
  ticket_type: '工单类型',
  refund_kind: '退款类型',
  date_basis: '日期口径',
  comparison: '对照期',
  population: '样本',
  rank: '排名',
  exclusive: '范围',
  series: '系列',
}

export type Playback = { group: Dialogue; index: number }

type Turn = Pick<Run, 'id' | 'question' | 'status' | 'conversation'>

function Trace({ turn, recorded = false }: { turn: Turn; recorded?: boolean }) {
  const trace = turn.conversation
  if (!trace) return null
  const blocked = turn.status === 'blocked'
  const status = trace.stale
    ? '另有新结果，本轮未写入'
    : blocked
      ? '已拦截，保留原上下文'
      : trace.committed
        ? '已更新'
        : turn.status === 'pending'
          ? '确认后更新'
          : '上下文未更新'
  return (
    <div className={'turn-trace' + (blocked ? ' denied' : '')} aria-label="上下文改写">
      <div className="turn-source">
        {blocked && <ShieldCheck size={15} />}
        <span>{recorded ? '录制轮次 · 上下文改写' : turn.question}</span>
        <small>
          {status} · v{trace.revision}
        </small>
      </div>
      {!blocked && (
        <div className="resolved">
          <span>{trace.inherited_slots.length ? '改写后' : '独立问题'}</span>
          <strong>{trace.resolved_question}</strong>
        </div>
      )}
      {!blocked && Object.keys(trace.slots).length > 0 && (
        <div className="slot-chips">
          {trace.referenced_entity && (
            <span className="entity-reference">{trace.referenced_entity}</span>
          )}
          {Object.entries(trace.slots).map(([key, value]) => {
            const inherited = trace.inherited_slots.includes(key)
            const changed = trace.overridden_slots.includes(key)
            return (
              <span key={key} className={inherited ? 'carry' : changed ? 'changed' : ''}>
                <i>
                  {inherited ? '继承' : changed ? '覆盖' : '确定'}
                  {labels[key] ?? key}
                </i>
                {value}
              </span>
            )
          })}
          {trace.cleared_slots.map((key) => (
            <span key={key}>移除{labels[key] ?? key}</span>
          ))}
        </div>
      )}
    </div>
  )
}

export default function Conversation({
  groups,
  playback,
  live,
  busy,
  current,
  history,
  select,
  reset,
}: {
  groups: Dialogue[]
  playback?: Playback
  live: boolean
  busy: boolean
  current?: Run
  history: Turn[]
  select: (next?: Playback) => void
  reset: () => void
}) {
  const turn = playback?.group.turns[playback.index]
  const earlier = history.filter((item) => item.id !== current?.id)
  return (
    <section className="conversation" aria-label="多轮追问">
      <div className="conversation-actions">
        <b>
          <MessagesSquare size={15} /> 多轮回放
        </b>
        {groups.map((group) => (
          <button
            key={group.id}
            aria-pressed={playback?.group.id === group.id}
            disabled={busy}
            onClick={() => select({ group, index: 0 })}
          >
            {group.title}
            <small>{group.turns.length} 轮</small>
          </button>
        ))}
        {live && (
          <button className="new-session" onClick={reset} disabled={busy}>
            <Plus size={15} />
            新会话
          </button>
        )}
      </div>
      {playback && turn ? (
        <div className="conversation-body">
          <div className="turn-picker" role="group" aria-label="回放轮次">
            <span>录制回放{live ? ' · 与本机会话隔离' : ''}</span>
            <button
              aria-label="上一轮"
              disabled={!playback.index}
              onClick={() => select({ ...playback, index: playback.index - 1 })}
            >
              <ChevronLeft size={15} />
            </button>
            {playback.group.turns.map((item, index) => (
              <button
                key={item.id}
                aria-label={`第 ${index + 1} 轮　${item.question}`}
                title={item.question}
                aria-pressed={index === playback.index}
                className={item.run.status === 'blocked' ? 'denied' : ''}
                onClick={() => select({ ...playback, index })}
              >
                {index + 1}
              </button>
            ))}
            <button
              aria-label="下一轮"
              disabled={playback.index + 1 === playback.group.turns.length}
              onClick={() => select({ ...playback, index: playback.index + 1 })}
            >
              <ChevronRight size={15} />
            </button>
            <button className="close-playback" aria-label="退出回放" onClick={() => select()}>
              <X size={14} />
              退出回放
            </button>
          </div>
          <div aria-live="polite">
            <Trace turn={turn.run} recorded />
          </div>
        </div>
      ) : live && current?.conversation && !busy ? (
        <div className="conversation-body">
          <Trace turn={current} />
          {earlier.length > 0 && (
            <details className="turn-history">
              <summary>
                <History size={14} /> 查看前 {earlier.length} 轮改写
              </summary>
              {earlier.map((item) => (
                <Trace key={item.id} turn={item} />
              ))}
            </details>
          )}
        </div>
      ) : null}
    </section>
  )
}
