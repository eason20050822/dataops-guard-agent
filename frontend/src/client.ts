import type {
  Attack,
  Audit,
  Demo,
  Dialogue,
  Example,
  Experience,
  Feedback,
  Health,
  Metric,
  RealReport,
  Report,
  Run,
  Source,
  Stage,
  TableMeta,
} from './domain'

export const standalone = import.meta.env.MODE === 'offline'
export const localHost = !standalone && ['localhost', '127.0.0.1'].includes(location.hostname)
const url = new URL(location.href)
const requestedPort = Number(url.searchParams.get('port') || 8000)
const port =
  Number.isInteger(requestedPort) && requestedPort >= 1024 && requestedPort <= 65535
    ? requestedPort
    : 8000
const apiBase = 'http://127.0.0.1:' + port + '/api'
export const source: Source = localHost && url.searchParams.get('live') === '1' ? 'live' : 'demo'
export const github = 'https://github.com/eason20050822/dataops-guard-agent'

export function switchMode(next: Source) {
  const link = new URL(location.href)
  if (next === 'live') {
    if (!localHost) return
    link.searchParams.set('live', '1')
  } else link.searchParams.delete('live')
  location.assign(link.href)
}

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new Error(
      typeof error.detail === 'string' ? error.detail : '请求失败，状态码 ' + response.status,
    )
  }
  return response.json()
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  if (source !== 'live') throw new Error('请先连接本机服务。')
  const res = await fetch(apiBase + path, {
    ...options,
    signal: options.signal ?? AbortSignal.timeout(40000),
  })
  return read<T>(res)
}

function post<T>(path: string, body: unknown) {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

async function asset<T>(
  name: 'demo' | 'library' | 'eval' | 'conversations' | 'real-llm' | 'contracts' | 'v3',
): Promise<T> {
  if (standalone) {
    const record = document.getElementById('replay-' + name)?.textContent
    if (!record) throw new Error('离线文件缺少数据，请重新下载完整的 HTML。')
    return JSON.parse(record) as T
  }
  const path = import.meta.env.BASE_URL + 'data/' + name + '.json'
  return read<T>(await fetch(path, { signal: AbortSignal.timeout(20000) }))
}

export async function boot(): Promise<Demo> {
  const data = await asset<Demo>('demo')
  if (source === 'demo') return data
  const [health, schema, metrics] = await Promise.all([
    request<Health>('/health', { signal: AbortSignal.timeout(5500) }),
    request<TableMeta[]>('/schema'),
    request<Metric[]>('/metrics'),
  ])
  return { ...data, health, schema, metrics }
}

export const loadReport = () => (source === 'demo' ? asset<Report>('eval') : request<Report>('/eval'))
export const loadLibrary = () => asset<Example[]>('library')
export const loadDialogues = () => asset<Dialogue[]>('conversations')
export const loadRealReport = () => asset<RealReport>('real-llm')
export const loadStudy = () => asset<import('./contracts/types').Study>('v3')
type Inspection = import('./contracts/types').Inspection
let inspections: Promise<Inspection> | undefined
export function loadInspections() {
  return (inspections ??= asset<Inspection>('contracts').catch((error) => {
    inspections = undefined
    throw error
  }))
}
export const loadAudit = () => request<Audit[]>('/audit')
export const approve = (id: string) => post<Run>('/confirm/' + encodeURIComponent(id), {})
export const testAttack = async (attack: Attack) =>
  source === 'demo' ? attack.run : post<Run>('/ask', { question: attack.question, memory: false })
export const fetchMemories = () => request<Experience[]>('/memories')
export const deleteMemory = (id: string) =>
  request('/memories/' + encodeURIComponent(id), { method: 'DELETE' })
export const saveFeedback = (run: Run, feedback: Feedback) =>
  post<Experience>('/feedback', { run_id: run.id, ...feedback })

export function normalizeQuestion(q: string) {
  return q
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\s，。,！!?？]/g, '')
}

export function findExample(q: string, demos: Example[]) {
  const text = normalizeQuestion(q)
  return demos.find((e) => [e.question, e.title, e.id].some((s) => normalizeQuestion(s) === text))
}

export async function replay(
  run: Run,
  signal: AbortSignal,
  onStage: (s: Stage) => void,
): Promise<Run> {
  for (const stage of run.stages) {
    // Playback pacing is independent of the measured durations in the recording.
    await new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(resolve, 145)
      signal.addEventListener(
        'abort',
        () => {
          clearTimeout(timer)
          reject(signal.reason)
        },
        { once: true },
      )
    })
    signal.throwIfAborted()
    onStage(stage)
  }
  return run
}

export async function liveStream(
  question: string,
  memory: boolean,
  confirm: boolean,
  signal: AbortSignal,
  onStage: (stage: Stage) => void,
  sessionId: string,
): Promise<Run> {
  if (source !== 'live') throw new Error('本机模式未开启。')
  const stream = await fetch(apiBase + '/ask/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ question, memory, confirm, session_id: sessionId }),
    signal,
  })
  if (!stream.ok) return read<Run>(stream)
  const reader = stream.body?.getReader()
  if (!reader) throw new Error('浏览器未提供事件流。')
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      pending += decoder.decode(value, { stream: !done })
      const frames = pending.split(/\r?\n\r?\n/)
      pending = frames.pop() || ''
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/)
        const kind = lines
          .find((l) => l.startsWith('event:'))
          ?.slice(6)
          .trim()
        const content = lines
          .filter((l) => l.startsWith('data:'))
          .map((l) => l.slice(5).trimStart())
          .join('\n')
        if (!content) continue
        if (kind === 'stage') onStage(JSON.parse(content))
        if (kind === 'result') return JSON.parse(content)
      }
      if (done) break
    }
    throw new Error('连接提前结束，未收到完整查询结果。')
  } finally {
    reader.releaseLock()
  }
}
