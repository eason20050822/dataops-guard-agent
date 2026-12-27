import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowRight, BookOpen, CircleCheck, Code2, Link2, PencilLine, ThumbsUp } from 'lucide-react'
import { source } from '../client'
import type { Experience, Feedback, FeedbackFn, Metric, Run } from '../domain'
import { readError } from '../format'
import Modal from '../Modal'
import './terms.css'

type Props = {
  run: Run
  saved?: Experience
  metrics: Metric[]
  memoryEnabled: boolean
  onBound: () => void
  onFeedback: FeedbackFn
  notify: (message: string) => void
}

function termWarning(question: string, term: string) {
  if (!term) return ''
  if (!/^[\u4e00-\u9fff]{3,12}$/.test(term)) return '请输入连续的 3 至 12 个汉字。'
  if (question.split(term).length !== 2) return '请填写原问题中只出现一次的叫法。'
  return ''
}

export default function Review({
  run,
  saved,
  metrics,
  memoryEnabled,
  onBound,
  onFeedback,
  notify,
}: Props) {
  const [dialog, setDialog] = useState(false)
  const [binding, setBinding] = useState(false)
  const [term, setTerm] = useState('')
  const [metricId, setMetricId] = useState('')
  const [sqlNote, setSqlNote] = useState('')
  const [termNote, setTermNote] = useState('')
  const note = binding ? termNote : sqlNote
  const setNote = binding ? setTermNote : setSqlNote
  const [sql, setSql] = useState(run.sql)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const likeButton = useRef<HTMLButtonElement>(null)
  const correctButton = useRef<HTMLButtonElement>(null)
  const restoreAfterSave = useRef(false)
  const canEdit = source === 'live' && !run.drills.length
  const options = metrics.filter((m) => m.bindable === true)
  const canBind =
    canEdit &&
    options.length > 0 &&
    (run.status === 'completed' || run.status === 'clarify') &&
    !['cohort-analysis', 'sqlite-readonly'].includes(run.model)
  const selected = options.find((m) => m.id === metricId)
  const name = term.trim()
  const warning = termWarning(run.question, name)
  const valid = binding
    ? Boolean(canBind && name && !warning && selected)
    : Boolean((note.trim() || sql !== run.sql) && (!canEdit || sql.trim()))

  useLayoutEffect(() => {
    if (!restoreAfterSave.current || pending || dialog) return
    restoreAfterSave.current = false
    // Save temporarily disables both triggers. Respect any focus the user has moved.
    const active = document.activeElement
    if (active === document.body || active === likeButton.current) correctButton.current?.focus()
  }, [pending, dialog, saved])

  async function submit(body: Feedback) {
    if (pending) return
    setPending(true)
    setError('')
    try {
      await onFeedback(run, body)
      if (body.term) onBound()
      else restoreAfterSave.current = true
      setDialog(false)
    } catch (e) {
      if (body.kind === 'like') notify(readError(e))
      else setError(readError(e))
    } finally {
      setPending(false)
    }
  }

  const noteInput = (
    <textarea
      className="field"
      rows={binding ? 2 : 3}
      placeholder={binding ? '记录团队使用这个叫法的背景' : '补充正确的业务规则或筛选条件'}
      aria-label="口径说明"
      value={note}
      maxLength={500}
      disabled={pending}
      onChange={(e) => {
        setNote(e.target.value)
        setError('')
      }}
    />
  )

  function correct() {
    if (!valid) return
    const base = { kind: 'correction', note: note.trim() } as const
    void submit(
      binding
        ? { ...base, term: name, metric_id: metricId }
        : { ...base, sql: canEdit ? sql : undefined },
    )
  }

  // A second, exact SQL memory for the same reviewed term would outlive its revocation.
  if (source === 'live' && (saved?.term || run.memories.some((m) => m.used && m.term))) {
    return (
      <div className="bi-review">
        <a className="btn plain term-manage" href="#/knowledge?tab=memory">
          <BookOpen size={14} />
          管理叫法
        </a>
      </div>
    )
  }

  return (
    <div className="bi-review">
      {run.status === 'completed' && (
        <button
          ref={likeButton}
          type="button"
          className={'btn plain' + (saved ? ' saved' : '')}
          disabled={pending || Boolean(saved)}
          onClick={() => submit({ kind: 'like' })}
        >
          {saved ? <CircleCheck size={14} /> : <ThumbsUp size={14} />}
          {saved ? '已存入记忆' : '赞同并记住'}
        </button>
      )}
      <button
        ref={correctButton}
        type="button"
        className="btn plain"
        disabled={pending}
        onClick={() => {
          setDialog(true)
          setError('')
        }}
      >
        <PencilLine size={14} />
        纠偏
      </button>
      {dialog &&
        createPortal(
          <Modal
            wide={canEdit}
            title="纠正口径与查询"
            onClose={() => {
              if (!pending) setDialog(false)
            }}
          >
            {canBind && (
              <div className="term-choice" role="group" aria-label="纠偏方式">
                <button
                  type="button"
                  aria-pressed={!binding}
                  disabled={pending}
                  onClick={() => {
                    setBinding(false)
                    setError('')
                  }}
                >
                  <Code2 size={15} />
                  修订 SQL
                </button>
                <button
                  type="button"
                  aria-pressed={binding}
                  disabled={pending}
                  onClick={() => {
                    setBinding(true)
                    setError('')
                  }}
                >
                  <Link2 size={15} />
                  绑定团队叫法
                </button>
              </div>
            )}
            <p className="term-question">{run.question}</p>
            {binding ? (
              <>
                <div className="term-fields">
                  <label className="review-input">
                    团队叫法
                    <input
                      className="field"
                      value={term}
                      disabled={pending}
                      maxLength={12}
                      onChange={(e) => {
                        setTerm(e.target.value)
                        setError('')
                      }}
                      aria-label="团队叫法"
                      autoComplete="off"
                      aria-describedby="term-help"
                      aria-invalid={Boolean(warning)}
                      placeholder="例如 严选流水"
                    />
                  </label>
                  <ArrowRight aria-hidden size={16} />
                  <label className="review-input">
                    标准指标
                    <select
                      className="field"
                      aria-label="标准指标"
                      value={metricId}
                      disabled={pending}
                      onChange={(e) => {
                        setMetricId(e.target.value)
                        setError('')
                      }}
                    >
                      <option value="" disabled>
                        选择已有口径
                      </option>
                      {[...new Set(options.map((m) => m.category))].map((category) => (
                        <optgroup key={category} label={category}>
                          {options
                            .filter((m) => m.category === category)
                            .map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.title}
                              </option>
                            ))}
                        </optgroup>
                      ))}
                    </select>
                  </label>
                </div>
                <p id="term-help" className={warning ? 'negative' : ''} aria-live="polite">
                  {warning || '从原问题中摘取 3 至 12 个汉字，避开时间、分组和筛选条件。'}
                </p>
                {selected && (
                  <div className="term-preview" aria-live="polite">
                    <b>
                      {name && !warning
                        ? '「' + name + '」将按「' + selected.title + '」统计'
                        : selected.title}
                    </b>
                    <p>{selected.definition}</p>
                    <p>{selected.pitfall}</p>
                  </div>
                )}
              </>
            ) : (
              canEdit && (
                <label className="review-input">
                  修订只读 SQL
                  <textarea
                    className="field mono"
                    value={sql}
                    maxLength={8000}
                    disabled={pending}
                    onChange={(e) => {
                      setSql(e.target.value)
                      setError('')
                    }}
                    aria-label="修订只读 SQL"
                    rows={8}
                  />
                </label>
              )
            )}
            {binding ? (
              <details className="term-note">
                <summary>添加口径说明（可选）</summary>
                {noteInput}
              </details>
            ) : (
              <label className="review-input">口径说明{noteInput}</label>
            )}
            <p>
              {source === 'demo'
                ? '静态回放仅在本浏览器存储说明，不会改变已录制的结果。'
                : binding
                  ? '保存时会试运行。下次按新问题的时间、地区和分组重新生成 SQL。'
                  : canEdit
                    ? '系统会复核并试运行 SQL，再把通过审查的案例写入本机。仅改说明不会改变查询结果。'
                    : '归因查询与下钻必须保持一致。可修订说明，不能单独更换主查询。'}
            </p>
            {binding && !memoryEnabled && (
              <p className="term-warning">记忆召回已关闭。请在「运行设置」中开启后再使用叫法。</p>
            )}
            {error && (
              <p role="alert" className="negative">
                {error}
              </p>
            )}
            <div className="dialog-foot">
              <button className="btn" disabled={pending} onClick={() => setDialog(false)}>
                取消
              </button>
              <button className="btn primary" onClick={correct} disabled={pending || !valid}>
                {pending ? '验证中…' : binding ? '保存绑定' : '保存纠偏'}
              </button>
            </div>
          </Modal>,
          document.body,
        )}
    </div>
  )
}
