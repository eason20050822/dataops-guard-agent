import { useId } from 'react'
import type { CSSProperties } from 'react'
import { Database, Table2 } from 'lucide-react'
import type { TableMeta } from '../domain'

// Coordinates describe the known warehouse layout only. Every visible node,
// connection, record count and field name comes from the active schema.
type Point = [x: number, y: number]
type Layout = Record<string, Point>
const wide: Layout = {
  users: [115, 52],
  campaigns: [115, 252],
  orders: [370, 152],
  refunds: [625, 52],
  order_items: [625, 152],
  support_tickets: [625, 252],
  products: [880, 152],
  daily_traffic: [880, 252],
}
const tall: Layout = {
  users: [96, 50],
  campaigns: [304, 50],
  orders: [200, 166],
  refunds: [96, 282],
  support_tickets: [304, 282],
  order_items: [200, 398],
  products: [96, 514],
  daily_traffic: [304, 514],
}

interface Link {
  from: string
  to: string
  column: string
  target: string
}

export function foreignKeys(tables: TableMeta[]): Link[] {
  const keys: Link[] = []
  for (const table of tables) {
    for (const column of table.columns) {
      if (!column.references) continue
      const [to, target] = column.references.split('.')
      if (!tables.some((item) => item.name === to)) continue
      keys.push({ from: table.name, to, column: column.name, target })
    }
  }
  return keys
}

function edge(link: Link, vertical: boolean) {
  const { from, to } = link
  const layout = vertical ? tall : wide
  const [x1, y1] = layout[from]
  const [x2, y2] = layout[to]
  if (vertical) {
    const direction = Math.sign(y2 - y1)
    const offset = Math.sign(x2 - x1) * 40
    const start = x1 + (from === 'orders' ? offset : 0)
    const end = x2 - (to === 'orders' ? offset : 0)
    const mid = (y1 + y2) / 2
    return (
      'M' +
      start +
      ' ' +
      (y1 + direction * 42) +
      ' C' +
      start +
      ' ' +
      mid +
      ' ' +
      end +
      ' ' +
      mid +
      ' ' +
      end +
      ' ' +
      (y2 - direction * 43)
    )
  }
  const direction = Math.sign(x2 - x1)
  const offset = Math.sign(y2 - y1) * 21
  const start = y1 + (from === 'orders' ? offset : 0)
  const end = y2 - (to === 'orders' ? offset : 0)
  const mid = (x1 + x2) / 2
  return (
    'M' +
    (x1 + direction * 105) +
    ' ' +
    start +
    ' C' +
    mid +
    ' ' +
    start +
    ' ' +
    mid +
    ' ' +
    end +
    ' ' +
    (x2 - direction * 107) +
    ' ' +
    end
  )
}

function Lines({ links, active, vertical }: { links: Link[]; active: string; vertical: boolean }) {
  const marker = useId().replace(/[^a-z0-9]/gi, '')
  return (
    <svg
      className={vertical ? 'kn-map-tall' : 'kn-map-wide'}
      viewBox={vertical ? '0 0 400 564' : '0 0 1000 304'}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <defs>
        {['dim', 'lit'].map((state) => (
          <marker
            key={state}
            id={marker + state}
            orient="auto"
            markerUnits="userSpaceOnUse"
            markerWidth="8"
            markerHeight="10"
            refX="7"
            refY="5"
          >
            <path d="M0 0 L8 5 L0 10Z" fill={state === 'lit' ? 'var(--accent)' : 'var(--faint)'} />
          </marker>
        ))}
      </defs>
      {links.map((link) => {
        if (!wide[link.from] || !wide[link.to]) return null
        const lit = active === link.from || active === link.to
        return (
          <path
            key={link.from + '.' + link.column}
            d={edge(link, vertical)}
            stroke={lit ? 'var(--accent)' : 'var(--faint)'}
            strokeWidth={lit ? 1.6 : 1.2}
            markerEnd={'url(#' + marker + (lit ? 'lit' : 'dim') + ')'}
            vectorEffect="non-scaling-stroke"
          />
        )
      })}
    </svg>
  )
}

function nodeStyle(name: string): CSSProperties {
  return {
    '--wide-x': wide[name][0] / 10 + '%',
    '--wide-y': wide[name][1] + 'px',
    '--tall-x': tall[name][0] / 4 + '%',
    '--tall-y': tall[name][1] + 'px',
  } as CSSProperties
}

interface Props {
  tables: TableMeta[]
  active: string
  links: Link[]
  onSelect: (name: string) => void
}

export function Relations({ tables, active, links, onSelect }: Props) {
  return (
    <div className="kn-map" role="group" aria-label="实体关系图">
      <Lines links={links} active={active} vertical={false} />
      <Lines links={links} active={active} vertical />
      {tables
        .filter((t) => wide[t.name])
        .map((table) => {
          const related = links.filter((link) => link.from === table.name || link.to === table.name)
          const adjacent = related.some((link) => link.from === active || link.to === active)
          const Icon = related.length ? Table2 : Database
          return (
            <button
              type="button"
              className="kn-node"
              style={nodeStyle(table.name)}
              key={table.name}
              aria-pressed={table.name === active}
              data-adjacent={adjacent}
              data-independent={related.length === 0}
              onClick={() => onSelect(table.name)}
              title={table.grain}
            >
              <strong>
                <Icon size={14} aria-hidden />
                {table.label}
                {!related.length && <span>独立</span>}
              </strong>
              <code>{table.name}</code>
              <small>{table.count.toLocaleString('zh-CN')} 行</small>
            </button>
          )
        })}
    </div>
  )
}
