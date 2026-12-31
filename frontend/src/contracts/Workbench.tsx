import { useEffect, useState } from 'react'
import { ArrowUpRight, FlaskConical, LoaderCircle } from 'lucide-react'
import Modal from '../Modal'
import { loadInspections, source } from '../client'
import type { Run } from '../domain'
import AuditView from './AuditView'
import type { Inspection, Lab } from './types'

function useInspections(enabled: boolean) {
  const [data, setData] = useState<Inspection>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!enabled) return
    let alive = true
    loadInspections()
      .then((result) => {
        if (alive) setData(result)
      })
      .catch(() => {
        if (alive) setFailed(true)
      })
    return () => {
      alive = false
    }
  }, [enabled])
  return { data, failed }
}

export function useRunAudit(run: Run) {
  const replay = source === 'demo' && run.model === 'deterministic-sql' && run.status === 'completed'
  const { data } = useInspections(replay)
  return run.contract_audit ?? (replay ? data?.byRun[run.id] : undefined)
}

const money = (n: number) =>
  n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

function Guide({ item }: { item: Lab }) {
  if (item.id === 'grain') {
    const [direct, unique] = item.counterfactuals
    const correct = Number(item.rows[0]['实付GMV'])
    return (
      <>
        <div className="ct-ledger">
          {['直接联表', '按金额去重', '按订单筛选'].map((label, i) => (
            <div key={label}>
              <span>{label}</span>
              <b>{money([direct, unique, correct][i])}</b>
            </div>
          ))}
        </div>
        <p>
          同一订单含多条数码明细，直接加总多算了 <strong>{money(direct - correct)} 元</strong>。
          金额相同的两笔订单也应分别计入。用 EXISTS 筛选订单后，每笔只计一次。
        </p>
      </>
    )
  }
  if (item.id === 'drift')
    return (
      <p>
        首答写错了金额列。第一次改写可以执行，却丢了日期、测试账号过滤和退款口径，还把渠道改成区域。切换
        SQL 版本检查逐项差异。
      </p>
    )
  if (item.id === 'typo')
    return (
      <p>
        把“推荐”误写成“推介”，同时混用了日期分隔符。COUNT 可以返回 0。修正两项后，原范围实际有{' '}
        <strong>{String(item.rows[0]['支付订单数'])} 单</strong>。
      </p>
    )
  return (
    <p>
      时间窗内有数据，经过全部条件筛选后确实是{' '}
      <strong>{String(item.rows[0]['支付订单数'])} 单</strong>
      。保留金额门槛和原始日期，不放宽筛选重试。
    </p>
  )
}

const labs: readonly Lab['id'][] = ['grain', 'drift', 'typo', 'zero']

/** A link can open the same example on Pages and file:// without resubmitting a question. */
export function useAuditLocation() {
  const [hash, setHash] = useState(() => location.hash)
  useEffect(() => {
    const sync = () => setHash(location.hash)
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])
  const [path, query] = hash.split('?')
  const params = new URLSearchParams(query)
  const active = labs.find((id) => id === params.get('lab'))
  function replace(next: URLSearchParams) {
    const suffix = next.toString()
    const target = (path || '#/ask') + (suffix ? '?' + suffix : '')
    // Keep focus, scroll position and any case link. No extra browser history entries per click.
    history.replaceState(history.state, '', target)
    setHash(target)
  }
  function choose(id?: Lab['id']) {
    const next = new URLSearchParams(params)
    if (id) next.set('lab', id)
    else next.delete('lab')
    replace(next)
  }
  return {
    params,
    replace,
    openLab: () => choose('grain'),
    dialog: active && <LabDialog active={active} choose={choose} study={path === '#/eval'} />,
  }
}

function LabDialog({
  active,
  choose,
  study,
}: {
  active: Lab['id']
  choose: (id?: Lab['id']) => void
  study: boolean
}) {
  const { data, failed } = useInspections(true)
  const item = data?.lab.find((entry) => entry.id === active)
  const onClose = () => choose()
  return (
    <Modal title="SQL 语义契约审计与自愈差分" wide onClose={onClose}>
      <div className="ct-lab">
        <div className="ct-source">
          <FlaskConical size={15} />
          <span>手写反例 · 合成数仓实跑 · 不计入 7B 成绩</span>
          {study ? (
            <button type="button" onClick={onClose}>
              返回本题
            </button>
          ) : (
            <a href="#/eval?tab=v3" onClick={onClose}>
              查看真机对照 <ArrowUpRight size={13} />
            </a>
          )}
        </div>
        {failed ? (
          <p role="alert">案例读取失败，请重新打开。</p>
        ) : !item ? (
          <p role="status">
            <LoaderCircle className="spin" size={16} /> 正在读取审计记录
          </p>
        ) : (
          <>
            <div className="ct-lab-nav" role="group" aria-label="选择审计反例">
              {data?.lab.map((c) => (
                <button
                  type="button"
                  key={c.id}
                  aria-pressed={c.id === active}
                  onClick={() => choose(c.id)}
                >
                  {c.title}
                </button>
              ))}
            </div>
            <section className="ct-guide">
              <h3>{item.question}</h3>
              <Guide item={item} />
            </section>
            <AuditView key={item.id} {...item.audit} initial={item.id === 'drift' ? 1 : 0} />
          </>
        )}
      </div>
    </Modal>
  )
}
