import { useEffect, useId, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { BookOpen, BrainCircuit, Workflow } from 'lucide-react'
import type { Example, Experience, Metric, Source, TableMeta } from '../domain'
import { MetricBrowser } from './MetricBrowser'
import { SchemaBrowser } from './SchemaBrowser'
import { MemoryBrowser } from './MemoryBrowser'
import './knowledge.css'

type Tab = 'metrics' | 'schema' | 'memory'

interface KnowledgeProps {
  metrics: Metric[]
  tables: TableMeta[]
  memories: Experience[]
  source: Source
  onForget: (id: string) => Promise<void>
  onAsk: (question: string) => void
  initialTab?: Tab
  replays?: Example[]
}

export default function Knowledge({
  metrics,
  tables,
  memories,
  source,
  onForget,
  onAsk,
  initialTab = 'metrics',
  replays = [],
}: KnowledgeProps) {
  const [tab, setTab] = useState<Tab>(initialTab)
  const [table, setTable] = useState('orders')
  const prefix = useId()
  const tabs = [
    { name: 'metrics', title: '指标口径', icon: BookOpen, count: metrics.length },
    { name: 'schema', title: '表关系', icon: Workflow, count: tables.length },
    { name: 'memory', title: '长期记忆', icon: BrainCircuit, count: memories.length },
  ] as const

  useEffect(() => {
    setTab(initialTab)
  }, [initialTab])

  function select(next: Tab) {
    setTab(next)
    const hash = next === 'metrics' ? '#/knowledge' : '#/knowledge?tab=' + next
    if (location.hash !== hash) location.hash = hash
    document.getElementById(prefix + next)?.focus()
  }

  function onKey(event: KeyboardEvent, index: number) {
    const target: Record<string, number> = {
      ArrowLeft: (index - 1 + tabs.length) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }
    if (target[event.key] !== undefined) {
      event.preventDefault()
      select(tabs[target[event.key]].name)
    }
  }

  function inspect(name: string) {
    setTable(name)
    select('schema')
  }

  return (
    <div className="kn">
      <div className="kn-heading">
        <h1>口径与记忆</h1>
        <p>核对指标算法、追踪数据来源，管理已确认的查询经验。</p>
      </div>
      <div className="kn-tabs" role="tablist" aria-label="口径与记忆">
        {tabs.map(({ name, icon: Icon, title, count }, index) => (
          <button
            key={name}
            type="button"
            role="tab"
            id={prefix + name}
            aria-controls={prefix + name + '-pane'}
            aria-selected={tab === name}
            tabIndex={tab === name ? 0 : -1}
            onKeyDown={(event) => onKey(event, index)}
            onClick={() => select(name)}
          >
            <Icon size={16} aria-hidden />
            {title}
            <span>{count}</span>
          </button>
        ))}
      </div>
      <section
        role="tabpanel"
        id={prefix + 'metrics-pane'}
        aria-labelledby={prefix + 'metrics'}
        hidden={tab !== 'metrics'}
      >
        <MetricBrowser
          metrics={metrics}
          tables={tables}
          source={source}
          replays={replays}
          onAsk={onAsk}
          onInspect={inspect}
        />
      </section>
      <section
        role="tabpanel"
        id={prefix + 'schema-pane'}
        aria-labelledby={prefix + 'schema'}
        hidden={tab !== 'schema'}
      >
        {tab === 'schema' && <SchemaBrowser tables={tables} table={table} onSelect={setTable} />}
      </section>
      <section
        role="tabpanel"
        id={prefix + 'memory-pane'}
        aria-labelledby={prefix + 'memory'}
        hidden={tab !== 'memory'}
      >
        {tab === 'memory' && (
          <MemoryBrowser
            key={source}
            memories={memories}
            metrics={metrics}
            source={source}
            onAsk={onAsk}
            onForget={onForget}
          />
        )}
      </section>
    </div>
  )
}
