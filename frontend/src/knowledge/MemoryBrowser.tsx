import { useId, useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  BrainCircuit,
  ChevronDown,
  Database,
  HardDrive,
  MessageSquareText,
  SearchX,
  ThumbsUp,
  Trash2,
} from 'lucide-react'
import type { Experience, Metric, Source } from '../domain'
import { filterMemories } from './filter'
import { SearchBox } from './SearchBox'

interface Props {
  memories: Experience[]
  metrics: Metric[]
  source: Source
  onAsk: (question: string) => void
  onForget: (id: string) => Promise<void>
}

const pageSize = 10
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})

function localTime(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '未记录时间' : dateFormat.format(date)
}

function ForgetDialog({
  target,
  onForget,
  close,
  source,
}: Pick<Props, 'onForget' | 'source'> & {
  target: Experience
  close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  useLayoutEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  async function confirm() {
    setPending(true)
    setError('')
    try {
      await onForget(target.id)
      close()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除失败，请稍后重试。')
      setPending(false)
    }
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      className="kn-dialog"
      onCancel={(event) => {
        event.preventDefault()
        if (!pending) close()
      }}
    >
      <h2 id={titleId}>删除这条记忆？</h2>
      <p className="kn-dialog-question">{target.question}</p>
      {target.term && <p>删除后，系统将停止识别「{target.term}」这条绑定。</p>}
      <p>将从{source === 'demo' ? '当前浏览器' : '本机记忆库'}移除这条记录。删除后无法撤销。</p>
      {error && (
        <p className="kn-error" role="alert">
          {error}
        </p>
      )}
      <footer>
        <button type="button" className="btn" onClick={close} disabled={pending}>
          取消
        </button>
        <button type="button" className="btn kn-remove" disabled={pending} onClick={confirm}>
          {pending ? '删除中…' : '确认删除'}
        </button>
      </footer>
    </dialog>
  )
}

export function MemoryBrowser({ memories, metrics, source, onAsk, onForget }: Props) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [target, setTarget] = useState<Experience | null>(null)
  const [limit, setLimit] = useState(pageSize)
  const origin = useRef<{ button: HTMLButtonElement; index: number } | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const empty = useRef<HTMLHeadingElement>(null)
  const demo = source === 'demo'
  const termsEnabled = !demo && metrics.some((m) => m.bindable)
  const filtered =
    kind === 'term'
      ? filterMemories(
          memories.filter((m) => Boolean(m.term)),
          query,
          '',
        )
      : filterMemories(memories, query, kind)
  const StoreIcon = demo ? HardDrive : Database

  useLayoutEffect(() => {
    if (target || !origin.current) return
    const { button, index } = origin.current
    origin.current = null
    // Cancel returns to the original button. After removal, focus the next
    // visible question (or its predecessor), never another destructive button.
    const questions = list.current?.querySelectorAll('h3')
    const destination = button.isConnected
      ? button
      : (questions?.[index] ?? questions?.[index - 1] ?? empty.current)
    destination?.focus()
  }, [target])

  function filter(input: string, type: string) {
    setLimit(pageSize)
    setQuery(input)
    setKind(type)
  }

  return (
    <div className="kn-memories">
      <div className="kn-location">
        <StoreIcon size={18} aria-hidden />
        <div>
          <h3>{demo ? '浏览器演示记录' : '本机 SQLite 记忆库'}</h3>
          <p>
            {demo
              ? '反馈仅保存在当前浏览器。回放使用已生成的结果，不会改写本机记忆或执行 SQL。'
              : termsEnabled
                ? '已审核 SQL 只用于相同范围的问题。绑定团队叫法后，更换时间、地区或分组会按标准口径重新生成 SQL。'
                : '只沉淀已点赞或纠偏的查询。相似问法可召回案例，复用 SQL 仍需核对问题和权限。'}
          </p>
        </div>
      </div>
      {memories.length > 0 && (
        <div className="kn-toolbar">
          <SearchBox
            label="搜索问题、备注或 SQL"
            value={query}
            onChange={(value) => filter(value, kind)}
          />
          <select
            className="field"
            aria-label="筛选反馈类型"
            value={kind}
            onChange={(event) => filter(query, event.target.value)}
          >
            <option value="">全部反馈</option>
            <option value="like">点赞</option>
            <option value="correction">人工纠偏</option>
            {termsEnabled && <option value="term">团队叫法</option>}
          </select>
          <span role="status">{filtered.length} 条记忆</span>
        </div>
      )}

      {!filtered.length ? (
        <div className="kn-empty surface">
          {memories.length === 0 ? (
            <>
              <BrainCircuit size={28} aria-hidden />
              <h2 ref={empty} tabIndex={-1}>
                还没有保存的记忆
              </h2>
              <p>在智能问数中给查询结果点赞，或提交一条纠偏反馈，即可在这里查看。</p>
            </>
          ) : (
            <>
              <SearchX size={27} aria-hidden />
              <h2 ref={empty} tabIndex={-1}>
                没有符合条件的记忆
              </h2>
              <button type="button" className="btn" onClick={() => filter('', '')}>
                清除筛选
              </button>
            </>
          )}
        </div>
      ) : (
        <div className="kn-memory-list surface" ref={list}>
          {filtered.slice(0, limit).map((item, index) => {
            const corrected = item.kind === 'correction'
            const Icon = corrected ? MessageSquareText : ThumbsUp
            return (
              <article className="kn-memory" key={item.id}>
                <header>
                  <span className={'kn-badge' + (corrected ? ' kn-corrected' : '')}>
                    <Icon size={13} aria-hidden />
                    {item.term ? '团队叫法' : corrected ? '人工纠偏' : '点赞'}
                  </span>
                  <time dateTime={item.created_at}>{localTime(item.created_at)}</time>
                </header>
                <h3 tabIndex={-1}>{item.question}</h3>
                {item.term && (
                  <p className="term-evidence">
                    <b>
                      {item.term} →{' '}
                      {metrics.find((metric) => metric.id === item.metric_id)?.title ??
                        item.metric_id}
                    </b>
                    <span>按新条件重新生成 SQL</span>
                  </p>
                )}
                {item.note && <p>{item.note}</p>}
                <div className="kn-memory-actions">
                  <button type="button" className="btn" onClick={() => onAsk(item.question)}>
                    {demo ? '回放问题' : '再次问数'}
                    <ArrowUpRight size={14} aria-hidden />
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label="删除记忆"
                    title="删除记忆"
                    onClick={(event) => {
                      origin.current = { button: event.currentTarget, index }
                      setTarget(item)
                    }}
                  >
                    <Trash2 size={15} aria-hidden />
                  </button>
                </div>
                {item.sql && (
                  <details>
                    <summary>
                      <ChevronDown size={14} aria-hidden />
                      {item.term ? '查看绑定时的示例 SQL' : '查看 SQL'}
                    </summary>
                    <pre>
                      <code>{item.sql}</code>
                    </pre>
                  </details>
                )}
              </article>
            )
          })}
          {filtered.length > limit && (
            <button type="button" className="kn-more" onClick={() => setLimit(limit + pageSize)}>
              加载更多 · 还有 {filtered.length - limit} 条
            </button>
          )}
        </div>
      )}
      {target && (
        <ForgetDialog
          target={target}
          onForget={onForget}
          source={source}
          close={() => setTarget(null)}
        />
      )}
    </div>
  )
}
