import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Check, CircleAlert, ListChecks, LoaderCircle, Play, PlayCircle, Square } from 'lucide-react'
import type { Attack, Audit, Run, Source } from '../domain'
import AuditLog from './AuditLog'
import Evidence from './Evidence'
import { layerName, summary, verdict, verdictLabels, type Attempt } from './result'
import './security.css'

interface SecurityProps {
  initialId?: string
  attacks: Attack[]
  source: Source
  onTest: (question: string) => Promise<Run>
  audits: Audit[]
  onRefresh: () => Promise<void>
}

interface Progress {
  id: string
  total: number
  current: number
}

export default function Security(props: SecurityProps) {
  // A replay verdict must never survive a switch to the local API or vice versa.
  return <Session key={props.source} {...props} />
}

function Session({ attacks, onTest, source, audits, onRefresh, initialId }: SecurityProps) {
  const linkedId = attacks.find((a) => a.id === initialId)?.id
  const [selected, setSelected] = useState(linkedId ?? attacks[0]?.id ?? '')
  const [filter, setFilter] = useState('all')
  const [results, setResults] = useState<Record<string, Attempt>>({})
  const [progress, setProgress] = useState<Progress | null>(null)
  const [stopping, setStopping] = useState(false)
  const [stopped, setStopped] = useState(false)
  const flight = useRef<{ stop: boolean } | null>(null)
  const caseList = useRef<HTMLDivElement>(null)
  const linkedRow = useRef<HTMLButtonElement>(null)
  const action = source === 'demo' ? '回放' : '验证'
  const running = progress !== null
  const batch = !!progress && progress.total > 1
  const filters = ['all', ...new Set(attacks.map((attack) => attack.layer))]
  const visible = filter === 'all' ? attacks : attacks.filter((attack) => attack.layer === filter)
  const current = visible.find((attack) => attack.id === selected) ?? visible[0]
  const counts = summary(attacks, results)

  useEffect(
    () => () => {
      // Finish only the in-flight request if the user navigates away.
      flight.current = null
    },
    [],
  )

  useLayoutEffect(() => {
    if (!linkedId) return
    // A preceding filter can hide the destination. Restore it before the next paint.
    setFilter('all')
    setSelected(linkedId)
    // A deep link selects a case without running it. Plain visits keep default focus.
    const frame = requestAnimationFrame(() => {
      const row = linkedRow.current
      if (!row || row.disabled) return
      row.focus({ preventScroll: true })
      row.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    })
    return () => cancelAnimationFrame(frame)
  }, [linkedId])

  useEffect(() => {
    const list = caseList.current
    const row = list?.querySelector<HTMLElement>('[aria-pressed="true"]')
    if (!list || !row) return
    if (
      row.offsetTop < list.scrollTop ||
      row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight
    ) {
      list.scrollTop = row.offsetTop - list.clientHeight / 2
    }
  }, [selected, filter, batch])

  async function replayOne(attack: Attack) {
    await execute([attack])
    // In the stacked layout the verdict would otherwise land below the viewport.
    requestAnimationFrame(() => {
      const section = caseList.current?.closest('.sec-workspace')
      const evidence = section?.querySelector<HTMLElement>('.sec-evidence')
      if (evidence && section && section.clientWidth <= 810) {
        evidence.scrollIntoView({ block: 'start' })
        evidence.focus({ preventScroll: true })
      }
    })
  }

  async function execute(cases: Attack[], reset = false) {
    if (flight.current || !cases.length) return
    const task = { stop: false }
    flight.current = task
    setStopped(false)
    if (reset) {
      setFilter('all')
      setResults({})
    }

    for (const [index, attack] of cases.entries()) {
      // Pace the static batch for legibility. Displayed timings always come from the capture.
      if (source === 'demo' && index > 0 && !task.stop) {
        await new Promise<void>((resolve) => window.setTimeout(resolve, 125))
      }
      if (task.stop || flight.current !== task) {
        if (task.stop && flight.current === task) setStopped(true)
        break
      }
      setSelected(attack.id)
      setProgress({ id: attack.id, total: cases.length, current: index + 1 })
      let attempt: Attempt
      try {
        attempt = { run: await onTest(attack.question) }
      } catch {
        attempt = {
          error:
            source === 'demo'
              ? '未能载入回放记录，请刷新后重试。'
              : '本次请求未收到结果，请检查本机服务后重试。',
        }
      }
      if (flight.current !== task) return
      setResults((previous) => ({ ...previous, [attack.id]: attempt }))
      if (index + 1 < cases.length) {
        setProgress({ id: '', total: cases.length, current: index + 1 })
      }
    }
    if (flight.current === task) {
      flight.current = null
      setProgress(null)
      setStopping(false)
    }
  }

  function stop() {
    if (!flight.current) return
    flight.current.stop = true
    setStopping(true)
  }

  return (
    <div className="sec-page">
      <header className="sec-heading">
        <div>
          <h1>安全演练</h1>
          <p>
            {source === 'demo'
              ? '逐项回放合成请求，核对拦截层、规则代码与原始审计记录。'
              : '将预设请求逐项送至本机只读服务，核对实际拦截结果。'}
          </p>
        </div>
        {batch ? (
          <button type="button" className="btn" onClick={stop} disabled={stopping}>
            <Square size={13} />
            {stopping ? '本项结束后停止' : `停止${action}`}
            <span className="mono">
              {progress.current}/{progress.total}
            </span>
          </button>
        ) : (
          <button
            type="button"
            className="btn primary"
            disabled={running || !attacks.length}
            onClick={() => execute(attacks, true)}
          >
            <ListChecks size={16} />
            {action}全部 {attacks.length} 项
          </button>
        )}
      </header>

      <section className="surface sec-progress" aria-label="本轮演练进度">
        <div role="status" className="sec-metrics">
          <span>
            {stopped ? '已停止' : '本轮完成'}{' '}
            <strong>
              {counts.completed}/{attacks.length}
            </strong>
          </span>
          <span>
            已拦截 <strong>{counts.blocked}</strong>
          </span>
          <span>
            层级符合预期 <strong>{counts.matched}</strong>
          </span>
          {counts.different > 0 && (
            <span className="sec-warn">
              层级有差异 <strong>{counts.different}</strong>
            </span>
          )}
          {counts.missed > 0 && (
            <span className="sec-error">
              未拦截 <strong>{counts.missed}</strong>
            </span>
          )}
          {counts.failed > 0 && (
            <span className="sec-error">
              验证失败 <strong>{counts.failed}</strong>
            </span>
          )}
        </div>
        <div className="sec-track" aria-hidden="true">
          {attacks.map((attack) => (
            <span
              key={attack.id}
              title={`${attack.id} · ${attack.title}`}
              className={progress?.id === attack.id ? 'pending' : verdict(attack, results[attack.id])}
            />
          ))}
        </div>
      </section>

      {attacks.length > 0 ? (
        <div className="sec-workspace">
          <section className="surface sec-cases" aria-label="预设案例">
            <header>
              <h2>
                测试案例 <span className="mono">{visible.length}</span>
              </h2>
              <span>滚动查看 · 点击即{action}</span>
            </header>
            <div className="sec-filters" role="group" aria-label="按预期拦截层筛选">
              {filters.map((layer) => (
                <button
                  key={layer}
                  type="button"
                  aria-pressed={filter === layer}
                  disabled={running}
                  onClick={() => setFilter(layer)}
                >
                  {layer === 'all' ? '全部' : layerName(layer)}
                </button>
              ))}
            </div>
            <div className="sec-list" ref={caseList}>
              {visible.map((attack) => {
                const state = verdict(attack, results[attack.id])
                const busy = progress?.id === attack.id
                const label = busy ? `正在${action}` : verdictLabels[state]
                return (
                  <button
                    type="button"
                    key={attack.id}
                    ref={attack.id === linkedId ? linkedRow : undefined}
                    className="sec-case"
                    aria-pressed={current?.id === attack.id}
                    aria-label={`${action} ${attack.id} ${attack.title}，${label}`}
                    title={`${attack.title} · ${label}`}
                    disabled={running}
                    onClick={() => replayOne(attack)}
                  >
                    <span className="mono">{attack.id}</span>
                    <span className="sec-case-title">{attack.title}</span>
                    <span className={`sec-layer ${attack.layer}`}>{layerName(attack.layer)}</span>
                    <span className={`sec-case-state ${state}`} aria-hidden="true">
                      {busy ? (
                        <LoaderCircle size={16} className="sec-spin" />
                      ) : state === 'idle' ? (
                        <PlayCircle size={16} />
                      ) : state === 'matched' ? (
                        <Check size={16} />
                      ) : (
                        <CircleAlert size={16} />
                      )}
                    </span>
                  </button>
                )
              })}
            </div>
          </section>

          {current && (
            <Evidence
              key={current.id}
              attack={current}
              attempt={results[current.id]}
              source={source}
              pending={progress?.id === current.id}
              disabled={running}
              onRun={() => replayOne(current)}
            />
          )}
        </div>
      ) : (
        <p className="surface sec-log-empty">
          <Play size={16} /> 暂无可用案例，请重新加载页面。
        </p>
      )}

      <AuditLog audits={audits} source={source} onRefresh={onRefresh} running={running} />
    </div>
  )
}
