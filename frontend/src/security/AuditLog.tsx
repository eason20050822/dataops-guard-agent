import { useState } from 'react'
import { ChevronDown, ClipboardList, LoaderCircle, RefreshCw } from 'lucide-react'
import type { Audit, Source } from '../domain'
import { decisions, layerName } from './result'

const stamp = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})

function AuditEntry({ item }: { item: Audit }) {
  const time = new Date(item.created_at)
  const readable = Number.isNaN(time.valueOf()) ? item.created_at : stamp.format(time)
  return (
    <details className="sec-log-row">
      <summary className="sec-log-grid">
        <time dateTime={item.created_at} className="mono">
          {readable}
        </time>
        <span className={`sec-log-badge ${item.decision}`}>{decisions[item.decision]}</span>
        <span className="sec-log-layer">{layerName(item.layer)}</span>
        <code>{item.code}</code>
        <code className="sec-log-fp">{item.fingerprint}</code>
        <ChevronDown size={15} className="sec-log-chevron" />
      </summary>
      <div className="sec-log-detail">
        <p>{item.message}</p>
        <span>
          请求编号 <code>{item.run_id}</code>
        </span>
        <span>
          审计编号 <code>{item.id}</code>
        </span>
        <span>
          请求指纹 <code>{item.fingerprint}</code>
        </span>
      </div>
    </details>
  )
}

interface Props {
  audits: Audit[]
  source: Source
  onRefresh: () => Promise<void>
  running: boolean
}

export default function AuditLog({ audits, source, onRefresh, running }: Props) {
  const [blockedOnly, setBlockedOnly] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState(false)
  const [limit, setLimit] = useState(6)
  const entries = blockedOnly ? audits.filter((item) => item.decision === 'block') : audits

  async function refresh() {
    setRefreshing(true)
    setRefreshError(false)
    try {
      await onRefresh()
    } catch {
      setRefreshError(true)
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <section className="surface sec-log" aria-label="审计记录">
      <header className="sec-log-header">
        <div>
          <h2>
            <ClipboardList size={17} />
            审计记录 <span className="mono">{entries.length}</span>
          </h2>
          <p>
            {source === 'demo'
              ? '展示本次会话的记录，时间为原始采集时间。'
              : '展示本机最近的审计决策，展开可核对请求编号。'}
          </p>
        </div>
        <div className="sec-log-controls">
          <label>
            <input
              type="checkbox"
              checked={blockedOnly}
              onChange={(event) => {
                setBlockedOnly(event.target.checked)
                setLimit(6)
              }}
            />
            只看拦截
          </label>
          {source === 'live' && (
            <button className="btn" type="button" onClick={refresh} disabled={refreshing || running}>
              {refreshing ? <LoaderCircle size={14} className="sec-spin" /> : <RefreshCw size={14} />}
              刷新
            </button>
          )}
        </div>
      </header>
      {refreshError && (
        <p className="sec-refresh-error" role="alert">
          更新审计记录失败，仍显示上次结果。请检查本机连接。
        </p>
      )}
      {entries.length > 0 ? (
        <>
          <div className="sec-log-grid sec-log-labels" aria-hidden="true">
            <span>时间</span>
            <span>决策</span>
            <span>检查层</span>
            <span>规则代码</span>
            <span className="sec-log-fp">请求指纹</span>
          </div>
          {entries.slice(0, limit).map((entry, index) => (
            <AuditEntry key={`${entry.id}:${index}`} item={entry} />
          ))}
          {entries.length > limit && (
            <button type="button" className="sec-log-more" onClick={() => setLimit((n) => n + 10)}>
              查看更多记录 <ChevronDown size={14} />
            </button>
          )}
        </>
      ) : (
        <p className="sec-log-empty">
          {blockedOnly ? '当前没有拦截记录。' : '完成一次演练后，可在这里核对决策与请求指纹。'}
        </p>
      )}
    </section>
  )
}
