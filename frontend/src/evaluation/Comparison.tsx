import { useState } from 'react'
import { ArrowRight, ChevronDown } from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { Architecture, Rate, Report } from '../domain'
import { delta, fraction, measures, models, percent } from './metrics'
import MemoryReplay from './MemoryReplay'

type Summary = Pick<Architecture, (typeof measures)[number]['key']>
type Series = { name: string; color: string; rates: Summary }
const ticks = { fontSize: 11, fill: 'var(--muted)' }

function MetricChart({ data }: { data: Series[] }) {
  const points = measures.map(({ key, short }) => ({
    measure: short,
    ...Object.fromEntries(data.map(({ rates }, i) => ['score' + i, rates[key].pct])),
  }))
  return (
    <>
      <div className="ev-legend" role="group" aria-label="对比图例">
        {data.map(({ color, name }) => (
          <span key={name}>
            <i style={{ background: color }} />
            {name}
          </span>
        ))}
      </div>
      <div className="ev-plot">
        <ResponsiveContainer width="100%" height={203} initialDimension={{ width: 240, height: 203 }}>
          <BarChart
            data={points}
            margin={{ top: 8, right: 2, left: 0, bottom: 0 }}
            barGap={3}
            barCategoryGap="16%"
          >
            <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
            <XAxis
              dataKey="measure"
              tick={ticks}
              tickLine={false}
              axisLine={{ stroke: 'var(--line)' }}
              interval={0}
              tickMargin={9}
              height={30}
            />
            <YAxis
              width={38}
              domain={[0, 100]}
              ticks={[0, 25, 50, 75, 100]}
              tickFormatter={percent}
              tick={ticks}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              isAnimationActive={false}
              cursor={{ fill: '#fff', fillOpacity: 0.035 }}
              content={({ active, label }) => {
                const measure = measures.find((m) => m.short === label)
                if (!active || !measure) return null
                return (
                  <div className="ev-tooltip">
                    <strong>{measure.label}</strong>
                    {data.map(({ color, name, rates }) => (
                      <div key={name}>
                        <i style={{ background: color }} />
                        {name}
                        <b>{percent(rates[measure.key].pct)}</b>
                      </div>
                    ))}
                  </div>
                )
              }}
            />
            {data.map(({ name, color }, i) => (
              <Bar
                dataKey={'score' + i}
                key={name}
                name={name}
                fill={color}
                maxBarSize={22}
                radius={[4, 4, 0, 0]}
                isAnimationActive={false}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <details className="ev-numbers">
        <summary>
          查看分子与分母 <ChevronDown size={14} />
        </summary>
        <div className="ev-scroll">
          <table>
            <thead>
              <tr>
                <th>指标</th>
                {data.map((d) => (
                  <th key={d.name}>{d.name}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {measures.map((m) => (
                <tr key={m.key}>
                  <th>{m.label}</th>
                  {data.map(({ name, rates }) => (
                    <td key={name}>
                      {fraction(rates[m.key])}
                      <small>{percent(rates[m.key].pct)}</small>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  )
}

function ComparisonChart({ report }: { report: Report }) {
  const [versions, setVersions] = useState(false)
  const history = report.history ?? []
  const paired = versions && history.length > 1
  const data: Series[] = paired
    ? history.map((v, i) => ({
        name: v.version + ' · ' + v.total + ' 题',
        color: i === history.length - 1 ? 'var(--accent)' : 'var(--blue)',
        rates: v,
      }))
    : report.architectures.map((a) => ({ ...models[a.id], rates: a }))
  return (
    <section className="surface ev-panel">
      <header className="ev-panel-heading">
        <h2>{paired ? '同题复测' : '架构对比'}</h2>
        {history.length > 1 && (
          <div className="ev-switch" aria-label="对比方式" role="group">
            <button type="button" aria-pressed={!paired} onClick={() => setVersions(false)}>
              三组架构
            </button>
            <button type="button" aria-pressed={paired} onClick={() => setVersions(true)}>
              {history[0].version}
              <ArrowRight size={12} />
              {history[history.length - 1].version}
            </button>
          </div>
        )}
      </header>
      <p className="ev-caption">
        {paired ? (
          <>
            相同题目上，执行准确率从 {percent(history[0].ex.pct)} 变为{' '}
            {percent(history[history.length - 1].ex.pct)}，
            {delta(history[0].ex, history[history.length - 1].ex)}。
          </>
        ) : (
          '前两组未启用应用层拦截器，危险样本未提交数据库。'
        )}
      </p>
      <MetricChart data={data} />
    </section>
  )
}

function Budget({ architectures }: { architectures: Architecture[] }) {
  const largest = Math.max(1, ...architectures.map((a) => a.tokens))
  return (
    <div className="ev-budget">
      <p className="ev-caption">每道业务题的平均输入 Token 估算，节省比例以直接生成为基准。</p>
      {architectures.map((a) => (
        <div key={a.id} className="ev-cost">
          <div>
            <span>{models[a.id].name}</span>
            <strong>{a.tokens.toLocaleString('zh-CN')}</strong>
            <small>
              {a.id === 'direct'
                ? '基准'
                : (a.savings >= 0 ? '节省 ' : '增加 ') + percent(Math.abs(a.savings))}
            </small>
          </div>
          <div className="ev-track">
            <span
              style={{ width: (a.tokens / largest) * 100 + '%', background: models[a.id].color }}
            />
          </div>
        </div>
      ))}
      <p className="ev-caption">按标识符、数字与字符估算，实际计费取决于模型分词方式。</p>
    </div>
  )
}

function MemoryScore({ name, rate }: { name: string; rate: Rate }) {
  return (
    <div>
      <span>{name}</span>
      <strong>{percent(rate.pct)}</strong>
      <small>{fraction(rate)}</small>
    </div>
  )
}

function Memory({ memory }: { memory: NonNullable<Report['memory']> }) {
  const { cold, warm, controls, curve } = memory
  return (
    <div className="ev-memory">
      <p className="ev-caption">
        确认团队叫法后换条件复测，{cold.total} 道回访题的准确率{delta(cold, warm)}。
      </p>
      <div className="ev-pair">
        <MemoryScore name="冷启动" rate={cold} />
        <ArrowRight size={17} />
        <MemoryScore name="记忆回访" rate={warm} />
      </div>
      {curve.length > 0 && (
        <div className="ev-plot">
          <ResponsiveContainer
            width="100%"
            height={114}
            initialDimension={{ width: 240, height: 114 }}
          >
            <LineChart data={curve} margin={{ top: 10, left: 0, right: 10, bottom: 2 }}>
              <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
              <XAxis
                dataKey="count"
                tick={ticks}
                tickLine={false}
                axisLine={false}
                tickMargin={6}
                height={22}
              />
              <YAxis
                domain={[0, 100]}
                tickFormatter={percent}
                ticks={[0, 50, 100]}
                width={38}
                tick={ticks}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip
                isAnimationActive={false}
                cursor={{ stroke: 'var(--line-strong)' }}
                content={({ active, payload }) => {
                  const step = payload?.[0]?.payload
                  if (!active || !step) return null
                  return (
                    <div className="ev-tooltip">
                      写入 {step.count} 条 · {percent(step.accuracy)}
                    </div>
                  )
                }}
              />
              <Line
                dataKey="accuracy"
                name="回访准确率"
                type="linear"
                stroke="var(--accent)"
                strokeWidth={2}
                dot={{ r: 3, stroke: 'var(--accent)', fill: 'var(--panel)' }}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
      <p className="ev-caption">横轴为已写入的纠偏条数。防误用对照通过 {fraction(controls)}。</p>
    </div>
  )
}

export default function Comparison({ report }: { report: Report }) {
  const [budget, setBudget] = useState(false)
  const showMemory = !!report.memory && !budget
  return (
    <div className="ev-overview">
      <ComparisonChart report={report} />
      <section className="surface ev-panel">
        <header className="ev-panel-heading">
          <h2>{showMemory ? '记忆实验' : '上下文开销'}</h2>
          {report.memory && (
            <div className="ev-switch" aria-label="实验类型" role="group">
              <button type="button" aria-pressed={showMemory} onClick={() => setBudget(false)}>
                记忆
              </button>
              <button type="button" aria-pressed={!showMemory} onClick={() => setBudget(true)}>
                Token
              </button>
            </div>
          )}
        </header>
        {showMemory && report.memory ? (
          <>
            <Memory memory={report.memory} />
            <MemoryReplay report={report} memory={report.memory} />
          </>
        ) : (
          <Budget architectures={report.architectures} />
        )}
      </section>
    </div>
  )
}
