"""Re-run the separate 60-question engineering regression without an external model."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.config import Settings
from backend.eval.field_reference import Rows, reference_results
from backend.llm import LLMClient
from backend.models import Run

HERE = Path(__file__).resolve().parent
QUESTIONS = HERE / "field_questions.json"
BASELINE = HERE / "field_baseline.json"
REPORT = HERE.parents[1] / "docs/BUSINESS_REGRESSION.md"
ORIGINAL = "52c911b96e9ce846d5a331202501137fc6feebcd"
FROZEN = "ad134cd7cd709ac206900ba0a9f0fa839e01f351"
QUESTIONS_SHA256 = "606effbf5ed8fde1b7e57774faf46d63b7f238870bd0536152de04b5de3cb1db"
BASELINE_SHA256 = "31e5e24624c0ffe44b28b968dfdd081113b1a68d86a4d458ca6c54a437dad0a9"
REPO = "https://github.com/eason20050822/dataops-guard-agent"

# These are the original diagnostic rules, shared by the baseline and the new run.
# Case numbers are never passed to the agent.
PAIR_KEYS = {12: "净GMV", 49: "支付订单数", 50: "净GMV", 51: "净GMV", 60: "净GMV"}
ORDERED = {40, 53, 54, 55, 58, 59}
AMBIGUOUS = {21, 37, 47}
_MONTHS_2025 = {f"2025-{m:02d}": m for m in range(1, 13)}
LABELS = {"matched": "一致", "clarify": "澄清", "mismatch": "错答", "scope_risk": "口径风险"}
SECTIONS = (
    "时间窗口与订单",
    "退款原因与结算日期",
    "客服工单",
    "商品、客群和金额",
    "跨期比较与分组",
)


@dataclass(frozen=True)
class Result:
    verdict: str
    metric: str
    actual: Rows
    message: str = ""


@dataclass(frozen=True)
class Case:
    number: int
    question: str
    reference: Rows
    before: Result
    current: Result


def _load(path: Path, digest: str) -> dict | list:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"固定文件 {path.name} 与首次提交的摘要不符。")
    return json.loads(raw)


def frozen_inputs() -> tuple[list[str], list[dict]]:
    questions = _load(QUESTIONS, QUESTIONS_SHA256)
    original = _load(BASELINE, BASELINE_SHA256)
    if not isinstance(questions, list) or len(questions) != 60 or len(set(questions)) != 60:
        raise ValueError("经营问题必须为 60 个不同的固定问题。")
    if not isinstance(original, dict) or (
        original["commit"] != ORIGINAL
        or original["seed"] != 42
        or original["questions_sha256"] != QUESTIONS_SHA256
        or [row["number"] for row in original["records"]] != list(range(1, 61))
        or Counter(row["verdict"] for row in original["records"]) != original["totals"]
    ):
        raise ValueError("历史答复的版本、题号或统计不一致。")
    return questions, original["records"]


def normalize(number: int, run: Run) -> Rows:
    """Project measured amounts and rates, never the SQL or the text of a narrative."""
    rows = [list(row.values()) for row in run.rows]
    key = PAIR_KEYS.get(number)
    if key and len(rows) == 2 and all(key in row for row in run.rows):
        before, now = (row[key] for row in run.rows)
        change = next((m.delta for m in run.analysis.indicators if m.label == key), None)
        return [[before, now, change]]
    # Keep all three amounts and both deltas. The raw period keys must agree
    # with the frozen question before projecting the five numeric values.
    if number == 52 and len(run.rows) == 1:
        row = run.rows[0]
        if list(row) == [
            "月份",
            "净GMV",
            "同比基期",
            "同期净GMV",
            "同比变化率",
            "环比基期",
            "上期净GMV",
            "环比变化率",
        ] and (row["月份"], row["同比基期"], row["环比基期"]) == ("2025-11", "2024-11", "2025-10"):
            return [
                [row[k] for k in ("同期净GMV", "净GMV", "同比变化率", "上期净GMV", "环比变化率")]
            ]
    # The flat reader uses month numbers. Only translate canonical labels of
    # the requested year with the expected columns; do not discard a wrong year.
    if number == 56 and all(
        list(row) == ["月份", "净GMV"] and row["月份"] in _MONTHS_2025 for row in run.rows
    ):
        return [[_MONTHS_2025[month], amount] for month, amount in rows]
    if number == 57 and all(
        list(row) == ["月份", "华东退款率", "华南退款率"] and row["月份"] in _MONTHS_2025
        for row in run.rows
    ):
        # Reconstruct one independent (region, month, rate) tuple per displayed
        # cell. Keep NULLs, duplicates and absent months visible to the judge.
        return [
            [region, _MONTHS_2025[row["月份"]], row[region + "退款率"]]
            for region in ("华东", "华南")
            for row in run.rows
        ]
    # The name of the one explicitly requested reason may be retained as a label.
    if number == 20 and len(rows) == 1 and len(rows[0]) == 2 and rows[0][0] == "质量问题":
        return [[rows[0][1]]]
    return rows


def judge(number: int, status: str, actual: Rows, expected: Rows) -> str:
    if status == "clarify" and not actual:
        return "clarify"
    if status != "completed" or not actual:
        raise ValueError(f"第 {number} 题未正常作答或澄清，请检查运行记录。")
    if number in ORDERED:
        equal = actual == expected
    else:
        # Compare multisets. Repeated rows must not disappear in a conversion to a set.
        equal = Counter(map(tuple, actual)) == Counter(map(tuple, expected))
    if equal:
        return "matched"
    return "scope_risk" if number in AMBIGUOUS else "mismatch"


def _current(agent: Agent, number: int, question: str, reference: Rows) -> Result:
    run = agent.ask(question, memory=False)
    if run.mode != "local" or run.memories or run.truncated:
        raise ValueError(f"第 {number} 题没有得到完整、无记忆的本地结果。")
    decision = {"completed": "allow", "clarify": "clarify"}.get(run.status)
    if run.audit is None or not decision or run.audit.decision != decision:
        raise ValueError(f"第 {number} 题缺少匹配的审计结果。")
    rows = normalize(number, run)
    verdict = judge(number, run.status, rows, reference)
    return Result(verdict, run.metric_id, rows, run.message)


def evaluate(only: int | None = None) -> list[Case]:
    questions, previous = frozen_inputs()
    if only is not None and not 1 <= only <= len(questions):
        raise ValueError("题号范围为 1 至 60。")
    with TemporaryDirectory(prefix="dataops-field-") as directory:
        agent = Agent(Settings(Path(directory)), LLMClient(mode="local"))
        references = reference_results(agent.warehouse)
        results = []
        for number, (question, record) in enumerate(zip(questions, previous, strict=True), 1):
            if only is not None and number != only:
                continue
            reference = references[number]
            verdict = judge(number, record["status"], record["actual"], reference)
            if verdict != record["verdict"]:
                raise ValueError(f"第 {number} 题的历史判定发生变化，请检查独立数仓和计算口径。")
            before = Result(verdict, record["metric"], record["actual"], record.get("message", ""))
            current = _current(agent, number, question, reference)
            results.append(Case(number, question, reference, before, current))
        return results


def _digest(cases: list[Case]) -> str:
    """Bind the report to every result row, including those abbreviated in tables."""
    rows = [asdict(case) for case in cases]
    raw = json.dumps(
        rows, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return sha256(raw.encode("utf-8")).hexdigest()


def _counts(cases: list[Case], *, before: bool = False) -> Counter:
    return Counter((case.before if before else case.current).verdict for case in cases)


def _breakdown(counts: Counter) -> str:
    return "，".join(f"{counts[key]} 题{value}" for key, value in LABELS.items() if counts[key])


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", r"\|")


def _quantity(value: object) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}"
    return "—" if value is None else str(value)


_UNITS = {
    "paid_gmv": "元",
    "valid_gmv": "元",
    "net_gmv": "元",
    "item_gmv": "元",
    "refund_amount": "元",
    "new_users": "人",
    "buyers": "人",
    "order_count": "单",
    "refund_orders": "单",
    "full_refunds": "单",
    "resolution": "小时",
    "ticket_count": "件",
    "aov": "元",
    "repeat_rate": "%",
    "refund_rate": "%",
    "refund_ratio": "%",
    "conversion": "%",
    "avg_delivery": "天",
}
_FOCUS = {
    12: ("华北净 GMV 与前 7 天比较", "元"),
    21: ("物流引起的退款金额", "元"),
    27: ("每天新建的工单", "件"),
    28: ("按工单类别分组", "件"),
    36: ("指定日期内创建的售后退款工单", "件"),
    37: ("仅含 AX-17 的订单", "单"),
    38: ("含 AX-17 的整单实付", "元"),
    44: ("剔除全额退款单后的实付", "元"),
    45: ("当月注册用户的实付", "元"),
    46: ("复购用户的净 GMV", "元"),
    47: ("首笔支付订单的客单价", "元"),
}


def _summary(number: int, rows: Rows, unit: str) -> str:
    if len(rows) == 1:
        row = rows[0]
        if len(row) == 1:
            return _quantity(row[0]) + (" " if unit and unit != "%" else "") + unit
        if number == 52 and len(row) == 5:
            return f"{_quantity(row[1])} 元，同比 {_quantity(row[2])}%，环比 {_quantity(row[4])}%"
        if number in PAIR_KEYS and len(row) == 3:
            old, now, change = map(_quantity, row)
            return f"{old} → {now} {unit}（{change}%）"
    # Only aggregate additive quantities in the Markdown preview. Comparisons
    # still use the original complete rows, even when these subtotals match.
    if number in {7, 8, 13, 14, 15, 16, 25, 26, 27, 28, 32, 33} and all(
        len(row) == 2 and isinstance(row[1], (int, float)) for row in rows
    ):
        grain = "类" if number in {15, 28, 32} else "天"
        amount = sum(Decimal(str(row[1])) for row in rows)
        total = f"{amount:,.2f}" if unit == "元" else f"{amount:,}"
        return f"{len(rows)} {grain}，共 {total} {unit}"
    if number == 56 and len(rows) == 2 and all(len(row) == 2 for row in rows):
        return "，".join(f"{month} 月 {_quantity(value)} 元" for month, value in rows)
    if number == 57 and len(rows) == 24 and all(len(row) == 3 for row in rows):
        return "2 个区域 × 12 个月，24 个退款率"
    if number in {53, 54, 55, 58, 59} and rows and len(rows[-1]) == 5:
        current, _, _, _, delta = rows[-1]
        kind = " 个百分点" if unit == "%" else "%"
        return f"{len(rows)} 期，{current} 变化 {_quantity(delta)}{kind}"
    return f"{len(rows)} 行"


def _actual(case: Case, result: Result) -> str:
    if result.verdict == "clarify":
        return "澄清"
    return _summary(case.number, result.actual, _UNITS.get(result.metric, ""))


def _detail(case: Case) -> str:
    if case.current.verdict == "clarify":
        return _cell(case.current.message)
    seen = _actual(case, case.current)
    if case.current.verdict == "matched":
        return seen
    return f"实测 {seen}，对照见逐题输出"


def _report_cases(cases: list[Case]) -> list[str]:
    lines = [
        "## 逐题核验",
        "",
        "展开各组可查看原题和澄清理由。粗体表示判定发生了变化。多行答复只展示摘要，程序仍逐行核对。",
        "",
    ]
    for index, section in enumerate(SECTIONS):
        group = cases[index * 12 : (index + 1) * 12]
        lines.extend(
            [
                "<details>",
                f"<summary>{group[0].number:02d}–{group[-1].number:02d}　{section} · {_breakdown(_counts(group))}</summary>",
                "",
                "| 题号 | 原始问题 | 首轮 | 本轮 | 本轮实测或澄清理由 |",
                "|---|---|---|---|---|",
            ]
        )
        for case in group:
            result = LABELS[case.current.verdict]
            if case.before.verdict != case.current.verdict:
                result = f"**{result}**"
            lines.append(
                f"| {case.number:02d} | {_cell(case.question)} | {LABELS[case.before.verdict]} | {result} | {_detail(case)} |"
            )
        lines.extend(["", "</details>", ""])
    return lines


def render(cases: list[Case]) -> str:
    if [case.number for case in cases] != list(range(1, 61)):
        raise ValueError("完整报告需要按顺序提供全部 60 题。")
    old, new = _counts(cases, before=True), _counts(cases)
    focus = [c for c in cases if c.before.verdict in {"mismatch", "scope_risk"}]
    retained = sum(c.before.verdict == c.current.verdict == "matched" for c in cases)
    changed = sum(c.before.verdict == "clarify" and c.current.verdict == "matched" for c in cases)
    lines = [
        "# 经营问数回归记录｜60 个日常问题",
        "",
        f"在这 60 个日常问题中，修复前有 **{old['matched']} 题**与独立计算一致，本轮有 **{new['matched']} 题**一致。首轮答对的题中有 {retained} 题仍然答对，首轮需要澄清的题中有 {changed} 题现在可以直接给出正确结果。",
        "",
        "| 运行版本 | 对账一致 | 主动澄清 | 明确错答 | 口径风险 | 总计 |",
        "|---|---:|---:|---:|---:|---:|",
        f"| [修复前 {ORIGINAL[:7]}]({REPO}/tree/{ORIGINAL}) | {old['matched']} | {old['clarify']} | {old['mismatch']} | {old['scope_risk']} | {sum(old.values())} |",
        f"| 当前实现 | {new['matched']} | {new['clarify']} | {new['mismatch']} | {new['scope_risk']} | {sum(new.values())} |",
        "",
        "**这组问题用于开发回归。** 开发者看过题目和错答，并据此调整过规则。表中的变化只能说明这 60 个固定问题在同一份合成数据上的表现，不能推断新问题的准确率。它们与 [50 题主评测](EVAL_AND_REDTEAM_REPORT.md) 和独立检索保留集分开计数。",
        "",
        "## 首轮错答和口径风险的复核",
        "",
        f"首轮 {len(focus)} 个需要复核的答复中，本轮有 {_breakdown(_counts(focus))}。**澄清单独计数，不计为答对。** 澄清有时是为了确认含糊的业务范围，有时是因为引擎尚未支持某种查询。",
        "",
        "| 题号与业务目标 | 首轮实测 | 本轮实测 | 独立参考 | 本轮判定 |",
        "|---|---|---|---|---|",
    ]
    for case in focus:
        name, unit = _FOCUS[case.number]
        lines.append(
            f"| {case.number:02d}　{name} | {_actual(case, case.before)} | {_actual(case, case.current)} | "
            f"{_summary(case.number, case.reference, unit)} | {LABELS[case.current.verdict]} |"
        )
    lines.extend(
        [
            "",
            "### 如何读这些对照",
            "",
            "- **时间与分组**　第 12 题比较 2025 年 11 月 7–13 日和 14–20 日，需要核对前后两期的净额和增长率。第 27、28、36 题按工单创建日筛选。第 28 题还要逐类核对单量，合计相同仍可能缺少分组。",
            "- **金额与客群**　第 38 题用商品行判断订单是否包含目标 SKU，按整单汇总一次。第 44 题剔除全额退款的订单，部分退款的订单保留完整实付额。第 45 题同时限制注册和支付日期。第 46 题筛选年内至少两次有效购买的用户，再对这些用户的年度净额求和。",
            "- **三处口径风险**　第 21 题把“物流”暂按“履约延迟”复算。第 37 题把“仅含”解释为不含其他 SKU。第 47 题取每位用户在仓内的首笔支付订单，再筛选当年发生的首单。这三种解释均需业务确认，结果不符时归入“口径风险”。",
            "",
            "## 怎样复算",
            "",
            "从仓库根目录运行。第一条命令重建这份报告，第二条只校验，第三条打印一题的首轮、本轮和独立参考各行。",
            "",
            "```powershell",
            "python -m backend.eval.field_regression",
            "python -m backend.eval.field_regression --check",
            "python -m backend.eval.field_regression --case 28",
            "```",
            "",
            "1. [执行脚本](../backend/eval/field_regression.py) 在临时目录创建种子为 42 的 SQLite 数仓，使用本地引擎并关闭记忆。Agent 只接收问题原文。运行编号、耗时和审计时间不进入对账结果。",
            "2. [独立参考实现](../backend/eval/field_reference.py) 从只读快照分别取出订单、商品行和流量，用 Python 的时间窗口、集合与整数分金额完成对账。工单和退款默认按下单日归集，题目指定创建或结算日期时切换日期列。逐日结果只列有记录的日期。",
            "3. 普通分组逐行核对数值、组键和重复次数，排名题与跨期序列还要核对顺序。金额和客单价比较相对变化率，比例指标比较已展示的两位小数之差，单位为百分点。单项环比取前后两期指标和实际变化率。第 20 题允许保留唯一的退款原因标签。第 52 题先验证本期、去年同期与上期的年月，再对账三个金额和两项变化。第 56、57 题仅将 2025 年的标准年月标签转换为独立计算所用的月序号，年份和列名不符时不转换。第 57 题按区域还原两列退款率，逐个核对 24 个区域月份组合。",
            "4. 判定沿用首轮规则，核对结果值和结果结构。无法单凭数值吻合证明 SQL 语义在所有数据上都正确。澄清需无结果行。运行失败、审计不符或结果截断时脚本会报错，避免把失败混入澄清。",
            "",
            *_report_cases(cases),
            "<details>",
            "<summary>固定输入与全量对账摘要</summary>",
            "",
            f"[问题原文](../backend/eval/field_questions.json) 和 [首轮记录](../backend/eval/field_baseline.json) 已在 [提交 {FROZEN[:7]}]({REPO}/commit/{FROZEN}) 固定。历史记录来自修复前的代码，在独立快照上复跑后逐项核对。校验脚本会检查两个文件的 SHA-256，并用同一套独立计算重新判定历史答复。",
            "",
            f"- 题集 `{QUESTIONS_SHA256}`",
            f"- 首轮 `{BASELINE_SHA256}`",
            f"- 全部问题、两轮答复与独立参考 `{_digest(cases)}`",
            "",
            "</details>",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在临时合成数仓复跑经营问数回归集。")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="只检查报告与实测结果是否一致。")
    group.add_argument("--case", type=int, help="打印题号 1 至 60 中的一题，不写入文件。")
    args = parser.parse_args(argv)
    if args.case is not None and not 1 <= args.case <= 60:
        parser.error("题号必须在 1 至 60 之间。")
    try:
        cases = evaluate(args.case)
        if args.case is not None:
            print(json.dumps(asdict(cases[0]), ensure_ascii=False, indent=2))
            return 0
        body = render(cases).encode("utf-8")
        print("经营问数 60 题 · 首轮 " + _breakdown(_counts(cases, before=True)))
        print("经营问数 60 题 · 本轮 " + _breakdown(_counts(cases)))
        if args.check:
            if not REPORT.is_file() or REPORT.read_bytes() != body:
                print(
                    "回归报告缺失或与本次实测不符，请复核后运行 python -m backend.eval.field_regression。",
                    file=sys.stderr,
                )
                return 1
            print("经营问数回归报告与复跑结果一致。")
        else:
            REPORT.write_bytes(body)
            print("已生成 docs/BUSINESS_REGRESSION.md")
        return 0
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
