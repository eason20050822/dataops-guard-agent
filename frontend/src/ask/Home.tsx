import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import {
  ArrowRight,
  ArrowUp,
  BookOpenText,
  Bot,
  Check,
  ChevronDown,
  CircleAlert,
  Clock3,
  Database,
  Layers3,
  LoaderCircle,
  Pause,
  Play,
  ScanLine,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'
import {
  approve,
  findExample,
  liveStream,
  loadDialogues,
  normalizeQuestion,
  replay,
  source,
  standalone,
} from '../client'
import type { Demo, Dialogue, Example, Experience, FeedbackFn, Run, Stage } from '../domain'
import { readError } from '../format'
import Modal from '../Modal'
import { useAuditLocation } from '../contracts/Workbench'
import Conversation, { type Playback } from './Conversation'
import Results from './Results'
import './ask.css'

interface Props {
  data: Demo
  more: Example[]
  launch?: { query: string; at: number }
  onMode: () => void
  onRecord: (run: Run) => void
  onFeedback: FeedbackFn
  memories: Experience[]
  notify: (message: string) => void
}

const stageNames = ['意图与权限', '口径检索', 'SQL 审查', '执行与自愈', '统计分析']

function Library({
  all,
  select,
  close,
}: {
  all: Example[]
  select: (q: string) => void
  close: () => void
}) {
  const [filter, setFilter] = useState('')
  const results = all.filter((e) =>
    normalizeQuestion(e.title + e.question + e.id).includes(normalizeQuestion(filter)),
  )
  return (
    <Modal title="示例问题库" onClose={close}>
      <input
        type="search"
        autoFocus
        placeholder="搜索指标、时间、地区或题号"
        aria-label="搜索示例"
        className="field"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <div className="example-scroll">
        {results.map((item) => (
          <button key={item.id} onClick={() => select(item.question)}>
            <span className="mono">{item.id}</span>
            <b>{item.question}</b>
            <ArrowRight size={14} />
          </button>
        ))}
        {!results.length && <p className="bi-empty">没有匹配的示例，试试「复购」或「退款」。</p>}
      </div>
    </Modal>
  )
}

export default function Home({
  data,
  more,
  launch,
  onMode,
  onRecord,
  onFeedback,
  memories,
  notify,
}: Props) {
  const demo = source === 'demo'
  const first = data.examples[0]
  const [question, setQuestion] = useState(launch?.query ?? first.question)
  const [run, setRun] = useState<Run | undefined>(demo && !launch ? first.run : undefined)
  const [steps, setSteps] = useState<Stage[]>([])
  const [working, setWorking] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [memory, setMemory] = useState(true)
  const [approval, setApproval] = useState(false)
  const [error, setError] = useState('')
  const [library, setLibrary] = useState(false)
  const [settings, setSettings] = useState(false)
  const { dialog, openLab } = useAuditLocation()
  const [startKey, setStartKey] = useState(0)
  const [execution, setExecution] = useState('')
  const [groups, setGroups] = useState<Dialogue[]>([])
  const [playback, setPlayback] = useState<Playback>()
  const [history, setHistory] = useState<Pick<Run, 'id' | 'question' | 'status' | 'conversation'>[]>(
    [],
  )
  const session = useRef('')
  const preview = playback?.group.turns[playback.index]
  const visibleRun = preview?.run ?? run
  const displayedQuestion = preview?.question ?? question
  const abort = useRef<AbortController | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const afterChoice = useRef(false)
  const resultHeading = useRef<HTMLHeadingElement>(null)
  const started = useRef<string | null>(null)
  const all = useMemo(() => [...data.examples, ...more], [data, more])
  const active = normalizeQuestion(visibleRun?.question ?? '')
  const sample = all.find((s) => normalizeQuestion(s.question) === active)
  const busy = working || confirming
  useEffect(() => {
    loadDialogues()
      .then(setGroups)
      .catch(() => notify('多轮回放未加载，请刷新后重试。'))
  }, [notify])
  const remember = useCallback(
    (result: Run) => {
      const { id, question, status, conversation } = result
      if (conversation) {
        setHistory((prior) => [
          ...prior.filter((item) => item.id !== id).slice(-11),
          { id, question, status, conversation },
        ])
      }
      onRecord(result)
    },
    [onRecord],
  )

  function resetSession() {
    session.current = ''
    setPlayback(undefined)
    setHistory([])
    setQuestion('')
    setExecution('')
    setRun(undefined)
    setError('')
    input.current?.focus()
  }

  const submit = useCallback(
    async (raw: string) => {
      const q = raw.trim()
      if (!q || confirming) return
      abort.current?.abort()
      const task = new AbortController()
      abort.current = task
      setPlayback(undefined)
      setError('')
      setQuestion(q)
      setLibrary(false)
      setRun(undefined)
      setSteps([])
      setWorking(true)
      setExecution(q)
      const consume = (s: Stage) => {
        if (!task.signal.aborted) setSteps((prev) => [...prev, s])
      }
      try {
        let result: Run
        if (demo) {
          const item = findExample(q, all)
          if (!item)
            throw new Error(
              standalone
                ? '这条问题尚未收录。请点击「选择示例」，按问题关键词或题号查找。'
                : '这条问题尚未收录。请选择示例回放，或连接本机 API 进行自定义问数。',
            )
          setQuestion(item.question)
          result = await replay(item.run, task.signal, consume)
        } else {
          session.current ||= crypto.randomUUID()
          result = await liveStream(q, memory, approval, task.signal, consume, session.current)
          if (!task.signal.aborted && result.status === 'blocked') {
            setExecution('')
            setQuestion('')
          }
        }
        if (task.signal.aborted) return
        setRun(result)
        setStartKey((k) => k + 1)
        remember(result)
      } catch (e) {
        if (!task.signal.aborted) setError(readError(e))
      } finally {
        if (abort.current === task) setWorking(false)
      }
    },
    [all, approval, confirming, demo, memory, remember],
  )
  useEffect(() => {
    const key = launch ? launch.at + ':' + launch.query : 'default'
    if (started.current === key) return
    started.current = key
    if (launch) void submit(launch.query)
    else if (!demo) void submit(first.question)
  }, [launch, demo, submit, first.question])
  useEffect(() => () => abort.current?.abort(), [])
  useEffect(() => {
    if (!afterChoice.current || busy) return
    afterChoice.current = false
    if (document.activeElement === document.body) (resultHeading.current ?? input.current)?.focus()
  }, [busy, run])
  useEffect(() => {
    const el = input.current
    if (!el) return
    const resize = () => {
      el.style.height = 'auto'
      el.style.height = Math.min(el.scrollHeight, 128) + 'px'
    }
    resize()
    let stopped = false
    document.fonts.ready.then(() => {
      if (!stopped) resize()
    })
    window.addEventListener('resize', resize)
    return () => {
      stopped = true
      window.removeEventListener('resize', resize)
    }
  }, [displayedQuestion])
  useEffect(() => {
    const focus = (evt: KeyboardEvent) => {
      if (
        (evt.metaKey || evt.ctrlKey) &&
        evt.key.toLowerCase() === 'k' &&
        !document.querySelector('dialog[open]')
      ) {
        evt.preventDefault()
        input.current?.focus()
        input.current?.select()
      }
    }
    window.addEventListener('keydown', focus)
    return () => window.removeEventListener('keydown', focus)
  }, [])
  function stop() {
    abort.current?.abort()
    setWorking(false)
    setError('已停止接收本次分析。')
  }
  function send(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    if (playback) {
      setPlayback({ ...playback, index: (playback.index + 1) % playback.group.turns.length })
    } else void submit(question)
  }
  async function confirm() {
    if (!run || confirming) return
    setConfirming(true)
    try {
      const res = await approve(run.id)
      setRun(res)
      setStartKey((k) => k + 1)
      remember(res)
    } catch (e) {
      setError(readError(e))
    } finally {
      setConfirming(false)
    }
  }
  return (
    <div className="ask-page">
      <div className="ask-heading">
        <div>
          <h1>智能问数</h1>
          <span className="engine-chip">
            <Database size={13} />
            电商数仓
          </span>
        </div>
        <div className="ask-actions">
          <button onClick={openLab} aria-haspopup="dialog" aria-label="契约审计实验室">
            <ScanLine size={15} />
            契约审计
          </button>
          <button onClick={() => setLibrary(true)}>
            <BookOpenText size={15} />
            示例问题 <ChevronDown size={12} />
          </button>
          {!demo && (
            <button onClick={() => setSettings(true)}>
              <SlidersHorizontal size={15} />
              {approval ? '已开启确认' : '运行设置'}
            </button>
          )}
        </div>
      </div>
      <form className="query-frame" onSubmit={send}>
        <div className="query-star">
          <Sparkles size={21} />
        </div>
        <textarea
          rows={1}
          ref={input}
          value={displayedQuestion}
          readOnly={Boolean(preview)}
          disabled={busy}
          placeholder={
            demo
              ? '输入示例问题或在下方选择回放'
              : history.length
                ? '继续追问，例如「按渠道拆开看呢？」'
                : '输入指标、地区和时段，例如 2025 年华东每月的净 GMV'
          }
          aria-label="输入经营问题"
          maxLength={2000}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setPlayback(undefined)
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              send(e)
            }
          }}
        />
        {working ? (
          <button type="button" onClick={stop} className="btn plain submit-control">
            <Pause size={15} />
            停止
          </button>
        ) : (
          <button
            type="submit"
            className="btn primary submit-control"
            disabled={!displayedQuestion.trim() || busy}
          >
            {playback ? (
              <>
                <Play size={14} fill="currentColor" />
                {playback.index + 1 === playback.group.turns.length ? '重新回放' : '继续回放'}
              </>
            ) : demo ? (
              <>
                <Play size={14} fill="currentColor" />
                回放分析
              </>
            ) : (
              <>
                <ArrowUp size={17} />
                运行分析
              </>
            )}
          </button>
        )}
      </form>
      <div className="ask-prompts" aria-label="快捷问题">
        {data.examples.map((example) => (
          <button
            key={example.id}
            onClick={() => submit(example.question)}
            className={example.id === sample?.id ? 'active' : ''}
            title={example.question}
            disabled={confirming}
          >
            {example.title}
          </button>
        ))}
      </div>
      <Conversation
        groups={groups}
        playback={playback}
        live={!demo}
        busy={busy}
        current={run}
        history={history}
        reset={resetSession}
        select={(next) => {
          setError('')
          setPlayback(next)
        }}
      />
      {dialog}
      {settings && (
        <Modal title="运行设置" onClose={() => setSettings(false)}>
          <div className="setting-row">
            <div>
              <h3>召回长期记忆</h3>
              <p>同范围问题可以复用已审核 SQL。团队叫法会按本次时间、地区和分组重新生成 SQL。</p>
            </div>
            <button
              className="switch"
              aria-label="召回长期记忆"
              role="switch"
              aria-checked={memory}
              onClick={() => setMemory(!memory)}
            >
              <i />
            </button>
          </div>
          <div className="setting-row">
            <div>
              <h3>执行前人工确认</h3>
              <p>展示已通过安全审查的 SQL，手动确认后才查询。</p>
            </div>
            <button
              className="switch"
              aria-label="执行前人工确认"
              role="switch"
              aria-checked={approval}
              onClick={() => setApproval(!approval)}
            >
              <i />
            </button>
          </div>
          <p className="mono">{data.health.model}</p>
          <div className="dialog-foot">
            <button className="btn primary" onClick={() => setSettings(false)}>
              完成
            </button>
          </div>
        </Modal>
      )}
      {library && (
        <Library
          all={all}
          select={(q) => {
            if (!busy) void submit(q)
            else setLibrary(false)
          }}
          close={() => setLibrary(false)}
        />
      )}
      {working && (
        <section className="surface active-query" role="status" aria-label="分析进度">
          <div className="active-heading">
            <Bot size={21} />
            <b>{demo ? '正在回放' : '正在分析'}</b>
            <span>{execution}</span>
          </div>
          {stageNames.map((name, idx) => (
            <div className={'active-step ' + (idx <= steps.length ? 'reached' : '')} key={name}>
              {idx < steps.length ? (
                <Check size={15} />
              ) : idx === steps.length ? (
                <LoaderCircle size={15} className="spin" />
              ) : (
                <Clock3 size={15} />
              )}
              <b>{name}</b>
              <span>{steps[idx]?.detail}</span>
              {steps[idx] && <small>{steps[idx].elapsed_ms.toFixed(1)} ms</small>}
            </div>
          ))}
        </section>
      )}
      {error && (
        <section className="surface ask-error" role="alert">
          <CircleAlert size={21} />
          <p>{error}</p>
          {demo && (
            <button className="btn" onClick={() => setLibrary(true)}>
              <Layers3 size={15} />
              选择示例
            </button>
          )}
          <button className="btn" onClick={onMode}>
            数据来源
          </button>
          <button className="icon-btn" aria-label="关闭提示" onClick={() => setError('')}>
            <X size={16} />
          </button>
        </section>
      )}
      {visibleRun && !working && (
        <Results
          key={playback ? visibleRun.id : startKey}
          run={visibleRun}
          recorded={Boolean(playback)}
          memories={memories}
          metrics={data.metrics}
          memoryEnabled={memory}
          onRerun={() => submit(visibleRun.question)}
          resultHeading={resultHeading}
          onChoose={(q) => {
            afterChoice.current = true
            void submit(q)
          }}
          onFeedback={onFeedback}
          notify={notify}
          confirming={confirming}
          onConfirm={confirm}
        />
      )}
    </div>
  )
}
