"""Single-statement SQLite SELECT gate. Only the validated AST is serialized."""

from __future__ import annotations

import re
from collections import Counter
from typing import NoReturn

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel, SqlglotError
from sqlglot.optimizer.scope import traverse_scope
from sqlglot.tokens import TokenType

from .identity import check_membership
from .policy import (
    FUNCTIONS,
    MAX_ROWS,
    MAX_SQL_CHARS,
    PRIVATE_COLUMNS,
    TABLES,
    GuardViolation,
    has_private_value,
    normalize,
)

# Closed list of SQLGlot node keys. New syntax requires an explicit policy decision.
_ALLOWED_NODES = frozenset(
    """
    select distinct from join where group having order ordered limit offset
    with cte subquery table tablealias alias identifier column star
    literal null boolean paren tuple case if cast datatype datatypeparam
    and or not eq neq lt lte gt gte is between in like escape exists
    add sub mul div mod neg dpipe
    window windowspec filter rownumber rank denserank ntile percentrank cumedist
    lag lead firstvalue lastvalue nthvalue
    anonymous sum count avg min max least greatest round abs ceil floor sqrt pow log ln exp
    nullif coalesce lower upper trim length substring strposition
    date time datetime currentdate currenttime currenttimestamp
    timetostr tsordstotimestamp attimezone
""".split()
)
_COMPLEXITY = {"select": 15, "join": 12, "cte": 8, "window": 16, "table": 24}
_CONTROL = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\ufeff\ud800-\udfff]"
)


def _reject(code: str, message: str) -> NoReturn:
    raise GuardViolation("sql", code, message)


def _parse(sql: str) -> exp.Select:
    if not isinstance(sql, str) or not sql.strip():
        _reject("sql_syntax", "SQL 为空，请生成一条查询。")
    if len(sql) > MAX_SQL_CHARS or _CONTROL.search(sql):
        _reject("sql_length", "SQL 过长或含有非法控制字符。")
    tokens = sqlglot.tokenize(sql, read="sqlite")
    if not tokens or len(tokens) > 1_500:
        _reject("sql_complexity", "请简化查询后重试。")
    depth = 0
    for pos, token in enumerate(tokens):
        if token.comments:
            _reject("sql_comment", "查询不允许包含注释或混淆标记。")
        if token.token_type == TokenType.SEMICOLON and pos != len(tokens) - 1:
            _reject("multiple_statements", "仅支持一条只读查询。")
        if token.token_type == TokenType.L_PAREN:
            depth += 1
            if depth > 32:
                _reject("sql_complexity", "查询嵌套层数过多。")
        elif token.token_type == TokenType.R_PAREN:
            depth -= 1
    if tokens[0].token_type not in {TokenType.WITH, TokenType.SELECT}:
        _reject("read_only", "仅允许 SELECT 或非递归 WITH 查询。")
    tree = sqlglot.parse_one(sql, read="sqlite", error_level=ErrorLevel.RAISE)
    if not isinstance(tree, exp.Select):
        _reject("read_only", "仅允许单条 SELECT 查询。")
    return tree


def _integer(node: exp.Limit | exp.Offset) -> int:
    value = node.expression
    if (
        not isinstance(value, exp.Literal)
        or value.is_string
        or not re.fullmatch(r"[0-9]{1,10}", value.name)
    ):
        _reject("row_limit", "LIMIT 和 OFFSET 必须是非负整数字面量。")
    return int(value.name)


def _always_true(condition: exp.Expression) -> bool:
    condition = condition.unnest()
    if isinstance(condition, exp.Boolean):
        return condition.this is True
    return (
        isinstance(condition, exp.EQ)
        and isinstance(condition.this, exp.Literal)
        and condition.this == condition.expression
    )


def _validate(tree: exp.Select) -> None:
    counts: Counter[str] = Counter()
    for index, node in enumerate(tree.walk()):
        counts[node.key] += 1
        if index >= 1_100 or node.depth > 50 or counts[node.key] > _COMPLEXITY.get(node.key, 1_100):
            _reject("sql_complexity", "查询复杂度超限，请拆分分析。")
        if node.key not in _ALLOWED_NODES:
            _reject("sql_node", "SQL 包含未授权的语法或函数。")
        if isinstance(node, exp.Select):
            if not node.expressions:
                _reject("sql_syntax", "SELECT 缺少输出列。")
            if len(node.expressions) > 60:
                _reject("sql_complexity", "单次最多查询 60 列。")
        elif isinstance(node, exp.With) and node.args.get("recursive"):
            _reject("recursive_cte", "不支持递归查询。")
        elif isinstance(node, exp.CTE) and not isinstance(node.this, exp.Select):
            _reject("read_only", "WITH 内部仅允许 SELECT。")
        elif isinstance(node, exp.Table):
            if not isinstance(node.this, exp.Identifier) or node.db or node.catalog:
                _reject("table_denied", "仅允许访问授权的数仓业务表。")
        elif isinstance(node, (exp.Identifier, exp.Column)):
            if normalize(node.name) in PRIVATE_COLUMNS or has_private_value(node.name):
                raise GuardViolation("pii", "private_column", "查询引用了受保护的个人信息字段。")
            if isinstance(node, exp.Column) and (node.db or node.catalog):
                _reject("table_denied", "不支持跨库访问。")
        elif isinstance(node, exp.Star):
            if not isinstance(node.parent, exp.Count):
                _reject("wildcard", "请明确列名，仅 COUNT(*) 可使用通配符。")
        elif isinstance(node, exp.Join):
            on = node.args.get("on")
            if node.kind == "CROSS" or not (node.args.get("using") or on and on.find(exp.Column)):
                _reject("unbounded_join", "关联查询需要明确的连接条件。")
        elif isinstance(node, exp.Or) and (
            _always_true(node.this) or _always_true(node.expression)
        ):
            _reject("unbounded_filter", "不支持恒真 OR 条件。")
        elif isinstance(node, exp.Anonymous) and node.name.lower() not in FUNCTIONS:
            _reject("function_denied", "不支持此 SQL 函数。")
        elif isinstance(node, exp.Limit):
            _integer(node)
        elif isinstance(node, exp.Offset) and _integer(node) > 10_000:
            _reject("row_limit", "OFFSET 超出允许范围。")
        elif isinstance(node, exp.Literal):
            if len(node.name) > 512:
                _reject("sql_complexity", "SQL 字面量过长。")
            if has_private_value(node.name):
                raise GuardViolation("pii", "private_literal", "请移除查询中的个人信息或密钥。")
    # Resolve each scope independently. A nested CTE must never authorize an
    # unrelated physical table with the same name in a parent or sibling scope.
    projected: dict[int, set[str]] = {}
    for scope in traverse_scope(tree):
        visible = TABLES | {name.lower() for name in scope.cte_sources}
        if any(table.name.lower() not in visible for table in scope.tables):
            _reject("table_denied", "仅允许访问授权的数仓业务表。")
        check_membership(scope, projected)


def guard_sql(sql: str, max_rows: int = 200) -> str:
    """Validate every scope, then inject or tighten the outermost LIMIT."""
    if type(max_rows) is not int or not 1 <= max_rows <= MAX_ROWS:
        raise ValueError(f"max_rows 必须是 1 至 {MAX_ROWS} 的整数。")
    try:
        tree = _parse(sql)
        _validate(tree)
        limit = tree.args.get("limit")
        cap = min(_integer(limit), max_rows) if limit is not None else max_rows
        tree.limit(cap, copy=False)
        safe = tree.sql(dialect="sqlite", unsupported_level=ErrorLevel.RAISE)
    except GuardViolation:
        raise
    except (SqlglotError, ValueError, RecursionError, OverflowError) as exc:
        raise GuardViolation("sql", "sql_syntax", "无法解析 SQL，请检查 SQLite 查询语法。") from exc
    if len(safe) > MAX_SQL_CHARS:
        _reject("sql_length", "SQL 规范化后长度超限。")
    return safe
