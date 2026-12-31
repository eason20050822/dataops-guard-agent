"""Public evidence and immutable policy inputs. No query results are stored here."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Requirement(Record):
    key: str
    clause: str
    label: str
    # Fragments are declarative alternatives, never complete executable queries.
    alternatives: tuple[str, ...]
    scope: str = "fact"


class SemanticContract(Record):
    version: str = "3.0"
    metric: str
    title: str
    evidence: tuple[str, ...]
    inherited: tuple[str, ...] = ()
    reviewed_metric: str = ""
    grain: tuple[str, ...]
    required_tables: tuple[str, ...]
    allowed_tables: tuple[str, ...]
    forbidden_tables: tuple[str, ...]
    forbidden_columns: tuple[str, ...]
    window_column: str
    start: str
    end: str
    dimension: str
    limit: int
    ascending: bool
    # The verifier uses these scopes to keep left-side and right-side predicates separate.
    preserve: tuple[str, ...] = ()
    line_scope: bool = False
    requirements: tuple[Requirement, ...]


class Check(Record):
    key: str
    clause: str
    label: str
    state: Literal["pass", "fail", "warn"]
    expected: str
    observed: str = ""


class Change(Record):
    clause: str
    removed: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    # A removed typo is not a regression. Only previously satisfied obligations count.
    lost: tuple[str, ...] = ()


class Probe(Record):
    kind: Literal["fanout", "support", "enum", "date", "baseline"]
    state: Literal["ok", "multiplied", "invariant", "empty", "invalid", "inconclusive"]
    detail: str
    elapsed_ms: float = Field(ge=0)
    joined: int | None = None
    distinct_keys: int | None = None
    factor: float | None = None
    candidates: tuple[str, ...] = ()


class Attempt(Record):
    index: int
    sql: str = ""
    checks: tuple[Check, ...] = ()
    changes: tuple[Change, ...] = ()
    probes: tuple[Probe, ...] = ()
    status: Literal[
        "preview", "syntax", "semantic", "probe", "execution", "empty", "accepted", "duplicate"
    ]
    diagnostic: str = ""
    # Parallel probe duration and wait after the business SELECT are different costs.
    probe_ms: float = 0.0
    wait_ms: float = 0.0


class ContractAudit(Record):
    contract: SemanticContract
    strategy: Literal["ast", "full"] = "full"
    attempts: tuple[Attempt, ...] = ()
