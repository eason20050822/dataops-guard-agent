import type { ConversationTrace } from '../domain'
import './conversation.css'

export type SlotState = Pick<
  ConversationTrace,
  'referenced_entity' | 'slots' | 'inherited_slots' | 'overridden_slots' | 'cleared_slots'
>

export const labels: Record<string, string> = {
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

export default function SlotChips({ trace }: { trace: SlotState }) {
  return (
    <div className="slot-chips">
      {trace.referenced_entity && <span className="entity-reference">{trace.referenced_entity}</span>}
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
  )
}
