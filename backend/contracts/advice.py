"""Construct repair instructions from obligations, never from query results."""

from backend.contracts.compiler import REDUCED
from backend.contracts.models import Probe, SemanticContract
from backend.contracts.probes import invalid_values
from backend.contracts.verifier import Verdict
from backend.llm.client import ContractFeedback
from backend.semantic_layer.schema import metadata


def _edges(c: SemanticContract) -> str:
    edges = []
    for table in c.allowed_tables:
        for column in metadata()[table]["columns"]:
            ref = column["references"]
            if ref and ref.split(".")[0] in c.allowed_tables:
                edges.append(f"{table}.{column['name']}={ref}")
    return "，".join(edges)


def _reduction(c: SemanticContract) -> str:
    if c.metric == "campaign_roi":
        return (
            "内层只按 orders.campaign_id 聚合实付为 revenue，"
            "外层 campaigns LEFT JOIN 该汇总，按活动开始日筛选，预算每活动一次。"
        )
    if c.metric not in REDUCED:
        return ""
    dimension = "并按业务维度分组，维度列别名 segment，" if c.dimension else ""
    value = (
        "分为单位的金额列别名 spent" if c.metric == "high_value" else "有效订单计数别名 purchases"
    )
    return f"使用两层。内层按 orders.user_id 分组，{dimension}用户列别名 customer，{value}。外层从该汇总表 ledger 统计。"


def advise(c: SemanticContract, verdict: Verdict, probes: tuple[Probe, ...]) -> ContractFeedback:
    """The only free identifier in a hint is sanitized by the binder."""
    failures = {x.key: x for x in verdict.checks if x.state == "fail"}
    hints = [
        "只返回修订后的完整 SQLite 查询。用真实表名或一致的别名，"
        "同一层的 WHERE 条件用 AND 连接，每个含 OR 的条件加括号。"
    ]
    lost = [term for diff in verdict.changes for term in diff.lost]
    if lost:
        hints.append("本次改写丢失了上轮通过的条件，恢复" + "、".join(lost) + "。")
    if "columns" in failures:
        hints.append("字段绑定错误，" + failures["columns"].observed + "。")
    if "tables" in failures or "joins" in failures or "columns" in failures:
        hints.append("FROM 必须包含 " + "、".join(c.required_tables) + "。")
        if edges := _edges(c):
            hints.append("JOIN 外键 " + edges + "。")
    if c.preserve:
        hints.append("保留未匹配的左表行，须 LEFT JOIN " + "、".join(c.preserve) + "。")
    if any(key.startswith("extra_") for key in failures):
        hints.append("移除契约之外的额外筛选，不加未指定的 HAVING。")
    if any(p.state == "multiplied" for p in probes):
        hints.append(
            "JOIN 引入重复主键。主查询移除商品明细 JOIN，"
            "将商品筛选放入按 order_id 关联的 WHERE EXISTS 子查询。不要用 SUM(DISTINCT 金额)。"
        )
    if any(p.state == "inconclusive" for p in probes):
        hints.append(
            "主键基数未确认，简化联表并保持筛选。中间表须保留 " + "、".join(c.grain) + "。"
        )
    if any(invalid_values(verdict)):
        hints.append("存在结果为空的风险，核对枚举和 ISO 日期。")
    hints.extend(p.detail for p in probes if p.kind in {"date", "enum"})
    if reduction := _reduction(c):
        hints.append(reduction)
    for clause in ("WHERE", "ON", "GROUP BY", "SELECT"):
        for rule in c.requirements:
            if rule.clause != clause:
                continue
            action = "修正" if rule.key in failures else "保留"
            scope = ("外层" if rule.scope == "outer" else "内层") if c.metric in REDUCED else ""
            hints.append(f"{action}{scope} {clause} {rule.alternatives[0]}。")
    if not c.dimension:
        hints.append("仅一列度量，不分组。")
    else:
        hints.append("仅两列，第一列是分组维度，第二列是度量。")
    if "rank" in failures:
        hints.append(failures["rank"].expected + "。")
    return ContractFeedback("\n".join(hints))
