import { type Ref, useId, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react'
import {
  Area,
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  LabelList,
  Line,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  ArrowDownToLine,
  BarChart3,
  ChartNoAxesCombined,
  ChevronDown,
  Maximize2,
  Table2,
} from 'lucide-react'
import Modal from '../Modal'
import type { ChartConfig, Row, Scalar } from '../domain'
import { displayName, exportCsv, numeric, shortNumber, valueOf } from '../format'
import DataGrid from './DataGrid'
import { timeline } from './timeline'
import { type EvidenceView, PeerChart, Waterfall } from './Reconciliation'

const colors = ['#55E0BA', '#82A8FF', '#FD976F', '#B29AFA', '#F4CB76', '#87D8EB']
const seriesColors: Record<string, string> = {
  净GMV: colors[0],
  实付GMV: colors[1],
  退款金额: colors[2],
}
const getColor = (name: string, idx: number) =>
  /^同期/.test(name)
    ? colors[3]
    : /^上期/.test(name)
      ? colors[4]
      : (seriesColors[name] ?? colors[idx % colors.length])

export function Spark({ values, positive }: { values: (number | null)[]; positive: boolean }) {
  const id = useId().replace(/:/g, '')
  const observed = values.filter((value): value is number => value !== null)
  if (observed.length < 3) return null
  const hi = Math.max(...observed),
    lo = Math.min(...observed)
  const runs: number[][][] = []
  values.forEach((value, i) => {
    if (value === null) return
    if (i === 0 || values[i - 1] === null) runs.push([])
    runs[runs.length - 1].push([
      (i * 85) / (values.length - 1),
      27 - ((value - lo) / (hi - lo || 1)) * 22,
    ])
  })
  const paths = runs.map((points) =>
    points.map((point, i) => (i ? 'L' : 'M') + point.join(' ')).join(' '),
  )
  const path = paths.join(' ')
  const fill = paths
    .map((p, i) => p + 'L' + runs[i][runs[i].length - 1][0] + ' 34H' + runs[i][0][0] + 'Z')
    .join(' ')
  const tone = positive ? '#54dbb4' : '#f78282'
  return (
    <svg className="kpi-spark" viewBox="-1 0 88 34" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={'spark' + id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={tone} stopOpacity=".22" />
          <stop offset="100%" stopColor={tone} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={fill} fill={'url(#spark' + id + ')'} />
      <path
        d={path}
        stroke={tone}
        strokeWidth="1.7"
        strokeLinejoin="round"
        strokeLinecap="round"
        fill="none"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  )
}

function formatX(v: unknown) {
  const value = String(v)
  if (/^\d{4}-\d{2}$/.test(value)) return Number(value.slice(5)) + '月'
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value.slice(5)
  if (value.length > 9) return value.slice(0, 8) + '…'
  return value
}

function ChartTip({
  active,
  payload,
  axis,
  unit,
}: {
  active?: boolean
  payload?: readonly { name?: string | number; value?: unknown; color?: string; payload?: Row }[]
  axis: string
  unit: string
}) {
  if (!active || !payload?.length) return null
  const record = payload[0].payload
  const comparisons = Object.keys(record ?? {}).filter((key) => /^(同比|环比)变化/.test(key))
  return (
    <div className="bi-tooltip">
      <b>
        {String(record?.[axis] ?? '')}
        {comparisons.length === 1 && (record?.['基期'] ? ' 对照 ' + record['基期'] : ' · 无完整基期')}
      </b>
      {payload.map((row, i) => (
        <div key={String(row.name) + i}>
          <i style={{ background: row.color ?? colors[i] }} />
          <span>{displayName(String(row.name))}</span>
          <strong>{valueOf(row.value as Scalar, unit)}</strong>
        </div>
      ))}
      {comparisons.map((comparison) => {
        const delta = record?.[comparison]
        const kind = comparison.slice(0, 2)
        const reference = record?.[kind + '基期']
        if (comparisons.length === 1 && typeof delta !== 'number') return null
        return (
          <div className="bi-tip-comparison" key={comparison}>
            <span>
              {kind}变化{reference ? ' · ' + reference : ''}
            </span>
            <strong>
              {typeof delta === 'number' ? (
                <>
                  {delta > 0 ? '+' : ''}
                  {numeric(delta, 2)}
                  {comparison.includes('百分点') ? ' 个百分点' : '%'}
                </>
              ) : (
                '无有效基期'
              )}
            </strong>
          </div>
        )
      })}
    </div>
  )
}

function Donut({ config, rows }: { config: ChartConfig; rows: Row[] }) {
  const [hover, setHover] = useState<number | null>(null)
  const name = config.series[0]
  const total = rows.reduce((s, r) => s + Number(r[name] ?? 0), 0)
  const current = hover === null ? null : rows[hover]
  return (
    <div className="bi-donut">
      <div className="donut-ring">
        <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={1}>
          <PieChart>
            <Pie
              data={rows}
              dataKey={name}
              nameKey={config.x}
              innerRadius="61%"
              outerRadius="85%"
              stroke="var(--panel)"
              paddingAngle={2}
              startAngle={90}
              endAngle={-270}
              isAnimationActive={false}
              onMouseEnter={(_, index) => setHover(index)}
              onMouseLeave={() => setHover(null)}
            >
              {rows.map((row, i) => (
                <Cell
                  key={String(row[config.x])}
                  fill={colors[i % colors.length]}
                  opacity={hover === null || hover === i ? 1 : 0.4}
                />
              ))}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
        <div className="donut-summary">
          <span>{current ? String(current[config.x]) : '合计'}</span>
          <strong>
            {current
              ? numeric((100 * Number(current[name])) / total, 1) + '%'
              : shortNumber(total) + config.unit}
          </strong>
        </div>
      </div>
      <div className="donut-labels">
        {rows.map((r, i) => (
          <button
            key={i}
            onFocus={() => setHover(i)}
            onBlur={() => setHover(null)}
            onMouseEnter={() => setHover(i)}
            onMouseLeave={() => setHover(null)}
            onClick={() => setHover(hover === i ? null : i)}
            className={hover === i ? 'active' : ''}
          >
            <i style={{ background: colors[i % colors.length] }} />
            <span>{String(r[config.x])}</span>
            <strong>{valueOf(r[name], config.unit)}</strong>
            <em>{numeric((100 * Number(r[name])) / total, 1)}%</em>
          </button>
        ))}
      </div>
    </div>
  )
}

function Plot({ rows, config }: { rows: Row[]; config: ChartConfig }) {
  const gradient = 'chart' + useId().replace(/:/g, '')
  const [hidden, setHidden] = useState<string[]>([])
  if (!rows.length) return <div className="bi-empty">此范围内没有对应记录</div>
  if (config.type === 'table' || !config.series.length) return <DataGrid rows={rows} />
  if (config.type === 'pie') return <Donut rows={rows} config={config} />
  const series = config.series
  const line = config.type === 'line'
  const { points, note } = line ? timeline(rows, config.x) : { points: rows, note: '' }
  // Bars encode magnitude by length. Include the origin even when every
  // observation happens to be positive (or every contribution is negative).
  const values = rows
    .flatMap((r) => series.map((k) => r[k]))
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
  const floor = !line && values.every((v) => v >= 0) ? 0 : 'auto'
  const ceiling = !line && values.some((v) => v < 0) && values.every((v) => v <= 0) ? 0 : 'auto'
  const ranked =
    !line &&
    series.length === 1 &&
    ['商品', 'SKU', '活动', '批次'].includes(config.x) &&
    values.every((v) => v >= 0)
  const buckets = rows.map((r) => String(r[config.x]))
  const shortMonths =
    buckets.length <= 6 &&
    buckets.every((x) => /^\d{4}-\d{2}$/.test(x)) &&
    new Set(buckets.map((x) => x.slice(0, 4))).size === 1
  const years = new Set(rows.map((r) => String(r[config.x]).slice(0, 4)))
  const format = (x: unknown) => {
    const value = String(x)
    const partial = /^(\d{4})-(\d{2})-(\d{2}) 至 \d{4}-\d{2}-(\d{2})$/.exec(value)
    if (partial)
      return (
        (years.size > 1 ? partial[1].slice(2) + '/' : '') +
        partial[2] +
        '/' +
        partial[3] +
        '–' +
        partial[4]
      )
    if (years.size > 1 && /^\d{4}-\d{2}(-\d{2})?$/.test(value))
      return value.slice(2).replaceAll('-', '/')
    return formatX(x)
  }
  return (
    <div className="bi-chart">
      <div className="bi-legend">
        {config.unit && (
          <span>
            <span className="unit-label">单位 · </span>
            {config.unit}
          </span>
        )}
        {series.map((name, i) => (
          <button
            key={name}
            type="button"
            aria-pressed={!hidden.includes(name)}
            title={series.length > 1 ? '显示或隐藏 ' + name : name}
            className={hidden.includes(name) ? 'off' : ''}
            onClick={() =>
              setHidden((prev) =>
                prev.includes(name)
                  ? prev.filter((k) => k !== name)
                  : prev.length + 1 < series.length
                    ? [...prev, name]
                    : prev,
              )
            }
          >
            <i style={{ background: getColor(name, i) }} />
            {displayName(name)}
          </button>
        ))}
      </div>
      <div
        className={ranked ? 'bi-canvas rank-bars' : 'bi-canvas'}
        role="img"
        aria-label={config.title + '，共 ' + rows.length + ' 组数据' + (note ? '。' + note : '')}
      >
        {ranked ? (
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            minHeight={Math.max(155, rows.length * 31 + 24)}
          >
            <ComposedChart
              data={rows}
              layout="vertical"
              margin={{ top: 2, right: 54, bottom: 0, left: -2 }}
            >
              <CartesianGrid horizontal={false} stroke="#2b3440" strokeDasharray="4 5" />
              <XAxis
                type="number"
                domain={[0, 'auto']}
                tickFormatter={shortNumber}
                tickCount={4}
                height={24}
                tick={{ fontSize: 11, fill: '#91a0b3' }}
                axisLine={false}
                tickLine={false}
                tickMargin={8}
              />
              <YAxis
                type="category"
                dataKey={config.x}
                interval={0}
                width={Math.min(120, Math.max(67, ...buckets.map((x) => x.length * 12 + 14)))}
                tick={{ fontSize: 11.5, fill: '#bfccda' }}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip
                isAnimationActive={false}
                cursor={{ fill: '#829dbe0e' }}
                content={({ active, payload }) => (
                  <ChartTip active={active} payload={payload} unit={config.unit} axis={config.x} />
                )}
              />
              <Bar
                dataKey={series[0]}
                fill={getColor(series[0], 0)}
                radius={[0, 4, 4, 0]}
                maxBarSize={21}
                isAnimationActive={false}
              >
                <LabelList
                  dataKey={series[0]}
                  position="right"
                  offset={6}
                  fontSize={10.5}
                  fill="#c8d5df"
                  formatter={(v: unknown) => shortNumber(Number(v))}
                />
              </Bar>
            </ComposedChart>
          </ResponsiveContainer>
        ) : (
          <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={1}>
            <ComposedChart
              data={points}
              margin={{ top: 10, right: 15, left: -3, bottom: 0 }}
              barGap={5}
            >
              <defs>
                <linearGradient x1="0" y1="0" x2="0" y2="1" id={gradient}>
                  <stop offset="0%" stopColor={getColor(series[0], 0)} stopOpacity={0.19} />
                  <stop offset="100%" stopColor={getColor(series[0], 0)} stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid vertical={false} stroke="#2b3440" strokeDasharray="4 5" />
              <XAxis
                dataKey={config.x}
                axisLine={false}
                tickLine={false}
                tick={{ fontSize: 11.5, fill: '#91a0b3' }}
                tickMargin={12}
                height={31}
                tickFormatter={format}
                minTickGap={13}
                interval={shortMonths ? 0 : 'preserveStartEnd'}
                padding={line ? { left: 8, right: 10 } : undefined}
              />
              <YAxis
                width={49}
                axisLine={false}
                tickLine={false}
                tick={{ fontSize: 11.5, fill: '#91a0b3' }}
                tickFormatter={shortNumber}
                tickMargin={7}
                tickCount={5}
                domain={[floor, ceiling]}
              />
              <Tooltip
                cursor={line ? { stroke: '#506174', strokeDasharray: '3 3' } : { fill: '#829dbe0e' }}
                content={({ active, payload }) => (
                  <ChartTip active={active} payload={payload} unit={config.unit} axis={config.x} />
                )}
              />
              {series.map((name, i) => {
                const color = getColor(name, i)
                const common = {
                  dataKey: name,
                  name,
                  hide: hidden.includes(name),
                  isAnimationActive: false,
                }
                if (!line)
                  return (
                    <Bar key={name} {...common} radius={[5, 5, 0, 0]} fill={color} maxBarSize={54} />
                  )
                const props = {
                  ...common,
                  strokeDasharray: /^上期/.test(name)
                    ? '3 4'
                    : /^同期/.test(name)
                      ? '6 4'
                      : undefined,
                  stroke: color,
                  strokeWidth: i ? 2 : 2.8,
                  connectNulls: false,
                  activeDot: { r: 5, fill: color, stroke: '#152027', strokeWidth: 2 },
                  dot:
                    rows.length <= 12 || (note && points.length > rows.length * 1.3)
                      ? { r: 3.5, fill: '#141c23', stroke: color, strokeWidth: 2 }
                      : (false as const),
                }
                return i === 0 ? (
                  <Area
                    key={name}
                    {...props}
                    type="monotone"
                    fill={'url(#' + gradient + ')'}
                    fillOpacity={1}
                  />
                ) : (
                  <Line key={name} {...props} type="monotone" />
                )
              })}
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  )
}

export interface VisualizationHandle {
  focusView: () => void
}

export default function Visualization({
  ref,
  sets,
  selected,
  onSelect,
}: {
  ref: Ref<VisualizationHandle>
  sets: EvidenceView[]
  selected: number
  onSelect: (index: number) => void
}) {
  const item = sets[selected] || sets[0]
  const panel = useRef<HTMLElement>(null)
  const picker = useRef<HTMLSelectElement>(null)
  const [display, setDisplay] = useState<'chart' | 'table'>('chart')
  const [wide, setWide] = useState(false)
  // Keep the selector mounted so a keyboard user can move through multiple views.
  useLayoutEffect(() => setDisplay('chart'), [selected])
  useImperativeHandle(
    ref,
    () => ({
      focusView() {
        const chart = panel.current
        const control = picker.current
        if (!chart || !control) return
        setDisplay('chart')
        control.focus({ preventScroll: true })
        // When zoomed, a chart can exceed the viewport. Keep its controls in view.
        const block = chart.offsetHeight > window.innerHeight ? 'start' : 'nearest'
        chart.scrollIntoView({ block, inline: 'nearest' })
      },
    }),
    [],
  )
  const noChart = item.chart.type === 'table'
  const showTable = display === 'table' || noChart
  const trend = item.title === '逐月拆解' || item.title === '逐日拆解'
  const title = trend
    ? item.chart.series[0] === '支付订单数'
      ? '支付订单数趋势'
      : 'GMV 与退款趋势'
    : displayName(item.chart.title || item.title)
  const gap = item.chart.type === 'line' ? timeline(item.rows, item.chart.x).note : ''
  const partial = trend && item.rows.some((r) => String(r['月份']).includes(' 至 '))
  const tools = (
    <>
      {!noChart && (
        <div className="viz-switch">
          <button
            type="button"
            className={!showTable ? 'current' : ''}
            aria-label="图表视图"
            aria-pressed={!showTable}
            title="图表视图"
            onClick={() => setDisplay('chart')}
          >
            {item.chart.type === 'line' ? <ChartNoAxesCombined size={15} /> : <BarChart3 size={15} />}
          </button>
          <button
            type="button"
            className={showTable ? 'current' : ''}
            aria-label="表格视图"
            aria-pressed={showTable}
            title="表格视图"
            onClick={() => setDisplay('table')}
          >
            <Table2 size={15} />
          </button>
        </div>
      )}
      <button
        className="icon-btn"
        title="下载 CSV"
        aria-label="下载 CSV"
        onClick={() => exportCsv(item.rows, title)}
        disabled={!item.rows.length}
      >
        <ArrowDownToLine size={16} />
      </button>
    </>
  )
  const plot = showTable ? (
    <DataGrid key={item.title} rows={item.rows} />
  ) : item.bridge ? (
    <Waterfall bridge={item.bridge} />
  ) : item.peer ? (
    <PeerChart peer={item.peer} />
  ) : (
    <Plot key={item.title} config={item.chart} rows={item.rows} />
  )
  return (
    <section ref={panel} className="surface visualization" aria-label="数据可视化">
      <div className="viz-head">
        <h2>{title}</h2>
        {sets.length > 1 && (
          <label className="viz-select">
            <select
              ref={picker}
              aria-label="切换分析维度"
              value={selected}
              onChange={(e) => onSelect(+e.target.value)}
            >
              {sets.map((set, i) => (
                <option key={i} value={i}>
                  {set.title}
                </option>
              ))}
            </select>
            <ChevronDown size={12} />
          </label>
        )}
        <div className="viz-tools">
          {tools}
          {/* The original trigger must stay mounted for native dialog focus restoration. */}
          <button
            type="button"
            className="icon-btn"
            title="放大查看"
            aria-label="放大查看"
            aria-haspopup="dialog"
            onClick={() => setWide(true)}
          >
            <Maximize2 size={15} />
          </button>
        </div>
      </div>
      <div className="viz-content">{!wide && plot}</div>
      {gap && !showTable && <div className="viz-caption timeline-break">{gap}</div>}
      {item.insight && (!trend || partial) && <div className="viz-caption">{item.insight}</div>}
      {wide && (
        <Modal title={title} wide onClose={() => setWide(false)}>
          <div className="wide-tools">
            <div className="viz-tools">{tools}</div>
          </div>
          <div className="viz-large">{plot}</div>
          {gap && !showTable && <p>{gap}</p>}
          {item.insight && <p>{item.insight}</p>}
        </Modal>
      )}
    </section>
  )
}
