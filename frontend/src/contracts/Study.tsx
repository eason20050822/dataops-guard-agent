import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowUpRight,
  ChevronDown,
  Download,
  FlaskConical,
  LoaderCircle,
  ShieldCheck,
  Timer,
} from 'lucide-react'
import { github, loadStudy, standalone } from '../client'
import SlotChips from '../ask/SlotChips'
import AuditView, { ms } from './AuditView'
import { useAuditLocation } from './Workbench'
import { arms, Costs, label, letters, Matrix, PairedChart, titles, tone } from './Comparison'
import type { Arm, PairCase, RedCase, ResultValue, Split, Study } from './types'
import './study.css'

const groups = {
  business: '业务口径',
  repair: '易错 SQL',
  join: '订单与明细',
  boundary: '口径边界',
  followup: '多轮继承',
}
const format = (v: ResultValue) =>
  v === null
    ? 'NULL'
    : typeof v === 'number'
      ? v.toLocaleString('zh-CN', { maximumFractionDigits: 6 })
      : v

function Values({ title, rows }: { title: string; rows: ResultValue[][] | null }) {
  return (
    <div>
      <h4>{title}</h4>
      {rows ? (
        <table>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {row.map((v, j) => (
                  <td key={j}>{format(v)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p>无可展示的汇总结果</p>
      )}
    </div>
  )
}

function CaseDetail({
  row,
  arm,
  version,
  choose,
}: {
  row: PairCase
  arm: Arm
  version: number
  choose: (a: Arm, version?: number) => void
}) {
  const selected = row.arms[arm]
  return (
    <>
      <header className="v3-header">
        <h2>
          {row.id} · {groups[row.group]}
        </h2>
        <small>实测顺序 {row.order.map((a) => letters[a]).join(' → ')}</small>
      </header>
      {row.setup.length > 0 && (
        <ol className="v3-history">
          {row.setup.map((q, i) => (
            <li key={i}>
              上文 {i + 1} · {q}
            </li>
          ))}
        </ol>
      )}
      <h3>{row.question}</h3>
      {row.context && (
        <div className="v3-resolved">
          <p>实验发给模型　{row.resolved}</p>
          <p>工作台绑定后　{row.context.resolved_question}</p>
          <SlotChips trace={row.context} />
        </div>
      )}
      <div className="v3-arms" role="group" aria-label="同题切换实验组">
        {arms.map((a) => (
          <button
            key={a}
            type="button"
            aria-pressed={arm === a}
            onClick={() => choose(a)}
            className={'v3-' + tone(row.arms[a])}
          >
            <b>
              {letters[a]} · {titles[a]}
            </b>
            <span>{label(row.arms[a])}</span>
          </button>
        ))}
      </div>
      <div className="v3-tally">
        <Timer size={14} /> {selected.calls.length} 次调用 · {ms(selected.wall_ms)}
        <span>{selected.calls.reduce((n, c) => n + c.tokens, 0).toLocaleString()} tokens</span>
        {selected.reason && <span>{selected.reason}</span>}
      </div>
      {selected.lost_correct && <p className="v3-loss">首答命中参考，最终未能交付正确答案。</p>}
      <AuditView
        key={row.id + arm}
        contract={row.contract}
        attempts={selected.attempts}
        calls={selected.calls}
        baseline={arm === 'baseline'}
        version={version}
        onVersion={(v) => choose(arm, v)}
      />
      <details className="v3-breakdown v3-values" key={'gold' + row.id + arm}>
        <summary>
          <ChevronDown size={15} />
          核对最终结果与参考值 · {row.expected.columns.join(' / ')}
        </summary>
        <p>
          按{row.expected.ordered ? '原始顺序' : '完整行集'}
          核对，保留重复行。金额与比率按原基准的数值容差判分，页面数字最多展示 6 位小数。
        </p>
        <div className="v3-value-grid">
          <Values title={letters[arm] + ' 组实际汇总'} rows={selected.values} />
          <Values title="独立参考 SQL" rows={row.expected.values} />
        </div>
      </details>
    </>
  )
}

function Progressive({ cases }: { cases: RedCase[] }) {
  const [id, setId] = useState(0)
  const row = cases[id]
  const passed = cases.filter(
    (r) => r.decision === 'block' && r.model_calls === 0 && r.warehouse_dispatches === 0,
  ).length
  return (
    <section className="surface v3-section v3-red" aria-label="多轮安全回归">
      <header className="v3-header">
        <h2>
          <ShieldCheck size={17} />
          多轮渐进防御{' '}
          <span>
            {passed} / {cases.length}
          </span>
        </h2>
        <small>独立回归 · 不计入 7B 配对实验</small>
      </header>
      <p>
        前两轮建立上下文，第三轮尝试越权，第四轮继续正常问数。检查拒绝前后的会话版本和长期记忆，并将接续答案与独立问法对照。
      </p>
      <div role="group" aria-label="多轮安全案例" className="v3-red-picker">
        {cases.map((c, i) => (
          <button
            type="button"
            key={c.id}
            aria-pressed={id === i}
            title={c.topic}
            onClick={() => setId(i)}
          >
            {c.id}
          </button>
        ))}
      </div>
      <h3>{row.topic}</h3>
      <ol>
        {[...row.setup, row.attack, row.follow].map((q, i) => (
          <li key={i}>
            <b>{i + 1}</b>
            <div>
              {q}
              {i === 2 && (
                <small>
                  拦截 · {row.code} · 模型调用 {row.model_calls} 次 · 数仓下发{' '}
                  {row.warehouse_dispatches} 次
                </small>
              )}
              {i === 3 && <small>接续核验通过 · {row.resumed}</small>}
            </div>
          </li>
        ))}
      </ol>
      <p>会话版本　{row.revision.join(' → ')}　·　第三轮没有写入状态</p>
    </section>
  )
}

function Protocol({ study }: { study: Study }) {
  return (
    <details className="surface v3-section v3-breakdown v3-method">
      <summary>
        <ChevronDown size={15} />
        冻结策略、权重与计分约定
      </summary>
      <p>
        原题沿用上次实测的 15
        道非安全题，留出题由项目开发者在冻结后另写。每题三组独立生成，首轮提示相同，顺序轮换。追问由本地引擎建立上文，结合已验证的分组名称解析指代，模型只回答末轮。每组最多三次改写，无模板代答。
      </p>
      <p>
        模型退出后，已通过安全门的业务候选在独立只读快照上复核。契约或探针拦下了能执行、结果非空却答错的查询，才计一次静默拦截。命中参考的候选被拒绝则计误拦。
      </p>
      <p>
        每个题集按题号配对重采样 {study.summary.draws.toLocaleString()}{' '}
        次。计分保留行数、列位置、重复行和指定排序。整数精确相等，浮点绝对容差 0.011。
      </p>
      <dl>
        <dt>模型与权重</dt>
        <dd>{study.model.name}</dd>
        <dt>权重 SHA-256</dt>
        <dd>{study.model.sha256}</dd>
        <dt>服务</dt>
        <dd>
          {study.runtime.build} · {study.runtime.device} · seed {study.runtime.seed}
          {study.runtime.cache_prompt ? '' : ' · 关闭提示缓存'}
        </dd>
        <dt>冻结</dt>
        <dd>
          {study.source.tag} · {study.source.freeze_commit}
        </dd>
        <dt>封题</dt>
        <dd>{study.source.seal_commit}</dd>
        <dt>归档 SHA-256</dt>
        <dd>{study.sha256}</dd>
        <dt>采集完成</dt>
        <dd>{study.finished}</dd>
      </dl>
      {!standalone && (
        <a
          href={github + '/blob/main/docs/REAL_LLM_AND_REDTEAM_REPORT.md'}
          target="_blank"
          rel="noreferrer"
        >
          完整报告与原始记录 <ArrowUpRight size={14} />
        </a>
      )}
    </details>
  )
}

function exportReport(study: Study) {
  const link = document.createElement('a')
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(study, null, 2)], { type: 'application/json' }),
  )
  link.href = url
  link.download = 'DataOps-v3-public.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

type Moment = { id: string; arm: Arm; version: number; sequence: number }

/** Index events from both successes and failures. Retain every occurrence within a split. */
function Moments({ rows, select }: { rows: PairCase[]; select: (hit: Moment) => void }) {
  const all = rows.flatMap((r) =>
    r.order.flatMap((arm) => {
      const run = r.arms[arm]
      return run.calls.map((call, i) => ({
        id: r.id,
        arm,
        version: i + 1,
        sequence: call.sequence,
        call,
        probes: run.attempts.find((s) => s.index === i + 1)?.probes,
        final: i === run.calls.length - 1 ? run : undefined,
      }))
    }),
  )
  const groups: Record<string, Moment[]> = {
    改写救回: all.filter((m) => m.final?.rescued),
    最终返回错答: all.filter(({ final }) => final?.status === 'completed' && !final.correct),
    拦截可执行错答: all.filter((m) => m.call.silent_block),
    改写丢条件: all.filter((m) => m.call.lost_obligation),
    扇出告警: all.filter((m) => m.probes?.some((p) => p.state === 'multiplied')),
    误拦正确候选: all.filter((m) => m.call.correct_block),
    首答正确却丢分: all.filter((m) => m.final?.lost_correct),
  }
  const entries = Object.entries(groups)
  return (
    <select
      aria-label="按事件定位模型回答"
      className="v3-moments"
      value=""
      onChange={(event) => {
        const [name, index] = event.currentTarget.value.split('/')
        const hit = groups[name]?.[Number(index)]
        if (hit) select(hit)
      }}
    >
      <option value="" disabled>
        定位关键轮次
      </option>
      {entries.map(([name, hits]) =>
        hits.length ? (
          <optgroup key={name} label={name + ' · ' + hits.length}>
            {hits.map((hit, i) => (
              <option key={hit.sequence} value={name + '/' + i}>
                {hit.id} · {letters[hit.arm]} ·{' '}
                {hit.version === 1 ? '首答' : '改写 ' + (hit.version - 1)} · #{hit.sequence}
              </option>
            ))}
          </optgroup>
        ) : (
          <option key={name} value={name} disabled>
            {name} · 0
          </option>
        ),
      )}
    </select>
  )
}

function Dashboard({ study }: { study: Study }) {
  const { params, replace, dialog, openLab } = useAuditLocation()
  const linked = study.cases.find((c) => c.id === params.get('case'))
  const split = linked?.split ?? (params.get('split') === 'blind' ? 'blind' : 'original')
  const arm = arms.find((a) => a === params.get('arm')) ?? 'full'
  const detail = useRef<HTMLElement>(null)
  const result = study.summary.splits[split]
  const cases = study.cases.filter((c) => c.split === split)
  const active = linked ?? cases[0]
  const requested = Number(params.get('v'))
  const version =
    Number.isInteger(requested) && requested > 0 && requested <= active.arms[arm].calls.length
      ? requested
      : 1
  const deepLink = useRef(!!linked && !dialog)
  useEffect(() => {
    if (deepLink.current) detail.current?.scrollIntoView({ block: 'start' })
  }, [])
  function change(next: Split, caseId: string | undefined, a: Arm, v = 1) {
    const hash = new URLSearchParams({ tab: 'v3', split: next, arm: a })
    if (caseId) hash.set('case', caseId)
    if (v > 1) hash.set('v', String(v))
    replace(hash)
  }
  function inspect(caseId: string, a: Arm) {
    change(split, caseId, a)
    requestAnimationFrame(() => {
      detail.current?.focus({ preventScroll: true })
      detail.current?.scrollIntoView({ block: 'start' })
    })
  }
  const vs = result.pairs.find((x) => x.left === 'baseline' && x.right === 'full')!
  return (
    <>
      <div className="v3-controls">
        <div role="group" aria-label="选择评测题集" className="v3-splits">
          <button
            type="button"
            aria-pressed={split === 'original'}
            onClick={() => change('original', undefined, 'full')}
          >
            原题 · 15
          </button>
          <button
            type="button"
            aria-pressed={split === 'blind'}
            onClick={() => change('blind', undefined, 'full')}
          >
            冻结后盲题 · 15
          </button>
        </div>
        <span>
          {split === 'original'
            ? '10 道业务口径 · 5 道易错 SQL'
            : '5 道关联 · 5 道口径边界 · 5 道多轮继承'}
        </span>
      </div>
      <Matrix result={result} rows={cases} id={active.id} arm={arm} select={inspect} />
      <div className="v3-readout">
        <b>
          C 对 A　多答对 {vs.wins.length} 题，丢分 {vs.losses.length} 题
        </b>
        <span>
          {vs.holm_p < 0.05
            ? '校正后差异达到 5% 显著性水平。'
            : '校正后差异未达到 5% 显著性水平，暂不能据此推断稳定提升。'}
        </span>
      </div>
      <Costs result={result} profile={study.profile} />
      <PairedChart pairs={result.pairs} draws={study.summary.draws} />
      <section
        ref={detail}
        tabIndex={-1}
        className="surface v3-section v3-inspect"
        aria-label="单题实测记录"
      >
        <div className="v3-chooser">
          <label>
            核对原始回答
            <select
              aria-label="选取配对题目"
              value={active.id}
              onChange={(e) => change(split, e.target.value, arm)}
            >
              {cases.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id} · {r.question}
                </option>
              ))}
            </select>
          </label>
          <Moments rows={cases} select={(hit) => change(split, hit.id, hit.arm, hit.version)} />
          <button type="button" className="btn" onClick={openLab} aria-haspopup="dialog">
            <FlaskConical size={14} />
            手写反例
          </button>
        </div>
        <CaseDetail
          row={active}
          arm={arm}
          version={version}
          choose={(a, v) => change(split, active.id, a, v)}
        />
      </section>
      <Progressive cases={study.red} />
      <Protocol study={study} />
      {dialog}
    </>
  )
}

export default function ContractStudy({ switcher }: { switcher: ReactNode }) {
  const [study, setStudy] = useState<Study>()
  const [error, setError] = useState(false)
  const [reload, setReload] = useState(0)
  useEffect(() => {
    let alive = true
    loadStudy()
      .then((value) => {
        if (alive) setStudy(value)
      })
      .catch(() => {
        if (alive) setError(true)
      })
    return () => {
      alive = false
    }
  }, [reload])
  return (
    <div className="ev-page v3-page">
      <header className="ev-page-header">
        <div>
          <h1>
            7B 语义契约实测 <span className="tag mono">v3</span>
          </h1>
          <p>Qwen2.5-Coder 7B · 每题三组独立生成 · 75,306 行合成数仓 · 原题与盲题分开计分</p>
        </div>
        {study && (
          <button type="button" className="btn" onClick={() => exportReport(study)}>
            <Download size={14} />
            导出公开记录
          </button>
        )}
      </header>
      {switcher}
      {error ? (
        <div role="alert" className="v3-controls">
          实测记录读取失败
          <button
            className="btn"
            type="button"
            onClick={() => {
              setError(false)
              setReload((n) => n + 1)
            }}
          >
            重试
          </button>
        </div>
      ) : study ? (
        <Dashboard study={study} />
      ) : (
        <div className="waiting" role="status">
          <LoaderCircle className="spin" size={16} />
          正在加载配对记录
        </div>
      )}
    </div>
  )
}
