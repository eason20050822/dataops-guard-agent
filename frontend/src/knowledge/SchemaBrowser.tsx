import { useRef, useState } from 'react'
import { ArrowDown, ArrowRight, Database, KeyRound, Link2, ShieldCheck, Workflow } from 'lucide-react'
import type { TableMeta } from '../domain'
import { foreignKeys, Relations } from './Relations'

interface Props {
  tables: TableMeta[]
  table: string
  onSelect: (name: string) => void
}

function Columns({ active, onSelect }: { active: TableMeta; onSelect: Props['onSelect'] }) {
  return (
    <div className="kn-field-list" aria-label="字段结构">
      {active.columns.map((field) => (
        <div className="kn-field" key={field.name}>
          <div className="kn-field-id">
            <code>{field.name}</code>
            {field.primary && (
              <span className="kn-key">
                <KeyRound size={12} aria-hidden />
                主键
              </span>
            )}
            {field.references && (
              <span className="kn-key kn-fk">
                <Link2 size={12} aria-hidden />
                外键
              </span>
            )}
          </div>
          <span className="kn-type">{field.type}</span>
          <span className="kn-field-desc">{field.description}</span>
          {field.references && (
            <button
              className="kn-link kn-field-target"
              type="button"
              onClick={() => onSelect(field.references!.split('.')[0])}
            >
              <ArrowRight size={13} aria-hidden />
              {field.references}
            </button>
          )}
        </div>
      ))}
    </div>
  )
}

function Samples({ active }: { active: TableMeta }) {
  if (!active.sample.length) return <p className="kn-no-sample">当前表没有可展示的样本。</p>
  return (
    <div className="kn-samples" role="region" aria-label={active.label + '样本数据'} tabIndex={0}>
      <table>
        <thead>
          <tr>
            {active.columns.map((field) => (
              <th key={field.name} scope="col" title={field.description}>
                {field.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {active.sample.map((sample, index) => (
            <tr key={index}>
              {active.columns.map((field) => (
                <td key={field.name}>{sample[field.name] ?? <span className="muted">NULL</span>}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function SchemaBrowser({ tables, table, onSelect }: Props) {
  const [view, setView] = useState<'columns' | 'samples'>('columns')
  const details = useRef<HTMLElement>(null)
  const active = tables.find((t) => t.name === table) ?? tables[0]
  const links = foreignKeys(tables)
  if (!active) {
    return (
      <div className="kn-empty surface">
        <Database size={26} />
        <h2>暂未取得表结构</h2>
      </div>
    )
  }
  const neighbors = links.filter((key) => key.from === active.name || key.to === active.name)
  function focusDetails() {
    details.current?.focus({ preventScroll: true })
    details.current?.scrollIntoView({ block: 'start', inline: 'nearest' })
  }
  function followReference(name: string) {
    onSelect(name)
    // The old foreign key may disappear entirely in the destination table.
    requestAnimationFrame(focusDetails)
  }
  return (
    <div className="kn-schema">
      <section className="kn-map-panel surface">
        <header className="kn-line">
          <h2>
            <Workflow size={17} aria-hidden />
            数仓关系图
          </h2>
          <span>
            {tables.length} 张表
            <span aria-hidden> · </span>
            {links.length} 条外键
            <span aria-hidden> · </span>
            {tables.reduce((n, t) => n + t.count, 0).toLocaleString('zh-CN')} 行
          </span>
        </header>
        <Relations tables={tables} active={active.name} links={links} onSelect={onSelect} />
        <footer>
          <span>
            <ArrowRight size={15} aria-hidden />
            箭头指向被引用的表
          </span>
          <span>
            <ShieldCheck size={15} aria-hidden />
            仅展示公开字段
          </span>
          <button className="kn-link kn-goto" type="button" onClick={focusDetails}>
            查看{active.label}表详情
            <ArrowDown size={14} aria-hidden />
          </button>
        </footer>
      </section>
      <article ref={details} tabIndex={-1} className="kn-table surface" aria-label="数据表详情">
        <header>
          <div className="kn-line">
            <h2 aria-live="polite">
              {active.label}
              <code>{active.name}</code>
            </h2>
            <div className="kn-segments" role="group" aria-label="数据表视图">
              <button
                type="button"
                onClick={() => setView('columns')}
                aria-pressed={view === 'columns'}
              >
                字段结构 <span>{active.columns.length}</span>
              </button>
              <button
                type="button"
                onClick={() => setView('samples')}
                aria-pressed={view === 'samples'}
              >
                样本数据 <span>{active.sample.length}</span>
              </button>
            </div>
          </div>
          <p>{active.grain}</p>
          {neighbors.length > 0 && (
            <div className="kn-wrap">
              {neighbors.map(({ from, column, to, target }) => (
                <button
                  type="button"
                  className="kn-join"
                  key={from + '.' + column}
                  onClick={() => followReference(active.name === to ? from : to)}
                  title={'查看' + (active.name === to ? from : to) + '表'}
                >
                  <code>
                    {from}.{column}
                  </code>
                  <ArrowRight size={13} aria-hidden />
                  <code>
                    {to}.{target}
                  </code>
                </button>
              ))}
            </div>
          )}
        </header>
        {view === 'columns' ? (
          <Columns active={active} onSelect={followReference} />
        ) : (
          <Samples active={active} />
        )}
      </article>
    </div>
  )
}
