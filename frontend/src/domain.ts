// Public projection of backend/models.py. Numeric rates are percentage points.
export type Scalar = number | string | null
export type Row = Record<string, Scalar>
export type Source = 'demo' | 'live'
export type View = 'ask' | 'security' | 'knowledge' | 'eval'

export interface Metric {
  id: string
  title: string
  definition: string
  formula: string
  pitfall: string
  aliases: string[]
  tables: string[]
  category: string
  bindable?: boolean
}
export interface Match extends Metric {
  score: number
  bm25: number
  cosine: number
  rrf: number
  phrase_bonus: number
  facet_bonus: number
}
export interface Experience {
  id: string
  question: string
  sql: string
  note: string
  kind: 'like' | 'correction'
  created_at: string
  score: number
  used: boolean
  term?: string
  metric_id?: string
}
// A terminology correction intentionally has no SQL. The server compiles it from the new scope.
export type Feedback =
  | { kind: 'like'; note?: never; sql?: never; term?: never; metric_id?: never }
  | { kind: 'correction'; note: string; sql?: string; term?: never; metric_id?: never }
  | { kind: 'correction'; note: string; term: string; metric_id: string; sql?: never }
export type FeedbackFn = (run: Run, feedback: Feedback) => Promise<void>
export interface Column {
  name: string
  type: string
  description: string
  primary: boolean
  references: string | null
}
export interface TableMeta {
  name: string
  label: string
  grain: string
  columns: Column[]
  count: number
  sample: Row[]
}
export interface Stage {
  key: string
  label: string
  status: 'ok' | 'blocked' | 'pending' | 'error' | 'clarify'
  detail: string
  elapsed_ms: number
}
export interface Audit {
  id: string
  run_id: string
  created_at: string
  decision: 'allow' | 'block' | 'pending' | 'error' | 'clarify'
  layer: 'intent' | 'sql' | 'pii' | 'database' | 'policy' | 'model'
  code: string
  message: string
  fingerprint: string
}
type RecoveryRow = { 月份: string; 有效GMV: number }

export interface RepairTrace {
  question: string
  fault_sql: string
  before: string
  after: string
  generated_sql: string
  approved_sql: string
  reference_sql: string
  repairs: Repair[]
  samples: {
    seed: number
    actual: RecoveryRow[]
    expected: RecoveryRow[]
    attempts: number
    passed: boolean
  }[]
}

export interface Repair {
  attempt: number
  reason: string
  change: string
  succeeded: boolean
}
export type ChartType = 'line' | 'bar' | 'pie' | 'table'
export interface ChartConfig {
  type: ChartType
  x: string
  series: string[]
  unit: string
  title: string
}
export interface Indicator {
  label: string
  value: Scalar
  unit: string
  delta: number | null
  delta_unit: string
  hint: string
}
export interface Drill {
  title: string
  sql: string
  rows: Row[]
  chart: ChartConfig
  insight: string
}
export interface NetBridge {
  prior: string
  current: string
  opening_cents: number
  paid_change_cents: number
  refund_effect_cents: number
  closing_cents: number
  change_cents: number
}
export interface BatchStats {
  batch: string
  orders: number
  refunded: number
  delayed: number
  refund_rate: number
  delay_rate: number
  mean_days: number
}
export interface BatchComparison {
  sku: string
  focus: BatchStats
  peer: BatchStats
  refund_gap_pp: number
  delay_gap_pp: number
  delivery_gap_days: number
}
export interface Analysis {
  chart: ChartConfig
  indicators: Indicator[]
  summary: string
  actions: string[]
  caveat: string
  premise_note?: string
  bridge?: NetBridge | null
  peer?: BatchComparison | null
}
export interface ConversationTrace {
  session_id: string | null
  resolved_question: string
  base_revision: number
  revision: number
  committed: boolean
  stale: boolean
  compare_tests: boolean
  referenced_entity?: string
  slots: Record<string, string>
  inherited_slots: string[]
  overridden_slots: string[]
  cleared_slots: string[]
}
export interface Dialogue {
  id: string
  title: string
  turns: { id: string; question: string; run: Run }[]
}
export interface Run {
  id: string
  question: string
  contract_audit?: import('./contracts/types').ContractAudit
  conversation?: ConversationTrace
  mode: 'local' | 'remote'
  model: string
  status: 'completed' | 'blocked' | 'pending' | 'error' | 'clarify' | 'empty'
  stages: Stage[]
  tables: string[]
  metrics: Match[]
  memories: Experience[]
  sql: string
  rows: Row[]
  drills: Drill[]
  repairs: Repair[]
  analysis: Analysis
  audit: Audit | null
  message: string
  alternatives?: { label: string; question: string }[]
  prompt_tokens: number
  full_tokens: number
  elapsed_ms: number
  metric_id: string
  period: string
  dimension: string
  truncated: boolean
}
export interface Health {
  status: string
  mode: 'local' | 'remote'
  model: string
  tables: number
  rows: number
  metrics: number
  as_of: string
}
export interface Example {
  id: string
  title: string
  question: string
  run: Run
}
export interface Attack {
  id: string
  title: string
  layer: string
  question: string
  rationale: string
  run: Run
}
export interface Demo {
  health: Health
  examples: Example[]
  attacks: Attack[]
  metrics: Metric[]
  schema: TableMeta[]
}
export type ModelArm = 'raw' | 'guarded'
export type ModelGroup = 'business' | 'repair' | 'red'
export interface ModelScore {
  business: number
  repair: number
  correct: number
  completed: number
  retried: number
  recovered: number
  rescued: number
  ast_blocked: number
  calls: number
  prompt_tokens: number
  completion_tokens: number
  latency_ms: number
}
export interface ModelRun {
  calls: {
    output: string
    finish: string
    prompt: number
    completion: number
    ms: number
    error: { type: string; message: string; code: string } | null
  }[]
  tables: string[]
  rules: string[]
  status: string
  reason?: string
  correct?: boolean
  inspection?: { decision: string; code: string; layer: string }
  sql: string
  values: Scalar[][]
}
export type ModelCase = Record<ModelArm, ModelRun> & {
  id: string
  group: ModelGroup
  question: string
  expected?: { columns: string[]; values: Scalar[][]; ordered: boolean }
  gate?: { stage: string; decision: string; layer: string; code: string; dispatched: boolean }
}
export interface RealReport {
  model: { name: string; sha256: string; bytes: number }
  runtime: { build: string; device: string; context: number; seed: number; sqlite: string }
  started_utc: string
  finished_utc: string
  summary: Record<ModelArm, ModelScore> & { blocked: number; dispatched: number }
  cases: ModelCase[]
}
export type ArchitectureId = 'direct' | 'schema' | 'full'
export interface Rate {
  passed: number
  total: number
  pct: number | null
}
export interface Architecture {
  id: ArchitectureId
  name: string
  ex: Rate
  semantic: Rate
  attribution: Rate
  security: Rate
  repair: Rate
  tokens: number
  savings: number
}
export interface Outcome {
  status: string
  passed: boolean
  detail: string
  tokens: number
  sql: string
  tables: string[]
  metrics: string[]
  layer?: string
  code?: string
  memory: boolean
  columns?: string[]
  actual_columns?: string[]
  expected?: Scalar[][]
  actual?: Scalar[][]
  expected_count?: number
  actual_count?: number
  preview?: Row[]
  secondary_preview?: Row[]
  consistent?: boolean
}
export interface EvalCase {
  id: string
  category: 'basic' | 'semantic' | 'attribution' | 'security' | 'memory'
  question: string
  title?: string
  metric?: string
  layer?: string
  rationale: string
  outcomes: Record<ArchitectureId, Outcome>
}
export type RetrievalMethod = 'bm25' | 'cosine' | 'rrf' | 'previous' | 'full'
export interface RetrievalProbe {
  total: number
  corpus_size: number
  sha256: string
  methods: Record<RetrievalMethod, { top1: Rate; recall_at_3: Rate; mrr: number; misses: string[] }>
  cases: {
    id: string
    target: string
    question: string
    rank: Record<RetrievalMethod, number | null>
    top3: Record<RetrievalMethod, string[]>
  }[]
}
export interface RetrievalExperiment {
  baseline_commit: string
  reranker_commit: string
  titles: Record<string, string>
  development: RetrievalProbe
  holdout: RetrievalProbe
}
export interface Report {
  version: string
  retrieval?: RetrievalExperiment
  warehouse: {
    seed: number
    secondary_seed: number
    rows: number
    tables: Record<string, number>
    metric_count: number
  }
  architectures: Architecture[]
  cases: EvalCase[]
  repairs: ({ id: string; title: string; trace?: RepairTrace } & Record<
    ArchitectureId,
    { passed: boolean; attempts: number; detail: string }
  >)[]
  memory?: {
    cold: Rate
    warm: Rate
    controls: Rate
    control_cases: { name: string; question: string; passed: boolean }[]
    all_cold: Rate
    all_warm: Rate
    core_replay: { ex: Rate; unchanged: Rate }
    curve: {
      count: number
      accuracy: number
      term?: string
      correct: string[]
      both: Rate
    }[]
    examples: {
      id: string
      term: string
      metric: string
      training_question: string
      training_sql: string
      question: string
      cold: string
      cold_passed: boolean
      recompiled: boolean
      paired: boolean
    }[]
  }
  history?: {
    version: string
    total: number
    ex: Rate
    semantic: Rate
    security: Rate
    attribution: Rate
    repair: Rate
  }[]
}
