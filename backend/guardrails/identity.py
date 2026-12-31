"""Reject targeted membership tests even when the output is just a number.

This gate complements column denial. It is deliberately narrower than a
differential privacy mechanism or a release policy for arbitrary group sizes.
"""

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from .policy import GuardViolation, normalize

_TARGET = (exp.EQ, exp.NEQ, exp.In, exp.Between, exp.Is, exp.Like, exp.Nullif)
_COMPARISONS = (*_TARGET, exp.GTE, exp.GT, exp.LTE, exp.LT)


def _local(node: exp.Expression):
    yield from node.walk(prune=lambda n: isinstance(n, exp.Select) and n is not node)


def _identity(expr: exp.Expression, names: set[str]) -> bool:
    """Counted customers are not individual identifiers."""
    for node in expr.walk(prune=lambda n: isinstance(n, (exp.Select, exp.Count))):
        if isinstance(node, exp.Column) and normalize(node.name) in names:
            return True
    return False


def check_membership(scope: Scope, projected: dict[int, set[str]]) -> None:
    tree = scope.expression
    if not isinstance(tree, exp.Select):
        return
    names = {"user_id"}
    for source in scope.sources.values():
        if isinstance(source, Scope):
            names.update(projected.get(id(source), set()))
    aliases = set()
    for index, item in enumerate(tree.expressions):
        if not _identity(item, names):
            continue
        name = (
            scope.outer_columns[index] if index < len(scope.outer_columns) else item.alias_or_name
        )
        if name:
            aliases.add(normalize(name))
    projected[id(scope)] = aliases
    names.update(aliases)
    aggregate = any(isinstance(n, exp.AggFunc) for n in _local(tree))
    for predicate in _local(tree):
        # SQLite's simple CASE form has an implicit equality comparison.
        if isinstance(predicate, exp.Case) and predicate.this is not None:
            if _identity(predicate.this, names) and any(
                branch.this.find(exp.Literal, exp.Boolean) for branch in predicate.args["ifs"]
            ):
                raise GuardViolation("pii", "membership_inference", "禁止定向判断单人是否存在。")
            continue
        if not isinstance(predicate, _COMPARISONS):
            continue
        if isinstance(predicate, exp.In) and predicate.args.get("query"):
            nested = predicate.args["query"].this
            if _identity(predicate.this, names) and any(
                isinstance(item.unalias(), (exp.Literal, exp.Boolean))
                for item in nested.expressions
            ):
                raise GuardViolation("pii", "membership_inference", "禁止定向判断单人是否存在。")
            continue
        if not (aggregate or isinstance(predicate, _TARGET) or predicate.find_ancestor(exp.Case)):
            continue
        if not _identity(predicate, names):
            continue
        if any(isinstance(n, (exp.Literal, exp.Boolean)) for n in _local(predicate)):
            raise GuardViolation(
                "pii", "membership_inference", "禁止通过单人编号或条件聚合推断个体信息。"
            )
