"""Parallel time series for explicit sets of regions or acquisition channels."""

import re
from dataclasses import dataclass

from backend.agent.qualifiers import Clarify
from backend.warehouse.generator import CHANNELS, REGIONS

_SCOPE = {"区域": (REGIONS, "region"), "渠道": (CHANNELS, "channel")}
_SUFFIX = {"区域": r"(?:地区|区域|大区|区|地域)?", "渠道": r"(?:渠道)?"}


@dataclass(frozen=True)
class Series:
    axis: str
    members: tuple[str, ...]

    def validate(self) -> None:
        if (
            type(self.axis) is not str
            or self.axis not in _SCOPE
            or type(self.members) is not tuple
            or len(self.members) < 2
            or any(type(v) is not str or v not in _SCOPE[self.axis][0] for v in self.members)
            or len(set(self.members)) != len(self.members)
        ):
            raise Clarify("请列出至少两个不重复的区域或渠道。")

    @property
    def label(self) -> str:
        return "、".join(self.members) + ("渠道" if self.axis == "渠道" else "")

    def labels(self, measure: str) -> list[str]:
        return [member + measure for member in self.members]

    def without_members(self, q: str) -> str:
        for v in self.members:
            q = re.sub(re.escape(v) + _SUFFIX[self.axis], "", q)
        return q

    def query(
        self,
        *,
        owner: str,
        period: str,
        axis: str,
        measure: str,
        expression: str,
        source: str,
        where: list[str],
    ) -> str:
        self.validate()
        category = f"{owner}.{_SCOPE[self.axis][1]}"
        choices = ", ".join(f"'{name}'" for name in self.members)
        # Each cell's numerator and denominator are computed inside one group.
        # The outer MAX just places a unique row in its named column and leaves
        # a missing combination NULL. Never average rates or pad missing sales.
        columns = ", ".join(
            f"""MAX(CASE WHEN member='{name}' THEN amount END) AS "{name}{measure}" """
            for name in self.members
        )
        return f"""
            WITH cells AS (
                SELECT {period} AS stamp, {category} AS member, {expression} AS amount
                FROM {source}
                WHERE {" AND ".join(where)} AND {category} IN ({choices})
                GROUP BY 1,2
            )
            SELECT stamp AS "{axis}", {columns} FROM cells
            GROUP BY stamp ORDER BY stamp
        """.strip()


def split_series(q: str, regions: list[str], channels: list[str]) -> Series | None:
    candidates = [
        (key, values) for key, values in (("区域", regions), ("渠道", channels)) if len(values) > 1
    ]
    if not candidates:
        return None
    if len(candidates) > 1 or re.search(
        r"合并|合计|一起算|一起统计|汇总|总共|一共|[相之]差|相减|差额|之和|各占", q
    ):
        raise Clarify("请选择一个对照维度，按月或季度分别查看指定区域或渠道。")
    axis, values = candidates[0]
    ordered = tuple(sorted(values, key=q.index))
    # No implicit cross-product. Qualifiers attached to individual members
    # (e.g. 华东广告和华南社交) require separate questions.
    listed = r"(?:以及|和|与|及|、|跟|,)".join(re.escape(v) + _SUFFIX[axis] for v in ordered)
    if not re.search(listed, q) or any(q.count(v) != 1 for v in ordered):
        raise Clarify("请明确并排列出区域或渠道，例如「华东和华南按月看退款率」。")
    return Series(axis, ordered)
