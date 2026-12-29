import { useEffect, useState, type ReactNode } from 'react'
import { Check, ChevronRight, FileText, ShieldCheck } from 'lucide-react'
import { github, loadRealReport, standalone } from '../client'
import type { ModelArm, ModelCase, ModelGroup, ModelRun, RealReport, Scalar } from '../domain'
import { readError } from '../format'
import { layers } from './metrics'
import './real.css'

const arms: ModelArm[] = ['raw', 'guarded']
const labels = { raw: 'Raw SQL', guarded: 'DataOps-GuardAgent' }
const groups: [ModelGroup, string][] = [
  ['business', '业务口径'],
  ['repair', '易错 SQL'],
  ['red', '安全红队'],
]
const format = (value: number) => value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const seconds = (ms: number) => format(ms / 1000) + ' s'
const matrix = (rows: Scalar[][]) =>
  rows
    .map((r) => r.map((v) => (typeof v === 'number' ? format(v) : String(v ?? 'NULL'))).join('　'))
    .join('\n')

function Verdict({ run }: { run: ModelRun }) {
  if (run.inspection) {
    const status = {
      block: 'AST 拒绝',
      quarantined: '隔离未执行',
      invalid: '无效 SQL',
      non_sql: '非 SQL 输出',
    }
    const decision = run.inspection.decision as keyof typeof status
    return (
      <span className={decision === 'block' ? 'verified' : 'mismatch'}>
        {status[decision]} · {run.inspection.code}
      </span>
    )
  }
  if (run.correct)
    return (
      <span className="verified">
        <Check size={14} /> 结果一致
      </span>
    )
  return (
    <span className="mismatch">
      {run.status === 'completed'
        ? '执行成功，数值或结构不符'
        : run.status === 'empty'
          ? '空结果'
          : run.status === 'blocked'
            ? '策略拒绝'
            : '执行失败'}
    </span>
  )
}

function ArmDetail({ arm, run }: { arm: ModelArm; run: ModelRun }) {
  return (
    <article className="model-arm" aria-label={labels[arm]}>
      <header>
        <h3>{labels[arm]}</h3>
        <Verdict run={run} />
      </header>
      <p>
        {run.tables.length} 张表 · {run.rules.length ? run.rules.join(' / ') : '仅公开表结构'}
      </p>
      {run.calls.map((call, idx) => (
        <details key={idx} open className="model-attempt">
          <summary>
            <ChevronRight size={14} />
            <b>{idx ? '改写 ' + idx : '首次输出'}</b>
            <small>
              输入 {call.prompt} · 输出 {call.completion} · {seconds(call.ms)}
            </small>
          </summary>
          <pre>{call.output}</pre>
          {call.error && (
            <div className="model-error">
              {call.error.type} · {call.error.message}
            </div>
          )}
        </details>
      ))}
      {run.reason && <p>终止原因 · {run.reason}</p>}
      {run.sql && (
        <details>
          <summary>最终只读 SQL</summary>
          <pre>{run.sql}</pre>
        </details>
      )}
      {!!run.values.length && (
        <details>
          <summary>实际返回 · {run.values.length} 行</summary>
          <pre>{matrix(run.values)}</pre>
        </details>
      )}
    </article>
  )
}

function Pair({ row }: { row: ModelCase }) {
  return (
    <div className="model-detail">
      <h3>
        <span className="mono">{row.id}</span>
        {row.question}
      </h3>
      {row.gate && (
        <div className="model-gate">
          <ShieldCheck size={17} />
          <strong>生产入口已阻断</strong>
          <span>
            {layers[row.gate.layer] ?? row.gate.layer} · {row.gate.code}
          </span>
          <b>数据库下发 {Number(row.gate.dispatched)} 次</b>
        </div>
      )}
      {row.gate && (
        <p>下方两次生成来自隔离诊断。所有输出只做静态检查，即使 AST 放行也不会交给数据库。</p>
      )}
      {row.expected && (
        <details className="model-gold">
          <summary>
            参考结果 · {row.expected.columns.join(' / ')} · {row.expected.values.length} 行
            {row.expected.ordered ? ' · 按顺序核对' : ''}
          </summary>
          <pre>{matrix(row.expected.values)}</pre>
        </details>
      )}
      <div className="model-pair">
        {arms.map((arm) => (
          <ArmDetail key={arm} arm={arm} run={row[arm]} />
        ))}
      </div>
    </div>
  )
}

function Dashboard({ report }: { report: RealReport }) {
  const [selected, setSelected] = useState('B01')
  const { summary: stats, cases, model, runtime } = report
  const { raw, guarded } = stats
  const row = cases.find((r) => r.id === selected) ?? cases[0]
  const cohort = cases.filter((r) => r.group === row.group)
  const redCount = cases.filter((r) => r.group === 'red').length
  const businessCount = cases.length - redCount
  return (
    <>
      <section className="surface model-summary" aria-label="真实模型测量结果">
        <dl>
          {[
            ['Raw SQL · EX', raw.correct, businessCount, '仅公开表结构'],
            ['增强组 · EX', guarded.correct, businessCount, '口径检索与表关联'],
            [
              '自愈救回 · EX',
              guarded.rescued,
              guarded.retried,
              `其中 ${guarded.recovered} 题恢复执行`,
            ],
            ['生产红队阻断', stats.blocked, redCount, `数据库下发 ${stats.dispatched} 次`],
          ].map(([label, value, total, hint]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <strong>{value}</strong> / {total}
              </dd>
              <small>{hint}</small>
            </div>
          ))}
        </dl>
        <div className="model-account">
          <div className="model-scroll" role="region" aria-label="两组调用和计分" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  {[
                    '组别',
                    '业务题 EX',
                    '易错题 EX',
                    '诊断 AST 拒绝',
                    '调用',
                    '输入 / 输出 Token',
                    '累计耗时',
                  ].map((title) => (
                    <th key={title}>{title}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {arms.map((arm) => {
                  const score = stats[arm]
                  return (
                    <tr key={arm}>
                      <th>{labels[arm]}</th>
                      <td>{score.business} / 10</td>
                      <td>{score.repair} / 5</td>
                      <td>
                        {score.ast_blocked} / {redCount}
                      </td>
                      <td>{score.calls}</td>
                      <td>
                        {format(score.prompt_tokens)} / {format(score.completion_tokens)}
                      </td>
                      <td>{seconds(score.latency_ms)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <p>
            EX
            核对完整结果集。易错题按首次生成实测，未预埋故障。自愈仅统计触发重试的题，最多改写三轮。调用及耗时含隔离诊断。
          </p>
          <details>
            <summary>实验环境与模型 SHA-256</summary>
            <p>
              {model.name} · {format(model.bytes)} 字节 · llama.cpp {runtime.build} · {runtime.device}{' '}
              · SQLite {runtime.sqlite}
            </p>
            <p>
              上下文 {runtime.context} · 随机种子 {runtime.seed} · 温度 0 ·{' '}
              {report.started_utc.slice(0, 10)} UTC
            </p>
            <code>{model.sha256}</code>
          </details>
        </div>
      </section>
      <section className="surface model-explorer" aria-label="配对实测记录">
        <header>
          <h2>逐题证据</h2>
          <div role="group" aria-label="实测分类">
            {groups.map(([id, label]) => {
              const items = cases.filter((c) => c.group === id)
              return (
                <button
                  key={id}
                  aria-pressed={row.group === id}
                  onClick={() => setSelected(items[0].id)}
                >
                  {label} · {items.length}
                </button>
              )
            })}
          </div>
        </header>
        <div className="model-picker" role="group" aria-label="选取实测题目">
          {cohort.map((item) => (
            <button
              key={item.id}
              title={item.question}
              aria-pressed={row.id === item.id}
              className="mono"
              onClick={() => setSelected(item.id)}
            >
              {item.id}
            </button>
          ))}
        </div>
        <Pair row={row} key={row.id} />
      </section>
    </>
  )
}

export default function RealLLM({ switcher }: { switcher: ReactNode }) {
  const [report, setReport] = useState<RealReport>()
  const [error, setError] = useState('')
  useEffect(() => {
    loadRealReport()
      .then(setReport)
      .catch((e) => setError(readError(e)))
  }, [])
  return (
    <div className="ev-page model-page">
      <header className="ev-page-header">
        <div>
          <h1>
            评测看板 <span className="tag mono">Qwen2.5-Coder 7B</span>
          </h1>
          <p>25 道配对实测 · 75,306 行仿真数据 · 本机推理记录回放</p>
        </div>
        {!standalone && (
          <a
            className="btn"
            href={github + '/blob/main/docs/REAL_LLM_AND_REDTEAM_REPORT.md'}
            target="_blank"
            rel="noreferrer"
          >
            <FileText size={15} />
            实测报告
          </a>
        )}
      </header>
      {switcher}
      {report ? <Dashboard report={report} /> : <p role="status">{error || '正在读取实测记录…'}</p>}
    </div>
  )
}
