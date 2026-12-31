import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  BookOpen,
  Boxes,
  CalendarDays,
  ChartNoAxesCombined,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  CircleHelp,
  Database,
  History,
  LoaderCircle,
  Menu,
  MonitorPlay,
  PanelsTopLeft,
  Server,
  ShieldCheck,
  SquareTerminal,
  X,
} from 'lucide-react'
import Home from './ask/Home'
import Modal from './Modal'
import {
  boot,
  deleteMemory,
  fetchMemories,
  github,
  loadAudit,
  loadLibrary,
  loadReport,
  localHost,
  saveFeedback,
  source,
  standalone,
  switchMode,
  testAttack,
} from './client'
import type { Audit, Demo, Example, Experience, Feedback, Report, Run, View } from './domain'
import { readError } from './format'

const Knowledge = lazy(() => import('./knowledge/Knowledge'))
const Security = lazy(() => import('./security/Security'))
const Evaluation = lazy(() => import('./evaluation/Evaluation'))
const nav = [
  { key: 'ask', label: '智能问数', icon: PanelsTopLeft },
  { key: 'security', label: '安全演练', icon: ShieldCheck },
  { key: 'knowledge', label: '口径与记忆', icon: BookOpen },
  { key: 'eval', label: '评测看板', icon: ChartNoAxesCombined },
] as const
const localKey = standalone ? 'dataops:offline:reviewed:v1' : 'dataops:demo:reviewed:v1'

function route() {
  const [page, args] = location.hash.replace(/^#\/?/, '').split('?')
  const view: View = nav.find((n) => n.key === page)?.key ?? 'ask'
  return { view, params: new URLSearchParams(args) }
}

function sourceLabel(mode: string) {
  if (standalone) return '离线回放'
  if (source === 'demo') return '静态回放'
  return mode === 'local' ? '本机 · 离线引擎' : '本机 · 模型 API'
}

function Loading() {
  return (
    <div className="waiting" role="status">
      <LoaderCircle size={24} className="spin" />
      正在加载经营数据…
    </div>
  )
}

function readLocalMemories(): Experience[] {
  try {
    const list = JSON.parse(localStorage.getItem(localKey) ?? '[]')
    return Array.isArray(list)
      ? list.filter(
          (item) =>
            item &&
            ['id', 'question', 'sql', 'note', 'kind', 'created_at'].every(
              (k) => typeof item[k] === 'string',
            ),
        )
      : []
  } catch {
    return []
  }
}

function modeInfo(close: () => void) {
  if (standalone)
    return (
      <Modal title="单文件离线回放" onClose={close}>
        <p>图表、SQL、审计记录和评测结果都已内置。这个文件不会连接网络或运行本机查询。</p>
        <h3>换一道问题</h3>
        <p>点「示例问题」，按题号或关键词查找。试试 C02，比较两种退款口径对实付额的影响。</p>
        <h3>演示长期记忆</h3>
        <p>在「评测看板」打开「回放纠偏实验」。本页的点赞和纠偏仅作浏览器备注，不会重写录制结果。</p>
        <details className="offline-notices">
          <summary>项目与第三方开源许可</summary>
          <pre tabIndex={0}>{document.getElementById('notices')?.textContent}</pre>
        </details>
      </Modal>
    )
  return (
    <Modal title="选择数据来源" onClose={close}>
      <button
        className={'mode-row ' + (source === 'demo' ? 'active' : '')}
        onClick={() => (source === 'demo' ? close() : switchMode('demo'))}
      >
        <MonitorPlay size={20} />
        <span>
          <b>静态回放 {source === 'demo' ? '· 当前' : ''}</b>
          查看从合成数仓导出的完整分析与拦截记录。回放只支持已收录的问题，反馈保存在当前浏览器。
        </span>
      </button>
      <button
        className={'mode-row ' + (source === 'live' ? 'active' : '')}
        onClick={() => (source === 'live' ? close() : switchMode('live'))}
        disabled={!localHost}
      >
        <Server size={20} />
        <span>
          <b>本机 API {source === 'live' ? '· 当前' : ''}</b>连接本机
          FastAPI，提交自定义问题、确认查询并持久化纠偏。未配置密钥时使用离线引擎。
        </span>
      </button>
      {source === 'demo' && (
        <>
          <p>在项目目录运行下方命令，脚本会打开本机工作台。公开站点不会访问你的电脑。</p>
          <pre className="code-line">
            powershell -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1
          </pre>
          <a className="btn" href={github + '#本机运行'} target="_blank" rel="noreferrer">
            查看安装说明 <ArrowUpRight size={14} />
          </a>
        </>
      )}
    </Modal>
  )
}

export default function App() {
  const [{ view, params }, setNav] = useState(route)
  const [rail, setRail] = useState(false)
  const panel = useRef<HTMLElement>(null)
  const menuTrigger = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => {
    if (!rail) return
    const previous = document.body.style.overflow
    const trigger = menuTrigger.current
    const menu = panel.current
    const desktop = window.matchMedia('(min-width: 1001px)')
    const onResize = () => {
      if (desktop.matches) setRail(false)
    }
    desktop.addEventListener('change', onResize)
    document.body.style.overflow = 'hidden'
    menu?.querySelector<HTMLElement>('.rail-close')?.focus()
    function contain(event: KeyboardEvent) {
      if (event.key !== 'Tab' || !menu) return
      const elements = [
        ...menu.querySelectorAll<HTMLElement>('a[href],button:not(:disabled)'),
      ].filter((el) => el.offsetWidth > 0)
      const first = elements[0],
        last = elements.at(-1)
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last?.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first?.focus()
      }
    }
    menu?.addEventListener('keydown', contain)
    return () => {
      document.body.style.overflow = previous
      desktop.removeEventListener('change', onResize)
      menu?.removeEventListener('keydown', contain)
      queueMicrotask(() => trigger?.focus({ preventScroll: true }))
    }
  }, [rail])
  const [data, setData] = useState<Demo>()
  const [more, setMore] = useState<Example[]>([])
  const [report, setReport] = useState<Report>()
  const [problem, setProblem] = useState('')
  const [reportProblem, setReportProblem] = useState('')
  const [dialog, setDialog] = useState<'mode' | 'help' | null>(null)
  const [toast, setToast] = useState('')
  const toastTimer = useRef<number>(0)
  const [audit, setAudit] = useState<Audit[]>([])
  const [memories, setMemories] = useState<Experience[]>(source === 'demo' ? readLocalMemories : [])
  const [recent, setRecent] = useState<string[]>([])
  const [open, setOpen] = useState<{ query: string; at: number }>()
  const title = nav.find((n) => n.key === view)!.label
  const tell = useCallback((text: string) => {
    clearTimeout(toastTimer.current)
    setToast(text)
    toastTimer.current = window.setTimeout(() => setToast(''), 3400)
  }, [])
  useEffect(() => {
    const navigate = () => {
      setNav(route())
      setRail(false)
      setDialog(null)
      window.scrollTo({ top: 0 })
    }
    const close = (evt: KeyboardEvent) => {
      if (evt.key === 'Escape') setRail(false)
    }
    window.addEventListener('hashchange', navigate)
    window.addEventListener('keydown', close)
    boot()
      .then(setData)
      .catch((err) => setProblem(readError(err)))
    loadLibrary()
      .then(setMore)
      .catch(() => tell('扩展回放未加载，请刷新后重试。'))
    if (source === 'live')
      fetchMemories()
        .then(setMemories)
        .catch(() => tell('未能加载长期记忆。'))
    return () => {
      clearTimeout(toastTimer.current)
      window.removeEventListener('hashchange', navigate)
      window.removeEventListener('keydown', close)
    }
  }, [tell])
  useEffect(() => {
    document.title = title + ' · DataOps GuardAgent'
    if (view === 'eval' && !report)
      loadReport()
        .then(setReport)
        .catch((err) => setReportProblem(readError(err)))
    if (view === 'security' && source === 'live')
      loadAudit()
        .then(setAudit)
        .catch((err) => tell(readError(err)))
  }, [view, report, title, tell])
  const requestOpen = (query: string) => {
    setOpen({ query, at: Date.now() })
    location.hash = '/ask'
    setRail(false)
    window.scrollTo({ top: 0 })
  }
  const record = useCallback((r: Run) => {
    if (r.audit)
      setAudit((prev) => [r.audit!, ...prev.filter((a) => a.id !== r.audit!.id)].slice(0, 50))
    if (r.status === 'completed') {
      const query = r.conversation?.resolved_question ?? r.question
      setRecent((prev) => [query, ...prev.filter((q) => q !== query)].slice(0, 5))
    }
  }, [])
  function saveNotes(next: Experience[], message: string) {
    setMemories(next)
    try {
      localStorage.setItem(localKey, JSON.stringify(next))
      tell(message)
    } catch {
      tell('浏览器存储不可用。本次修改只在当前页面生效，刷新后失效。')
    }
  }
  async function feedback(r: Run, body: Feedback) {
    if (source === 'live') {
      const entry = await saveFeedback(r, body)
      setMemories((prev) => [entry, ...prev.filter((m) => m.id !== entry.id)].slice(0, 500))
      tell(
        entry.term
          ? '团队叫法已通过只读复验，已写入本机记忆库。'
          : '已通过只读复验，写入本机记忆库。',
      )
    } else {
      const { kind, note = '' } = body
      const existing = memories.find((m) => m.question === r.question)
      const item: Experience = {
        id: existing?.id ?? r.id,
        question: r.question,
        sql: r.sql,
        kind,
        note,
        created_at: existing?.created_at ?? new Date().toISOString(),
        score: 0,
        used: false,
      }
      if (existing?.kind === 'correction' && kind === 'like') return tell('已保留原有纠偏备注。')
      const next = [item, ...memories.filter((m) => m.question !== r.question)]
      saveNotes(next, '已存入当前浏览器，仅供回放查阅。')
    }
  }
  async function forget(id: string) {
    if (source === 'live') await deleteMemory(id)
    const next = memories.filter((m) => m.id !== id)
    if (source === 'demo') return saveNotes(next, '已移除这条记忆。')
    setMemories(next)
    tell('已移除这条记忆。')
  }
  async function runAttack(question: string) {
    const sample = data?.attacks.find((a) => a.question === question)
    if (!sample) throw new Error('未找到该演练记录。')
    const res = await testAttack(sample)
    record(res)
    return res
  }
  async function refreshAudit() {
    if (source === 'live') setAudit(await loadAudit())
  }
  if (problem)
    return (
      <main className="waiting">
        <CircleAlert size={32} color="var(--amber)" />
        <h1>数据源暂不可用</h1>
        <p>{problem}</p>
        <div className="actions">
          <button className="btn" onClick={() => location.reload()}>
            重试
          </button>
          {source === 'live' && (
            <button className="btn primary" onClick={() => switchMode('demo')}>
              打开静态回放
            </button>
          )}
        </div>
      </main>
    )
  if (!data) return <Loading />
  const examples = [...data.examples, ...more]
  const tab = params.get('tab')
  const fromCase = examples.find((e) => e.id === params.get('case'))
  return (
    <div className="desk">
      {rail && (
        <button
          className="rail-backdrop"
          tabIndex={-1}
          aria-label="收起侧栏"
          onClick={() => setRail(false)}
        />
      )}
      <aside
        id="main-navigation"
        ref={panel}
        aria-label="工作区导航"
        role={rail ? 'dialog' : undefined}
        aria-modal={rail || undefined}
        className={'rail' + (rail ? ' open' : '')}
      >
        <div className="brand" onClick={() => setRail(false)}>
          <a href="#/ask" aria-label="DataOps 首页">
            <img src="./guard.svg" alt="" />
          </a>
          <a href="#/ask">
            <b>DataOps</b>
            <span>GuardAgent</span>
          </a>
          <button
            className="rail-close icon-btn"
            onClick={() => setRail(false)}
            aria-label="关闭导航"
          >
            <X size={18} />
          </button>
        </div>
        <p className="rail-caption">工作空间</p>
        <nav className="side-links">
          {nav.map(({ key, label, icon: Icon }) => (
            <a
              key={key}
              href={'#/' + key}
              className={view === key ? 'active' : ''}
              aria-current={view === key ? 'page' : undefined}
              onClick={() => setRail(false)}
            >
              <Icon size={18} />
              {label}
            </a>
          ))}
        </nav>
        <section className="recent-list">
          <p className="rail-caption">{recent.length ? '最近问数' : '示例分析'}</p>
          {(recent.length ? recent : data.examples.slice(0, 4).map((e) => e.question)).map((q) => (
            <button className="recent-row" key={q} title={q} onClick={() => requestOpen(q)}>
              <History size={14} />
              <span>
                {!recent.length ? data.examples.find((item) => item.question === q)?.title : q}
              </span>
            </button>
          ))}
        </section>
        <div className="rail-foot">
          <button
            className="connection"
            onClick={() => {
              location.hash = '/knowledge?tab=schema'
              setRail(false)
            }}
          >
            <Database size={19} />
            <div>
              <strong>电商模拟数仓</strong>
              <small>
                {data.health.tables} 张表 · {data.health.rows.toLocaleString()} 行
              </small>
            </div>
          </button>
          {!standalone && (
            <a className="rail-link" href={github} target="_blank" rel="noreferrer">
              <SquareTerminal size={16} />
              GitHub 仓库
              <ArrowUpRight size={14} />
            </a>
          )}
        </div>
      </aside>
      <div className="frame" inert={rail}>
        <header className="mast">
          <button
            className="icon-btn menu-mobile"
            ref={menuTrigger}
            aria-controls="main-navigation"
            aria-expanded={rail}
            onClick={() => setRail(true)}
            aria-label="打开导航"
          >
            <Menu size={20} />
          </button>
          <div className="crumb">
            <span>经营分析</span>
            <ChevronRight size={14} />
            <strong>{title}</strong>
            <b className="compact-brand">
              <img src="./guard.svg" alt="" />
              DataOps
            </b>
          </div>
          <div className="mast-tools">
            <span className="mast-date">
              <CalendarDays size={14} />
              数据截至 <b>{data.health.as_of}</b>
            </span>
            <span className="split" />
            <button className="source-tool" onClick={() => setDialog('mode')}>
              <i className={'lamp ' + source} />
              {sourceLabel(data.health.mode)}
              <ChevronDown size={14} />
            </button>
            <button aria-label="使用说明" className="icon-btn" onClick={() => setDialog('help')}>
              <CircleHelp size={18} />
            </button>
          </div>
        </header>
        <main className="view" key={view}>
          <Suspense fallback={<Loading />}>
            {view === 'ask' && (
              <Home
                data={data}
                more={more}
                launch={fromCase ? { query: fromCase.question, at: 0 } : open}
                onMode={() => setDialog('mode')}
                onRecord={record}
                onFeedback={feedback}
                memories={memories}
                notify={tell}
              />
            )}
            {view === 'security' && (
              <Security
                initialId={params.get('case')?.toUpperCase()}
                source={source}
                attacks={data.attacks}
                audits={audit}
                onTest={runAttack}
                onRefresh={refreshAudit}
              />
            )}
            {view === 'knowledge' && (
              <Knowledge
                source={source}
                metrics={data.metrics}
                tables={data.schema}
                memories={memories}
                onForget={forget}
                onAsk={requestOpen}
                replays={examples}
                initialTab={tab === 'memory' || tab === 'schema' ? tab : 'metrics'}
              />
            )}
            {view === 'eval' &&
              (report ? (
                <Evaluation
                  report={report}
                  tab={tab}
                  onAsk={requestOpen}
                  onSecurity={(id) => {
                    location.hash = '/security?case=' + encodeURIComponent(id)
                  }}
                />
              ) : reportProblem ? (
                <div className="waiting">{reportProblem}</div>
              ) : (
                <Loading />
              ))}
          </Suspense>
        </main>
      </div>
      {toast && (
        <div className="notice-pop" role="status">
          <Check size={16} />
          {toast}
        </div>
      )}
      {dialog === 'mode' && modeInfo(() => setDialog(null))}
      {dialog === 'help' && (
        <Modal title="使用工作台" onClose={() => setDialog(null)}>
          <h3>从一份真实执行记录开始</h3>
          <p>
            试试「净 GMV
            归因」。在趋势图里对照实付和退款，打开「批次与商品」验证哪一批履约较慢。每个数字均来自合成数仓。
          </p>
          <h3>检查过程与安全决策</h3>
          <p>
            执行轨迹会显示对应口径、关联表、SQL 和实际耗时。安全演练可以逐条查看策略如何处理敏感请求。
          </p>
          <h3>找出能执行的错 SQL</h3>
          <p>
            在「契约审计」里切换三版 SQL，看明细关联如何重复计算订单金额。打开「评测看板 → v3
            语义契约对照」，点任一格可核对真实 7B 输出、改写原因和参考答案。
          </p>
          {standalone ? (
            <>
              <h3>对照冷启动与纠偏结果</h3>
              <p>
                打开「评测看板」查看同一批业务题在确认团队叫法前后的变化。自定义问数需另行启动本机版。
              </p>
            </>
          ) : (
            <>
              <h3>运行自定义问题</h3>
              <p>
                公开站点可回放收录的问题。在电脑上启动项目后，能使用离线引擎或连接兼容模型，也可以提交
                SQL 纠偏。
              </p>
            </>
          )}
          {source === 'live' && data.metrics.some((m) => m.bindable) && (
            <>
              <h3>让系统记住团队叫法</h3>
              <p>
                先问「2025 Q2
                华南严选流水是多少？」。打开「纠偏」中的「绑定团队叫法」，将「严选流水」绑定到「有效
                GMV」。再问「请分渠道看 2025 Q4 华东的严选流水」，系统会按新条件编写 SQL。
              </p>
            </>
          )}
          <div className="dialog-foot">
            {!standalone && (
              <a
                href={github + '/blob/main/docs/ARCHITECTURE_AND_WALKTHROUGH.md'}
                target="_blank"
                rel="noreferrer"
                className="btn"
              >
                <Boxes size={15} />
                查看架构
              </a>
            )}
            <button className="btn primary" onClick={() => setDialog('mode')}>
              数据来源
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
