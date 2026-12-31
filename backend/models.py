"""Public data contract for SSE, API responses, offline replays and the evaluator."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.contracts.models import ContractAudit

Scalar = str | int | float | None
Row = dict[str, Scalar]
StageKey = Literal[
    "INTENT_AND_SECURITY_GATE",
    "SCHEMA_AND_METRIC_RAG",
    "SQL_GEN_AND_GUARDRAIL",
    "EXEC_AND_SELF_HEAL",
    "PYTHON_ANALYSIS_AND_VIZ",
]
STAGES: tuple[StageKey, ...] = (
    "INTENT_AND_SECURITY_GATE",
    "SCHEMA_AND_METRIC_RAG",
    "SQL_GEN_AND_GUARDRAIL",
    "EXEC_AND_SELF_HEAL",
    "PYTHON_ANALYSIS_AND_VIZ",
)
STAGE_TITLES = ("意图与权限", "口径与表关联", "SQL 与安全审查", "执行与自愈", "统计分析与可视化")


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Ask(Contract):
    question: str = Field(min_length=1, max_length=16384)
    memory: bool = True
    confirm: bool = False
    session_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,80}$")


class ConversationTrace(Contract):
    session_id: str | None
    resolved_question: str
    base_revision: int = 0
    revision: int = 0
    committed: bool = False
    stale: bool = False
    compare_tests: bool = False
    referenced_entity: str = Field("", exclude_if=lambda value: not value)
    slots: dict[str, str] = Field(default_factory=dict)
    inherited_slots: list[str] = Field(default_factory=list)
    overridden_slots: list[str] = Field(default_factory=list)
    cleared_slots: list[str] = Field(default_factory=list)


class Feedback(Contract):
    run_id: str = Field(pattern="^[a-f0-9]{32}$")
    kind: Literal["like", "correction"]
    sql: str | None = Field(None, max_length=8000)
    note: str = Field("", max_length=500)
    term: str = Field("", max_length=12)
    metric_id: str = Field("", max_length=48)


class Stage(Contract):
    key: StageKey
    label: str
    status: Literal["ok", "blocked", "pending", "error", "clarify"]
    detail: str
    elapsed_ms: float


class Metric(Contract):
    id: str
    title: str
    definition: str
    formula: str
    pitfall: str
    aliases: list[str]
    tables: list[str]
    category: str


class Match(Metric):
    score: float
    bm25: float
    cosine: float
    rrf: float = 0
    phrase_bonus: float = 0
    facet_bonus: float = 0


class Experience(Contract):
    id: str
    question: str
    sql: str
    note: str
    kind: Literal["like", "correction"]
    created_at: str
    score: float = 0
    used: bool = False
    term: str = ""
    metric_id: str = ""


class Audit(Contract):
    id: str
    run_id: str
    created_at: str
    decision: Literal["allow", "block", "pending", "error", "clarify"]
    layer: Literal["intent", "sql", "pii", "database", "policy", "model"]
    code: str
    message: str
    fingerprint: str


class Repair(Contract):
    attempt: int
    reason: str
    change: str
    succeeded: bool


class Chart(Contract):
    type: Literal["line", "bar", "pie", "table"]
    x: str = ""
    series: list[str] = Field(default_factory=list)
    unit: str = ""
    title: str = ""


class Indicator(Contract):
    label: str
    value: Scalar
    unit: str = ""
    delta: float | None = None
    delta_unit: str = "%"
    hint: str = ""


class Drill(Contract):
    title: str
    sql: str
    rows: list[Row]
    chart: Chart
    insight: str = ""


class NetBridge(Contract):
    """Signed cash-flow effects in cents, before any display rounding."""

    prior: str
    current: str
    opening_cents: int
    paid_change_cents: int
    refund_effect_cents: int
    closing_cents: int
    change_cents: int


class BatchStats(Contract):
    batch: str
    orders: int = Field(gt=0)
    refunded: int = Field(ge=0)
    delayed: int = Field(ge=0)
    refund_rate: float = Field(ge=0, le=100)
    delay_rate: float = Field(ge=0, le=100)
    mean_days: float = Field(ge=0)


class BatchComparison(Contract):
    sku: str
    focus: BatchStats
    peer: BatchStats
    refund_gap_pp: float
    delay_gap_pp: float
    delivery_gap_days: float


class Analysis(Contract):
    chart: Chart = Field(default_factory=lambda: Chart(type="table"))
    indicators: list[Indicator] = Field(default_factory=list)
    summary: str = ""
    actions: list[str] = Field(default_factory=list)
    caveat: str = ""
    premise_note: str = ""
    bridge: NetBridge | None = None
    peer: BatchComparison | None = None


class Alternative(Contract):
    label: str
    question: str


class Run(Contract):
    id: str
    question: str
    conversation: ConversationTrace | None = Field(None, exclude_if=lambda v: v is None)
    contract_audit: ContractAudit | None = Field(None, exclude_if=lambda v: v is None)
    mode: Literal["local", "remote"]
    model: str
    status: Literal["completed", "blocked", "pending", "error", "clarify", "empty"] = "completed"
    stages: list[Stage] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    metrics: list[Match] = Field(default_factory=list)
    memories: list[Experience] = Field(default_factory=list)
    sql: str = ""
    rows: list[Row] = Field(default_factory=list)
    drills: list[Drill] = Field(default_factory=list)
    repairs: list[Repair] = Field(default_factory=list)
    analysis: Analysis = Field(default_factory=Analysis)
    audit: Audit | None = None
    message: str = ""
    alternatives: list[Alternative] = Field(
        default_factory=list, exclude_if=lambda values: not values
    )
    prompt_tokens: int = 0
    full_tokens: int = 0
    elapsed_ms: float = 0
    metric_id: str = ""
    period: str = ""
    dimension: str = ""
    truncated: bool = False
