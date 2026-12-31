import { Check, ChevronDown, Minus, Plus, X } from 'lucide-react'
import type { Arm, CI, PairCase, PairTest, Results, Statistics, Trial } from './types'
import { ms } from './AuditView'

export const arms: Arm[] = ['baseline', 'ast', 'full']
export const letters = { baseline: 'A', ast: 'B', full: 'C' }
export const titles = { baseline: '仅 SQL 报错重试', ast: 'AST 语义契约', full: '契约 + 执行探针' }
export const fraction = (num: number, total: number) => (total ? num + ' / ' + total : '—')
const intervals = (range: CI | null, precision = 1) =>
  range ? '[' + range.map((x) => x.toFixed(precision)).join(', ') + ']' : '—'
const signed = (n: number) => (n > 0 ? '+' : '') + n.toFixed(1)
const p = (n: number) => (n < 0.0001 ? '<0.0001' : n.toFixed(4))
export function label(run: Trial) {
  return run.rescued
    ? '改写救回'
    : run.correct
      ? '正确'
      : run.status === 'completed'
        ? '可执行错答'
        : '无有效答案'
}
export function tone(run: Trial) {
  return run.rescued
    ? 'rescued'
    : run.correct
      ? 'correct'
      : run.status === 'completed'
        ? 'wrong'
        : 'none'
}
interface MatrixProps {
  result: Results
  rows: PairCase[]
  id: string
  arm: Arm
  select: (id: string, arm: Arm) => void
}
export function Matrix({ result, rows, id, arm, select }: MatrixProps) {
  return (
    <section className="surface v3-section" aria-label="逐题执行准确率">
      <header className="v3-header">
        <h2>
          严格执行准确率 <span>EX</span>
        </h2>
        <div className="v3-legend">
          <span>
            <Check size={13} />
            正确
          </span>
          <span>
            <Plus size={13} />
            改写救回
          </span>
          <span>
            <X size={13} />
            错答
          </span>
          <span>
            <Minus size={13} />
            无有效答案
          </span>
        </div>
      </header>
      {arms.map((a) => {
        const summary = result.arms[a]
        return (
          <div className="v3-row" key={a}>
            <b>
              <i>{letters[a]}</i>
              {titles[a]}
            </b>
            <div className="v3-cells" role="group" aria-label={letters[a] + ' 组逐题结果'}>
              {rows.map((r) => {
                const trial = r.arms[a]
                const Icon = trial.rescued
                  ? Plus
                  : trial.correct
                    ? Check
                    : trial.status === 'completed'
                      ? X
                      : Minus
                return (
                  <button
                    type="button"
                    key={r.id}
                    className={'v3-' + tone(trial)}
                    aria-pressed={r.id === id && a === arm}
                    aria-label={r.id + ' ' + label(trial)}
                    title={r.id + ' · ' + label(trial) + ' · ' + r.question}
                    onClick={() => select(r.id, a)}
                  >
                    <Icon size={13} strokeWidth={2.5} />
                    <span>{r.id}</span>
                  </button>
                )
              })}
            </div>
            <div className="v3-hit">
              <strong>
                {summary.correct}
                <small>/{summary.n}</small>
              </strong>
              <span>{((100 * summary.correct) / summary.n).toFixed(1)}%</span>
            </div>
          </div>
        )
      })}
      <p className="v3-caption">
        点任一题号查看模型输出和改写过程。改写救回计入正确数，同一道题只记一次。
      </p>
    </section>
  )
}

export function PairedChart({ pairs, draws }: { pairs: PairTest[]; draws: number }) {
  return (
    <section className="surface v3-section v3-pairs" aria-label="配对统计检验">
      <header className="v3-header">
        <h2>
          配对差值 <span>百分点</span>
        </h2>
        <small>配对 Bootstrap 95% 区间 · {draws.toLocaleString()} 次</small>
      </header>
      <div className="v3-plot">
        <div className="v3-axis" aria-hidden="true">
          <span>−100</span>
          <span>0</span>
          <span>+100</span>
        </div>
        {pairs.map((item) => {
          const [l, h] = item.ci95_pp
          const delta = item.delta_pp
          return (
            <div className="v3-estimate" key={item.right + item.left}>
              <b>
                {letters[item.right]} − {letters[item.left]}
              </b>
              <div className="v3-range" aria-hidden="true">
                <i style={{ left: (l + 100) / 2 + '%', width: (h - l) / 2 + '%' }} />
                <span style={{ left: (delta + 100) / 2 + '%' }} />
              </div>
              <div>
                <strong>{signed(delta)}</strong> <small>{intervals(item.ci95_pp)}</small>
              </div>
              <small>
                {item.wins.length} 胜 · {item.losses.length} 负 · {item.ties} 平
              </small>
              <small>
                p {p(item.mcnemar_p)} · Holm {p(item.holm_p)}
              </small>
            </div>
          )
        })}
      </div>
      <p className="v3-caption">
        胜负只看两组对错不同的题。竖线表示差值为零。双侧精确 McNemar 检验按两个题集的六次比较做 Holm
        校正。每组仅 15 题，区间退化只描述这批样本。
      </p>
    </section>
  )
}

type Field = [string, (s: Statistics) => string | number]
const measures: Field[] = [
  ['首答命中', (s) => fraction(s.first_correct, s.n)],
  ['最终 EX 的 95% 区间 (%)', (s) => intervals(s.ex_ci95_pct)],
  ['返回非空结果', (s) => fraction(s.completed, s.n)],
  ['可执行错答', (s) => s.wrong_returned],
  ['改写后可执行 / 触发改写', (s) => fraction(s.after_retry_completed, s.retried)],
  ['真正救回 / 触发改写', (s) => fraction(s.rescued, s.retried)],
  ['救回率的 95% 区间 (%)', (s) => intervals(s.rescue_ci95_pct)],
  ['首答不可执行后修到能跑', (s) => fraction(s.fixed_execution, s.broken_retried)],
  ['首答不可执行后修到答对', (s) => fraction(s.fixed_answer, s.broken_retried)],
  ['首答正确却最终丢分', (s) => s.lost_correct],
  ['静默错答拦截次数', (s) => s.silent_events],
  ['涉及题数', (s) => s.silent_cases],
  ['误拦正确候选次数', (s) => s.blocked_correct],
  ['改写丢失已满足条件次数', (s) => s.lost_obligation_events],
  ['扇出告警 / JOIN 探针', (s) => fraction(s.multiplied, s.fanout_checks)],
  ['全部探针次数', (s) => s.probe_count],
  [
    '单探针 P50 / P95 (ms)',
    (s) => (s.probe_count ? s.probe_ms.p50?.toFixed(2) + ' / ' + s.probe_ms.p95?.toFixed(2) : '—'),
  ],
  ['每题探针累计均值', (s) => (s.probe_count ? ms(s.probe_per_case_ms.mean) : '—')],
  ['每题额外等待均值', (s) => (s.probe_count ? ms(s.wait_per_case_ms.mean) : '—')],
  ['等待均值 95% 区间 (ms)', (s) => intervals(s.wait_per_case_ci95_ms, 2)],
  ['每题墙钟均值 (s)', (s) => ((s.wall_ms.mean ?? 0) / 1000).toFixed(2)],
  ['模型调用次数', (s) => s.calls],
  ['输入 tokens', (s) => s.prompt_tokens.toLocaleString()],
  ['输出 tokens', (s) => s.completion_tokens.toLocaleString()],
]

export function Costs({
  result,
  profile,
}: {
  result: Results
  profile: import('./types').Study['profile']
}) {
  const full = result.arms.full
  return (
    <section className="surface v3-section v3-costs">
      <header className="v3-header">
        <h2>C 组的拦截与代价</h2>
        <small>
          三组首答文本完全相同的题目 · {result.first_identical} / {full.n}
        </small>
      </header>
      <dl>
        <div>
          <dt>改写救回 / 触发改写</dt>
          <dd>{fraction(full.rescued, full.retried)}</dd>
          <span>首答未命中，最终答对</span>
        </div>
        <div>
          <dt>拦截可执行错答</dt>
          <dd>
            {full.silent_events} <small>次</small>
          </dd>
          <span>
            涉及 {full.silent_cases} 题 · 误拦正确候选 {full.blocked_correct} 次
          </span>
        </div>
        <div>
          <dt>扇出告警 / 联表检查</dt>
          <dd>{fraction(full.multiplied, full.fanout_checks)}</dd>
          <span>全部探针 {full.probe_count} 次</span>
        </div>
        <div>
          <dt>每题额外等待</dt>
          <dd>{full.probe_count ? ms(full.wait_per_case_ms.mean) : '—'}</dd>
          <span>每题探针耗时 {full.probe_count ? ms(full.probe_per_case_ms.mean) : '—'}</span>
        </div>
      </dl>
      <details className="v3-breakdown">
        <summary>
          <ChevronDown size={15} />
          展开三组自愈、误拦与成本明细
        </summary>
        <div className="v3-scroll" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th>同一题集内比较</th>
                {arms.map((a) => (
                  <th key={a}>{letters[a]} 组</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {measures.map(([name, read]) => (
                <tr key={name}>
                  <th scope="row">{name}</th>
                  {arms.map((a) => (
                    <td key={a}>{read(result.arms[a])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          触发改写按题计数。候选拦截按次计数，一道题可能有多次。破折号表示没有分母或未运行探针。探针耗时含与主查询并行的部分，额外等待只计串行诊断和主查询完成后的等待。墙钟时间还包含生成、重试与落盘。
        </p>
      </details>
      <details className="v3-breakdown">
        <summary>
          <ChevronDown size={15} />
          独立计时 · 相同 SQL 加探针，耗时增加中位数 {profile.paired_delta_ms.p50.toFixed(3)} ms
        </summary>
        <p>
          在 {profile.unique_joins} 条不同的联表 SQL 上做了 {profile.pairs}{' '}
          对只读执行。轮换有无探针的先后顺序，先对每条 SQL 取配对差中位数，再跨查询统计。增量 P95 为{' '}
          {profile.paired_delta_ms.p95.toFixed(3)} ms，相对增幅中位数为{' '}
          {profile.paired_delta_pct.p50.toFixed(1)}%。
        </p>
        <p>
          按 SQL 重采样 {profile.bootstrap.draws.toLocaleString()} 次，耗时增量中位数的 95% 区间为{' '}
          {intervals(profile.bootstrap.paired_median_ci95_ms, 3)} ms。主读结束后的等待中位数只有{' '}
          {profile.tail_wait_ms.p50.toFixed(3)}{' '}
          ms，单看它会漏掉线程调度和并行读的开销。计时未调用模型，独立于两个题集。
        </p>
      </details>
    </section>
  )
}
