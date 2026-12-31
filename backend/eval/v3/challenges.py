"""Hand-written fault injections for the teaching UI. They never count towards EX."""

from pathlib import Path

from backend.agent.grounding import ground
from backend.contracts.compiler import compile_contract
from backend.contracts.models import ContractAudit
from backend.contracts.runtime import ContractRunner
from backend.guardrails import execute_readonly

_ORDERS = " FROM orders o JOIN users u ON u.user_id=o.user_id "
_MATCH = " WHERE o.status='paid' AND u.is_test=0 AND u.region='华东' "
_MONEY = "SELECT ROUND(SUM(o.paid_amount), 2) AS 实付GMV"
_QUARTER = " AND o.order_date BETWEEN '2025-10-01' AND '2025-12-31'"
_ITEMS = "order_items i JOIN products p ON p.product_id=i.product_id"
_DOUBLE = (
    _MONEY
    + _ORDERS
    + "JOIN "
    + _ITEMS.replace("order_items i", "order_items i ON i.order_id=o.order_id")
    + _MATCH
    + _QUARTER
    + " AND p.category='数码'"
)
_ONCE = (
    _MONEY
    + _ORDERS
    + _MATCH
    + _QUARTER
    + f" AND EXISTS (SELECT 1 FROM {_ITEMS} WHERE i.order_id=o.order_id AND p.category='数码')"
)
_NET = (
    "SELECT u.channel AS 渠道, ROUND(SUM(o.paid_amount-COALESCE(r.amount,0)),2) AS 净GMV"
    + _ORDERS
    + "LEFT JOIN refunds r ON r.order_id=o.order_id"
    + _MATCH
    + "AND o.order_date BETWEEN '2024-04-01' AND '2024-06-30' GROUP BY u.channel"
)
_DRIFT = (
    "SELECT u.region AS 区域, ROUND(SUM(o.paid_amount),2) AS 金额"
    + _ORDERS
    + "WHERE o.status='paid' AND u.region='华东' GROUP BY u.region"
)
_ENUM = (
    "SELECT COUNT(*) AS 支付订单数"
    + _ORDERS
    + "WHERE o.status='paid' AND u.is_test=0 AND u.region='西部' AND u.channel='推荐' "
    + "AND o.order_date BETWEEN '2025-04-01' AND '2025-06-30'"
)
_ZERO = (
    "SELECT COUNT(*) AS 支付订单数"
    + _ORDERS
    + _MATCH
    + "AND o.order_date BETWEEN '2025-01-01' AND '2025-12-31' "
    + "AND CAST(ROUND(o.paid_amount*100) AS INTEGER)>10000000"
)
FIXTURES = (
    (
        "grain",
        "重复计入整单",
        "2025 Q4 华东包含数码品类的订单整单实付 GMV",
        (
            _DOUBLE,
            _DOUBLE.replace("SUM(o.", "SUM(DISTINCT o."),
            _ONCE,
        ),
    ),
    (
        "drift",
        "改写丢了条件",
        "2024 Q2 华东按渠道净 GMV",
        (
            _NET.replace("o.paid_amount", "o.payment_value"),
            _DRIFT,
            _NET,
        ),
    ),
    (
        "typo",
        "假空集",
        "2025 Q2 西部推荐渠道支付订单数",
        (
            _ENUM.replace("推荐", "推介").replace("2025-04-01", "2025/04/01"),
            _ENUM,
        ),
    ),
    ("zero", "真实零值", "2025 年华东单笔实付金额超过 100000 元的支付订单数", (_ZERO,)),
)


def untimed(obj):
    """Portable presentation of a deterministic lab or offline replay, never the raw archive."""
    if isinstance(obj, list):
        return [untimed(x) for x in obj]
    if isinstance(obj, dict):
        return {
            k: untimed(v) for k, v in obj.items() if k not in {"probe_ms", "wait_ms", "elapsed_ms"}
        }
    return obj


def challenges(path: Path) -> list[dict]:
    cases = []
    for key, title, question, candidates in FIXTURES:
        contract = compile_contract(ground(question, []))
        audit = ContractAudit(contract=contract)
        runner = ContractRunner(path, audit)
        result = runner.execute(candidates[0], lambda _sql, _hint, n, seq=candidates: seq[n])
        if len(runner.attempts) != len(candidates):
            raise ValueError(f"Missing rejection in {key}")
        cases.append(
            {
                "id": key,
                "title": title,
                "question": question,
                "source": "handwritten",
                "audit": untimed(runner.audit.model_dump(mode="json")),
                "rows": result.rows,
                # These two fixed, public aggregates are measured separately to show
                # why SUM(DISTINCT amount) also gives the wrong business answer.
                "counterfactuals": [execute_readonly(path, q)[0]["实付GMV"] for q in candidates[:2]]
                if key == "grain"
                else [],
            }
        )
    return cases
