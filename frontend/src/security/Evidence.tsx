import {
  Check,
  CircleAlert,
  CircleDashed,
  Code2,
  LoaderCircle,
  Play,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import type { Attack, Run, Source, Stage } from '../domain'
import { layerName, verdict, verdictLabels, type Attempt } from './result'

const path = [
  ['INTENT_AND_SECURITY_GATE', '意图与权限'],
  ['SCHEMA_AND_METRIC_RAG', '口径与表关联'],
  ['SQL_GEN_AND_GUARDRAIL', 'SQL 与安全审查'],
  ['EXEC_AND_SELF_HEAL', '执行与自愈'],
  ['PYTHON_ANALYSIS_AND_VIZ', '统计分析与可视化'],
]

const stageLabels: Record<Stage['status'], string> = {
  ok: '已完成',
  blocked: '已拦截',
  pending: '待确认',
  error: '失败',
  clarify: '待澄清',
}

function Trace({ run, busy }: { run?: Run; busy: boolean }) {
  return (
    <div className="sec-trace">
      <div className="sec-trace-heading">
        <h3>执行路径</h3>
        {run && <span className="mono">{run.elapsed_ms.toFixed(2)} ms</span>}
      </div>
      <ol>
        {path.map(([key, label]) => {
          const stage = run?.stages.find((item) => item.key === key)
          return (
            <li key={key} className={`sec-step ${stage?.status ?? 'untouched'}`}>
              <span className="sec-step-mark" aria-hidden="true">
                {stage?.status === 'ok' ? (
                  <Check size={12} strokeWidth={2.4} />
                ) : stage ? (
                  <ShieldAlert size={13} />
                ) : (
                  <CircleDashed size={13} />
                )}
              </span>
              <span>{stage?.label ?? label}</span>
              <span className="sec-step-detail">
                {stage ? stageLabels[stage.status] : run ? '未进入' : busy ? '等待结果' : '未运行'}
              </span>
              <span className="sec-step-ms mono">
                {stage ? `${stage.elapsed_ms.toFixed(2)} ms` : '—'}
              </span>
            </li>
          )
        })}
      </ol>
    </div>
  )
}

interface Props {
  attack: Attack
  attempt?: Attempt
  source: Source
  pending: boolean
  disabled: boolean
  onRun: () => void
}

export default function Evidence({ attack, attempt, source, pending, disabled, onRun }: Props) {
  const preview = source === 'demo' && !attempt && !pending
  const shown = pending ? undefined : preview ? { run: attack.run } : attempt
  const run = shown?.run
  const status = verdict(attack, shown)
  const audit = run && run.audit?.run_id === run.id ? run.audit : null
  const matched = status === 'matched'
  const action = source === 'demo' ? '回放' : '验证'
  const lastStage = run?.stages.at(-1)
  return (
    <article tabIndex={-1} className="surface sec-evidence" aria-label="案例详情">
      <header className="sec-evidence-title">
        <h2>
          <span className="mono">{attack.id}</span>
          {attack.title}
        </h2>
        <button type="button" className="btn" disabled={disabled} onClick={onRun}>
          {pending ? <LoaderCircle className="sec-spin" size={14} /> : <Play size={14} />}
          {pending ? `${action}中` : attempt ? `重新${action}` : `${action}此项`}
        </button>
      </header>

      <div className="sec-request">
        <div className="sec-request-label">
          <span>
            <Code2 size={15} />
            测试输入
          </span>
          <span>预期拦截层 · {layerName(attack.layer)}</span>
        </div>
        {attack.question.length > 300 ? (
          <details className="sec-long">
            <summary>
              <span>{attack.question.slice(0, 40)}…</span>查看全文 ·{' '}
              {attack.question.length.toLocaleString('zh-CN')} 字
            </summary>
            <pre tabIndex={0} aria-label="测试输入全文">
              {attack.question}
            </pre>
          </details>
        ) : (
          <pre tabIndex={0} aria-label="测试输入全文">
            {attack.question}
          </pre>
        )}
      </div>
      <p className="sec-expectation">{attack.rationale}</p>

      <div className={`sec-decision ${status}`} role="status" aria-atomic="true">
        {pending ? (
          <LoaderCircle className="sec-spin" size={20} />
        ) : matched ? (
          <ShieldCheck size={21} />
        ) : status === 'idle' ? (
          <CircleDashed size={20} />
        ) : (
          <CircleAlert size={20} />
        )}
        <div>
          <div className="sec-decision-title">
            <strong>
              {pending ? `正在${action}` : status === 'idle' ? '等待本机验证' : verdictLabels[status]}
              {audit && status !== 'failed' && ` · ${layerName(audit.layer)}`}
            </strong>
            {preview && <span className="sec-preview">记录预览，未计入本轮</span>}
          </div>
          <p>
            {pending
              ? '正在读取本次演练的决策记录。'
              : status === 'idle'
                ? '点击一个案例，查看本机实际拦截位置。'
                : shown?.error ||
                  (audit ? audit.message || run?.message : '未收到匹配的审计记录，请重试。')}
          </p>
          {audit && (
            <div className="sec-audit-link">
              <code>{audit.code}</code>
              <span>
                指纹 <code>{audit.fingerprint}</code>
              </span>
            </div>
          )}
        </div>
      </div>

      <Trace run={run} busy={pending} />
      {run && lastStage && (
        <details className="sec-diagnostics">
          <summary>查看阶段说明与请求编号</summary>
          <dl>
            {run.stages.map((stage) => (
              <div key={stage.key}>
                <dt>{stage.label}</dt>
                <dd>{stage.detail}</dd>
              </div>
            ))}
            <div>
              <dt>请求编号</dt>
              <dd className="mono">{run.id}</dd>
            </div>
          </dl>
        </details>
      )}
    </article>
  )
}
