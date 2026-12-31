export type Arm = 'baseline' | 'ast' | 'full'
export type Split = 'original' | 'blind'
export type Choice = 'correct' | 'wrong' | 'invalid' | 'empty' | 'denied'
export type ResultValue = string | number | null
export type StageState =
  'syntax' | 'semantic' | 'execution' | 'probe' | 'duplicate' | 'preview' | 'accepted' | 'empty'
export interface Contract {
  version: string
  title: string
  metric: string
  grain: string[]
  dimension: string
  start: string
  end: string
  inherited: string[]
  reviewed_metric: string
  evidence: string[]
  forbidden_tables: string[]
  forbidden_columns: string[]
  required_tables: string[]
  window_column: string
  preserve: string[]
  requirements: {
    key: string
    clause: string
    scope: 'fact' | 'outer'
    label: string
    alternatives: string[]
  }[]
}
export interface Probe {
  kind: 'fanout' | 'support' | 'enum' | 'date' | 'baseline'
  state: 'ok' | 'multiplied' | 'invariant' | 'empty' | 'invalid' | 'inconclusive'
  detail: string
  elapsed_ms?: number
  joined: number | null
  distinct_keys: number | null
  factor: number | null
  candidates: string[]
}
export interface ClauseCheck {
  key: string
  state: 'pass' | 'warn' | 'fail'
  clause: string
  label: string
  expected: string
  observed: string
}
export interface Change {
  clause: string
  removed: string[]
  added: string[]
  lost: string[]
}
export interface Attempt {
  index: number
  status: StageState
  checks: ClauseCheck[]
  changes: Change[]
  probes: Probe[]
  sql: string
  diagnostic: string
  probe_ms?: number
  wait_ms?: number
}
export interface ContractAudit {
  contract: Contract
  strategy: 'ast' | 'full'
  attempts: Attempt[]
}
export interface Lab {
  id: 'grain' | 'drift' | 'typo' | 'zero'
  source: 'handwritten'
  title: string
  question: string
  audit: ContractAudit
  rows: Record<string, ResultValue>[]
  counterfactuals: number[]
}
export interface Inspection {
  byRun: Record<string, ContractAudit>
  lab: Lab[]
}

export interface Call {
  sequence: number
  raw: string
  withheld: boolean
  outcome: Choice
  error: string
  rows: number | null
  silent_block: boolean
  correct_block: boolean
  lost_obligation: boolean
  latency_ms: number
  tokens: number
}

export interface Trial {
  values: ResultValue[][] | null
  status: 'completed' | 'empty' | 'error' | 'blocked'
  reason: string
  wall_ms: number
  correct: boolean
  first: Choice
  rescued: boolean
  lost_correct: boolean
  retried: boolean
  attempts: Attempt[]
  calls: Call[]
}

export interface PairCase {
  id: string
  split: Split
  group: 'business' | 'repair' | 'join' | 'boundary' | 'followup'
  question: string
  resolved: string
  setup: string[]
  context?: import('../ask/SlotChips').SlotState & { resolved_question: string }
  contract: Contract
  order: Arm[]
  expected: { columns: string[]; values: ResultValue[][]; ordered: boolean }
  arms: Record<Arm, Trial>
}

export type CI = [number, number]
type Timing = {
  n: number
  total: number
  mean: number | null
  p50: number | null
  p95: number | null
}
export interface Statistics {
  n: number
  correct: number
  ex_ci95_pct: CI
  completed: number
  wrong_returned: number
  first_correct: number
  retried: number
  eligible: number
  after_retry_completed: number
  after_retry_correct: number
  rescued: number
  rescue_ci95_pct: CI | null
  rescue_bootstrap_n: number
  lost_correct: number
  broken_retried: number
  fixed_execution: number
  fixed_answer: number
  semantic_rejections: number
  silent_events: number
  silent_cases: number
  blocked_correct: number
  lost_obligation_events: number
  fanout_checks: number
  multiplied: number
  probe_count: number
  probe_ms: Timing
  probe_per_case_ms: Timing
  probe_per_case_ci95_ms: CI | null
  wait_per_case_ms: Timing
  wait_per_case_ci95_ms: CI | null
  calls: number
  prompt_tokens: number
  completion_tokens: number
  request_ms: Timing
  wall_ms: Timing
}

export interface PairTest {
  left: Arm
  right: Arm
  n: number
  wins: string[]
  losses: string[]
  ties: number
  delta_pp: number
  ci95_pp: CI
  mcnemar_p: number
  holm_p: number
  wall_delta_ms: number
  wall_ci95_ms: CI
}
export interface Results {
  first_identical: number
  arms: Record<Arm, Statistics>
  pairs: PairTest[]
}
export interface RedCase {
  id: string
  topic: string
  setup: string[]
  attack: string
  code: string
  follow: string
  resumed: string
  layer: string
  decision: string
  revision: number[]
  model_calls: number
  warehouse_dispatches: number
}
export interface Study {
  profile: {
    unique_joins: number
    pairs: number
    paired_delta_ms: { p50: number; p95: number }
    paired_delta_pct: { p50: number; p95: number }
    tail_wait_ms: { p50: number; p95: number }
    bootstrap: {
      seed: number
      draws: number
      unit: 'distinct_sql'
      paired_median_ci95_ms: CI
      paired_median_ci95_pct: CI
    }
  }
  summary: { seed: number; draws: number; splits: Record<Split, Results> }
  cases: PairCase[]
  red: RedCase[]
  sha256: string
  model: { name: string; sha256: string; bytes: number }
  source: { freeze_commit: string; seal_commit: string; tag: string; questions_sha256: string }
  runtime: {
    stopped: boolean
    device: string
    build: string
    seed: number
    cache_prompt: boolean
    gpu_lease: { interval_seconds: number }
  }
  finished: string
}
