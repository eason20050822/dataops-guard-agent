"""Resolve aliases one SELECT at a time, keeping ON, WHERE and HAVING distinct."""

import re
from dataclasses import dataclass, field
from functools import lru_cache

from sqlglot import exp

from backend.contracts.expressions import conjuncts, sql
from backend.semantic_layer.schema import metadata

# No implicit joins on same-named business attributes (e.g. two channel columns).
_EDGES = {
    frozenset((table, fk.split(".")[0])): key
    for table, info in metadata().items()
    for column in info["columns"]
    if (key := column["name"]) and (fk := column["references"])
}
_EDGES[frozenset(("campaigns", "ledger"))] = "campaign_id"


@lru_cache(maxsize=16)
def fields(table: str) -> frozenset[str]:
    return frozenset(c["name"] for c in metadata().get(table, {}).get("columns", []))


def identifier(name: str) -> str:
    """Only public identifier-shaped tokens may enter a repair diagnostic."""
    if re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]{0,47}", name):
        return name
    return "未识别字段"


@dataclass(frozen=True)
class Source:
    name: str
    # Public output names mapped to physical/validated logical column names.
    columns: dict[str, str]

    @classmethod
    def named(cls, name: str) -> "Source":
        return cls(name, {f: f for f in fields(name)})


@dataclass
class Block:
    tree: exp.Select
    sources: dict[str, Source] = field(default_factory=dict)
    projection: list[exp.Expression] = field(default_factory=list)
    predicates: list[exp.Expression] = field(default_factory=list)
    on: list[exp.Expression] = field(default_factory=list)
    groups: list[exp.Expression] = field(default_factory=list)
    order: list[tuple[exp.Expression, bool]] = field(default_factory=list)
    edges: list[str] = field(default_factory=list)
    left: set[str] = field(default_factory=set)
    using: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    labels: dict[str, exp.Expression] = field(default_factory=dict)
    # Independent IN/EXISTS blocks must be verified before admitting their predicates.
    subfilters: list[exp.Expression] = field(default_factory=list)

    @property
    def tables(self) -> set[str]:
        return {s.name for s in self.sources.values()}

    def original(self, column: str) -> exp.Column | None:
        """Inverse of binding for a trusted grain key used by the count probe."""
        table, name = column.split(".")
        for alias, source in self.sources.items():
            if source.name == table:
                for exposed, physical in source.columns.items():
                    if name == physical:
                        return exp.column(exposed, table=alias, quoted=True)
        return None

    def _column(self, node: exp.Column, *, labels: bool = False) -> exp.Expression:
        name = node.name.lower()
        owner = node.table.lower()
        candidates = [
            (alias, source)
            for alias, source in self.sources.items()
            if (not owner or owner == alias) and name in source.columns
        ]
        if not owner and labels and name in self.labels:
            target = self.labels[name]
            if candidates and (
                len(candidates) != 1
                or not isinstance(target, exp.Column)
                or target.table != candidates[0][1].name
                or target.name != candidates[0][1].columns[name]
            ):
                self.errors.append("输出别名与源列冲突，请改用完整表达式")
            return target.copy()
        if not owner and len(candidates) > 1 and name in self.using:
            candidates = [pair for pair in candidates if pair[0] == self.using[name]]
        if len(candidates) != 1:
            issue = "字段归属不明确" if candidates else "不存在或未关联的列"
            self.unknown.append(f"{issue} {identifier(name)}")
            return exp.column(name, table="unresolved")
        source = candidates[0][1]
        return exp.column(source.columns[name], table=source.name)

    def bind(self, expr: exp.Expression, *, labels: bool = False) -> exp.Expression:
        if isinstance(expr, exp.Select) or expr.find(exp.Select):
            self.errors.append("子查询未在独立作用域中验证")
            return exp.column("subquery", table="unresolved")
        return expr.transform(
            lambda n: self._column(n, labels=labels) if isinstance(n, exp.Column) else n
        ).unnest()

    def _position(self, expr: exp.Expression) -> exp.Expression:
        if isinstance(expr, exp.Literal) and expr.is_int and len(expr.name) <= 3:
            index = int(expr.name) - 1
            if 0 <= index < len(self.projection):
                return self.projection[index]
            self.errors.append("分组或排序的列序号超出投影范围")
        return self.bind(expr, labels=True)

    def _source(self, node: exp.Expression, virtual: dict[str, Source]) -> str:
        alias = node.alias_or_name.lower()
        if not alias or alias in self.sources or node.alias_column_names:
            self.errors.append("每张表需要独立且无列重命名的别名")
        if isinstance(node, exp.Subquery):
            source = virtual.get(alias)
        elif isinstance(node, exp.Table):
            name = node.name.lower()
            source = virtual.get(name)
            if source is None and name in metadata():
                source = Source.named(name)
        else:
            source = None
        if source is None:
            self.errors.append("无法证明派生表的来源")
            source = Source("unresolved", {})
        if source.name in self.tables:
            self.errors.append("同一事实表重复出现在同一层")
        self.sources[alias] = source
        return source.name

    def _join(self, join: exp.Join, virtual: dict[str, Source]) -> None:
        prior = self.tables
        new = self._source(join.this, virtual)
        if join.side not in {"", "LEFT"} or join.kind not in {"", "INNER", "OUTER"} or join.method:
            self.errors.append("只核验显式内连接与左连接")
        if join.side == "LEFT":
            self.left.add(new)
        using = join.args.get("using")
        parents = {t: _EDGES.get(frozenset((t, new))) for t in prior}
        if using:
            key = using[0].name.lower()
            owners = [
                alias
                for alias, src in self.sources.items()
                if src.name in prior and key in src.columns
            ]
            if (
                len(owners) != 1
                or len(using) != 1
                or self.sources[owners[0]].columns[key] != key
                or self.sources[join.this.alias_or_name.lower()].columns.get(key) != key
                or parents.get(self.sources[owners[0]].name) != key
            ):
                self.errors.append("USING 需要唯一且已声明的外键")
            else:
                self.using[key] = owners[0]
                parent = self.sources[owners[0]].name
                self.edges.append(_edge(new, parent, key, join.side))
            return
        on = join.args.get("on")
        matched = 0
        for raw in conjuncts(on) if on else ():
            predicate = self.bind(raw)
            if isinstance(predicate, exp.EQ):
                lhs, rhs = predicate.this.unnest(), predicate.expression.unnest()
                if isinstance(lhs, exp.Column) and isinstance(rhs, exp.Column):
                    if lhs.table != new:
                        lhs, rhs = rhs, lhs
                    if lhs.table == new and parents.get(rhs.table) == rhs.name == lhs.name:
                        matched += 1
                        self.edges.append(_edge(new, rhs.table, lhs.name, join.side))
                        continue
            (self.on if join.side == "LEFT" else self.predicates).append(predicate)
        if matched != 1:
            self.errors.append(f"{identifier(new)} 必须通过一条完整外键连接")

    def read(
        self, virtual: dict[str, Source] | None = None, *, reduce_distinct: bool = False
    ) -> "Block":
        t = self.tree
        if not t.args.get("from_"):
            self.errors.append("缺少真实数据源")
            return self
        if t.args.get("offset") or t.args.get("distinct") and not reduce_distinct:
            self.errors.append("不允许未约定的 DISTINCT 或 OFFSET")
        self._source(t.args["from_"].this, virtual or {})
        for join in t.args.get("joins", []):
            self._join(join, virtual or {})
        for expr in t.expressions:
            projection = self.bind(expr.unalias())
            if expr.alias:
                alias = expr.alias.lower()
                if alias in self.labels:
                    self.errors.append("输出别名重复")
                self.labels[alias] = projection
            self.projection.append(projection)
        if where := t.args.get("where"):
            for raw in conjuncts(where.this):
                if isinstance(raw, exp.Exists) or isinstance(raw, exp.In) and raw.args.get("query"):
                    self.subfilters.append(raw)
                else:
                    self.predicates.append(self.bind(raw))
        if group := t.args.get("group"):
            self.groups = [self._position(e) for e in group.expressions]
        if order := t.args.get("order"):
            self.order = [
                (self._position(e.this), bool(e.args.get("desc"))) for e in order.expressions
            ]
        return self

    def snapshot(self) -> dict[str, set[str]]:
        having = self.tree.args.get("having")
        limit = self.tree.args.get("limit")
        return {
            "FROM": self.tables,
            "JOIN": set(self.edges),
            "ON": {sql(x) for x in self.on},
            "WHERE": {sql(x) for x in self.predicates},
            "GROUP BY": {sql(x) for x in self.groups},
            "HAVING": {sql(having.this)} if having else set(),
            "ORDER BY": {
                f"{pos}. {sql(expr)} {'DESC' if desc else 'ASC'}"
                for pos, (expr, desc) in enumerate(self.order, start=1)
            }
            | ({sql(limit)} if limit else set()),
            "SELECT": {sql(x) for x in self.projection},
        }


def _edge(new: str, parent: str, key: str, side: str) -> str:
    if side == "LEFT":
        return f"{parent}.{key} LEFT JOIN {new}.{key}"
    return " = ".join(sorted((f"{parent}.{key}", f"{new}.{key}")))
