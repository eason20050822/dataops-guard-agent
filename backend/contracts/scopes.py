"""Prove the provenance of one-level reductions and correlated item membership.

Unknown shapes are rejected. A filter in an unused CTE cannot satisfy a rule
on the driving fact, and a fan-out probe always targets the original join.
"""

from dataclasses import dataclass, field

from sqlglot import exp

from backend.contracts.binding import Block, Source
from backend.contracts.compiler import REDUCED
from backend.contracts.expressions import conjuncts, fits
from backend.contracts.models import SemanticContract
from backend.semantic_layer.schema import metadata


@dataclass
class Plan:
    outer: Block
    fact: Block
    other: list[Block] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    semi: bool = False

    @property
    def blocks(self) -> list[Block]:
        return [self.outer, *([] if self.outer is self.fact else [self.fact]), *self.other]

    def snapshot(self) -> dict[str, set[str]]:
        result = {}
        for block in self.blocks:
            for clause, values in block.snapshot().items():
                if self.outer is not self.fact and block is self.fact:
                    values = {"内层 " + value for value in values}
                result.setdefault(clause, set()).update(values)
        return result


def _sources(tree: exp.Select) -> list[exp.Expression]:
    sources = []
    if first := tree.args.get("from_"):
        sources.append(first.this)
    return [*sources, *(j.this for j in tree.args.get("joins", []))]


def _derived(tree: exp.Select) -> tuple[str, exp.Select] | None:
    ctes = tree.ctes
    sources = _sources(tree)
    nested = [s for s in sources if isinstance(s, exp.Subquery)]
    if not ctes and not nested:
        return None
    if len(ctes) + len(nested) != 1:
        raise ValueError("只验证一个可追踪的派生数据源")
    child = (ctes or nested)[0]
    name = child.alias_or_name.lower()
    if not name or name in metadata() or child.alias_column_names:
        raise ValueError("派生表别名不能覆盖业务表，字段须在投影中命名")
    if ctes and sum(isinstance(s, exp.Table) and s.name.lower() == name for s in sources) != 1:
        raise ValueError("CTE 必须被当前查询引用且只能引用一次")
    inner = child.this
    if not isinstance(inner, exp.Select) or inner.ctes or inner.args.get("limit"):
        raise ValueError("不支持嵌套或提前截断的派生结果")
    if any(not isinstance(s, exp.Table) for s in _sources(inner)):
        raise ValueError("内层必须直接访问已声明的事实表")
    return name, inner


def _map_columns(block: Block, expected: dict[str, tuple[str, ...]]) -> dict[str, str]:
    columns = {}
    for item, value in zip(block.tree.expressions, block.projection, strict=True):
        name = item.alias_or_name.lower()
        matched = [key for key, opts in expected.items() if fits(value, opts)]
        if not name or name in columns or len(matched) != 1 or matched[0] in columns.values():
            block.errors.append("中间结果的投影不符合粒度，需为度量指定唯一输出名")
        else:
            columns[name] = matched[0]
    if set(columns.values()) != set(expected):
        block.errors.append("中间结果缺少分组键或度量")
    return columns


def _reduce(tree: exp.Select, c: SemanticContract, name: str, inner: exp.Select) -> Plan:
    fact = Block(inner).read()
    req = {r.key: r.alternatives for r in c.requirements}
    if c.metric == "campaign_roi":
        keys = {"campaign_id": ("orders.campaign_id",)}
        measure = "revenue"
        tables = {"orders", "users"}
    else:
        keys = {"customer": ("orders.user_id", "users.user_id")}
        if c.dimension:
            keys["segment"] = req["dimension"]
        measure = "purchases" if c.metric == "repeat_rate" else "spent"
        tables = set(c.required_tables)
    columns = _map_columns(fact, {**keys, measure: req["reduce"]})
    if len(keys) != len(fact.groups) or not all(
        any(fits(value, opts) for value in fact.groups) for opts in keys.values()
    ):
        fact.errors.append("内层必须按明细归属键和业务维度完成一次聚合")
    if fact.tables != tables or fact.subfilters:
        fact.errors.append("聚合层存在额外数据源或子筛选")
    outer = Block(tree).read({name: Source("ledger", columns)})
    expected = {"ledger", "campaigns"} if c.metric == "campaign_roi" else {"ledger"}
    if outer.tables != expected or outer.subfilters:
        outer.errors.append("外层须使用已核验的中间结果")
    return Plan(outer, fact)


def _flat_derived(tree: exp.Select, c: SemanticContract, name: str, inner: exp.Select) -> Plan:
    """Accept a plain projection, or an order-key-only reduction for item membership."""
    membership = c.line_scope and bool(inner.args.get("distinct") or inner.args.get("group"))
    child = Block(inner).read(reduce_distinct=membership)
    if child.subfilters or child.left or not child.projection:
        raise ValueError("无法确认派生数据的筛选范围")
    if membership:
        if child.tables - {"products", "order_items"} or "order_items" not in child.tables:
            raise ValueError("订单集合只能由关联的商品明细产生")
        if child.groups and (
            len(child.groups) != 1 or not fits(child.groups[0], ("order_items.order_id",))
        ):
            raise ValueError("商品明细必须按订单号去重")
        columns = _map_columns(child, {"order_id": ("order_items.order_id",)})
        origin = "order_items"
    else:
        if len(child.tables) != 1 or child.groups:
            raise ValueError("明细派生表不能提前聚合或多表混用")
        origin = next(iter(child.tables))
        columns = {}
        for item, value in zip(inner.expressions, child.projection, strict=True):
            key = item.alias_or_name.lower()
            if not isinstance(value, exp.Column) or not key or key in columns:
                raise ValueError("明细投影只能保留可追溯的源列")
            columns[key] = value.name
    outer = Block(tree).read({name: Source(origin, columns)})
    if origin in outer.left or outer.subfilters or (child.tables - {origin}) & outer.tables:
        raise ValueError("嵌套筛选不得越过左连接或重复引入其他表")
    outer.predicates.extend(child.predicates)
    child.predicates.clear()
    return Plan(outer, outer, [child], semi=membership)


def _membership(outer: Block, expr: exp.Expression) -> Block:
    exists = isinstance(expr, exp.Exists)
    if exists:
        query = expr.this
    else:
        if not fits(outer.bind(expr.this), ("orders.order_id",)):
            raise ValueError("IN 必须核对订单主键")
        query = expr.args["query"].this
    if not isinstance(query, exp.Select) or query.ctes or query.args.get("limit"):
        raise ValueError("商品筛选不得提前截断")
    inner = query.copy()
    if exists:
        names = {s.alias_or_name.lower(): s.name.lower() for s in _sources(inner)}
        remaining = []
        matched = 0
        where = inner.args.get("where")
        for atom in conjuncts(where.this) if where else []:
            if isinstance(atom, exp.EQ):
                a, b = atom.this.unnest(), atom.expression.unnest()
                if isinstance(a, exp.Column) and isinstance(b, exp.Column):
                    if a.table.lower() not in names:
                        a, b = b, a
                    parent = outer.sources.get(b.table.lower())
                    if (
                        a.name.lower() == b.name.lower() == "order_id"
                        and names.get(a.table.lower()) == "order_items"
                        and b.table.lower() not in names
                        and parent is not None
                        and parent.name == "orders"
                    ):
                        matched += 1
                        continue
            remaining.append(atom)
        if matched != 1:
            raise ValueError("EXISTS 必须用 order_id 关联到外层订单")
        inner.set("where", exp.Where(this=exp.and_(*remaining)) if remaining else None)
    block = Block(inner).read(reduce_distinct=True)
    if (
        block.subfilters
        or block.groups
        or block.left
        or len(block.projection) != 1
        or "order_items" not in block.tables
        or block.tables - {"products", "order_items"}
        or block.tables & outer.tables
    ):
        raise ValueError("明细集合必须只检查订单与商品的从属关系")
    first = block.projection[0]
    if not fits(first, ("order_items.order_id",)) and not (exists and fits(first, ("1",))):
        raise ValueError("明细集合只允许返回订单主键或 EXISTS 常数 1")
    return block


def resolve_plan(tree: exp.Select, contract: SemanticContract) -> Plan:
    try:
        derived = _derived(tree)
        if contract.metric in REDUCED:
            if not derived:
                raise ValueError("需先在独立聚合层归并明细，再对外层分组统计")
            return _reduce(tree, contract, *derived)
        if derived:
            return _flat_derived(tree, contract, *derived)
        block = Block(tree).read()
        plan = Plan(block, block)
        if block.subfilters:
            if not contract.line_scope or len(block.subfilters) != 1:
                raise ValueError("未约定额外的子查询筛选")
            member = _membership(block, block.subfilters[0])
            plan.semi = True
            plan.other.append(member)
            block.predicates.extend(member.predicates)
            member.predicates.clear()
            block.edges.append("orders.order_id SEMI JOIN order_items.order_id")
        return plan
    except ValueError as exc:
        # Preserve root evidence for the diff but never grant it a valid lineage.
        failed = Block(tree).read()
        return Plan(failed, failed, errors=[str(exc)])
