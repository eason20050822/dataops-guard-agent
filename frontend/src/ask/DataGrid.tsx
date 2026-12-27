import { useMemo, useState } from 'react'
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react'
import type { Row, Scalar } from '../domain'
import { displayName, numeric } from '../format'

function text(value: Scalar, key: string) {
  if (value === null) return '—'
  if (typeof value === 'string') return value
  if (/率$|占比$/.test(key)) return numeric(value, 2) + '%'
  if (/变化\(百分点\)$/.test(key)) return numeric(value, 2)
  return numeric(value, /GMV|额|价|毛利|平均|满意度/.test(key) || !Number.isInteger(value) ? 2 : 0)
}

export default function DataGrid({ rows }: { rows: Row[] }) {
  const [sort, setSort] = useState({ key: '', direction: 1 })
  const list = useMemo(() => {
    const { key, direction } = sort
    if (!key) return rows
    return [...rows].sort((a, b) => {
      const x = a[key],
        y = b[key]
      return (
        direction *
        (typeof x === 'number' && typeof y === 'number'
          ? x - y
          : String(x ?? '').localeCompare(String(y ?? ''), 'zh-CN'))
      )
    })
  }, [rows, sort])
  if (!rows.length) return <div className="bi-empty">暂无可展示的行</div>
  const columns = Object.keys(rows[0])
  const batch = columns[0] === 'SKU' && columns[1] === '批次'
  return (
    <div
      className={batch ? 'data-grid batch-grid' : 'data-grid'}
      tabIndex={0}
      role="region"
      aria-label="可排序的查询数据"
    >
      <table>
        <thead>
          <tr>
            {columns.map((key) => {
              const Icon =
                sort.key !== key ? ChevronsUpDown : sort.direction === 1 ? ArrowUp : ArrowDown
              return (
                <th
                  key={key}
                  aria-sort={
                    sort.key !== key ? 'none' : sort.direction === 1 ? 'ascending' : 'descending'
                  }
                >
                  <button
                    onClick={() =>
                      setSort({ key, direction: sort.key === key ? -sort.direction : 1 })
                    }
                  >
                    {displayName(key)} <Icon size={12} />
                  </button>
                  {batch && key === 'SKU' && (
                    <button
                      className="pin-extra"
                      onClick={() =>
                        setSort({ key: '批次', direction: sort.key === '批次' ? -sort.direction : 1 })
                      }
                      aria-label="按批次排序"
                    >
                      批次{' '}
                      {sort.key === '批次' ? (
                        sort.direction === 1 ? (
                          <ArrowUp size={12} />
                        ) : (
                          <ArrowDown size={12} />
                        )
                      ) : (
                        <ChevronsUpDown size={12} />
                      )}
                    </button>
                  )}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {list.map((r, i) => (
            <tr key={i}>
              {columns.map((k) => (
                <td key={k}>
                  {text(r[k], k)}
                  {batch && k === 'SKU' && (
                    <span className="pin-extra">{text(r['批次'], '批次')}</span>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
