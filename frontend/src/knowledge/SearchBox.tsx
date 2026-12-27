import { useRef } from 'react'
import { Search, X } from 'lucide-react'

export function SearchBox({
  value,
  onChange,
  label,
}: {
  value: string
  onChange: (next: string) => void
  label: string
}) {
  const field = useRef<HTMLInputElement>(null)
  function clear() {
    onChange('')
    field.current?.focus()
  }
  return (
    <div className="kn-search">
      <Search aria-hidden size={16} />
      <input
        ref={field}
        type="text"
        role="searchbox"
        className="field"
        aria-label={label}
        placeholder={label}
        autoComplete="off"
        value={value}
        maxLength={160}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && value) clear()
        }}
      />
      {value && (
        <button type="button" aria-label="清空搜索" className="icon-btn" onClick={clear}>
          <X aria-hidden size={15} />
        </button>
      )}
    </div>
  )
}
