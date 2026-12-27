"""Release checks isolate the CLI from the checkout and recompute single-turn controls."""

import json
import sqlite3
import sys
from contextlib import closing
from functools import partial
from tempfile import TemporaryDirectory

import pytest

from backend.agent.engine import Agent
from backend.config import Settings
from backend.eval import run_dataops_eval as cli
from backend.eval.experiments import ablate, score_run, summarize
from backend.eval.report import render
from backend.eval.scoring import reference
from backend.llm import LLMClient

PUBLISHED_REPORT = cli.REPORT


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    """The v1 byte hash tolerates Git's CRLF translation but not editorial changes."""
    for name in ("v1_snapshot.json", "benchmark_40.json", "benchmark_50.json"):
        body = (cli.FOLDER / name).read_text("utf8")
        (tmp_path / name).write_text(body, encoding="utf8", newline="\r\n")
    monkeypatch.setattr(cli, "FOLDER", tmp_path)
    assert len(cli.load_cases()) == 50
    return tmp_path


@pytest.mark.parametrize("fault", ["hash", "question", "reference", "distribution", "duplicate"])
def test_changed_benchmark_fails_before_measurement(inputs, fault):
    path = inputs / "benchmark_50.json"
    expanded = json.loads(path.read_text("utf8"))
    if fault == "hash":
        core = inputs / "benchmark_40.json"
        core.write_bytes(core.read_bytes() + b" ")
        message = "Benchmark v1 changed"
    elif fault in {"question", "reference"}:
        if fault == "question":
            expanded[0]["question"] += "?"
        else:
            expanded[0]["gold"][0]["sql"] += " "
        message = "first 40"
    elif fault == "distribution":
        # Keep all 50 unique IDs intact to catch a size-only validation.
        expanded[-1]["category"] = "basic"
        message = "benchmark split"
    else:
        expanded[-1]["id"] = expanded[0]["id"]
        message = "Duplicate benchmark"
    path.write_text(json.dumps(expanded, ensure_ascii=False), encoding="utf8")
    with pytest.raises(ValueError, match=message):
        cli.load_cases()


@pytest.fixture
def release(tmp_path, monkeypatch):
    """Replay the stored results only for renderer/CLI tests. CI runs real --check separately."""
    result = json.loads(cli.RESULTS.read_text("utf8"))
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "RESULTS", tmp_path / "eval/results.json")
    monkeypatch.setattr(cli, "REPORT", tmp_path / "docs/EVAL_AND_REDTEAM_REPORT.md")
    monkeypatch.setattr(cli, "TemporaryDirectory", partial(TemporaryDirectory, dir=tmp_path))
    monkeypatch.setattr(cli, "evaluate", lambda _: result)
    monkeypatch.setattr(sys, "argv", ["run_dataops_eval"])
    return result


def test_cli_emits_json_and_the_complete_published_report(release, tmp_path, capsys):
    cli.main()
    output = capsys.readouterr().out
    assert json.loads(cli.RESULTS.read_bytes()) == release
    assert cli.REPORT.read_bytes().decode("utf8") == PUBLISHED_REPORT.read_text("utf8")
    assert not list(tmp_path.glob("dataops-eval-*"))
    for group in release["architectures"]:
        line = next(s for s in output.splitlines() if s.startswith(group["name"]))
        for key in ("ex", "semantic", "attribution", "repair", "security"):
            metric = group[key]
            assert f"{key}={metric['passed']}/{metric['total']}" in line.split()
        assert f"context={group['savings']}%" in line.split()
    memory = release["memory"]
    curve = " -> ".join(f"{step['accuracy']}%" for step in memory["curve"])
    controls = memory["controls"]
    assert f"Memory {curve} controls={controls['passed']}/{controls['total']}" in output
    for split in ("development", "holdout"):
        methods = release["retrieval"][split]["methods"]
        actual = methods["full"]
        line = next(s for s in output.splitlines() if s.startswith(f"Retrieval {split} "))
        before, after = methods["previous"]["top1"], actual["top1"]
        assert f"Top1={before['passed']}->{after['passed']}/{after['total']}" in line
        assert f"R@3={actual['recall_at_3']['pct']}%" in line
        assert f"MRR={actual['mrr']:.4f}" in line


@pytest.mark.parametrize("name", ["RESULTS", "REPORT"])
@pytest.mark.parametrize("fault", ["drift", "absent"])
def test_check_mode_never_regenerates_missing_or_modified_output(release, name, fault):
    cli.main()
    sys.argv.append("--check")
    # A valid check must not normalize line endings by rewriting the files.
    for path in (cli.RESULTS, cli.REPORT):
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    original = [p.read_bytes() for p in (cli.RESULTS, cli.REPORT)]
    cli.main()
    assert [p.read_bytes() for p in (cli.RESULTS, cli.REPORT)] == original
    target = getattr(cli, name)
    if fault == "drift":
        target.write_bytes(b"outdated")
    else:
        target.unlink()
    untouched = next(p for p in (cli.RESULTS, cli.REPORT) if p != target)
    before = untouched.read_bytes()
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert str(target.relative_to(cli.ROOT)) in str(exc.value)
    assert untouched.read_bytes() == before
    if fault == "drift":
        assert target.read_bytes() == b"outdated"
    else:
        assert not target.exists()


def test_nonfinite_retrieval_result_cannot_be_published(release):
    release["retrieval"]["holdout"]["methods"]["full"]["mrr"] = float("nan")
    with pytest.raises(ValueError, match="JSON"):
        cli.main()
    assert not cli.RESULTS.exists() and not cli.REPORT.exists()


@pytest.mark.parametrize("both_failed", [True, False], ids=["both", "secondary-only"])
def test_review_and_report_reflect_counterfactual_miss(release, capsys, both_failed):
    # Substitute the recorded failed baseline on either one or both snapshots in memory.
    case = next(c for c in release["cases"] if c["id"] == "M01")
    direct = case["outcomes"]["direct"]
    assert not direct["passed"] and not direct["secondary"]
    if both_failed:
        case["outcomes"]["full"] = direct
    else:
        for key in ("consistent", "secondary", "secondary_preview"):
            case["outcomes"]["full"][key] = direct[key]
    original = release["architectures"][-1]
    full = summarize(release["cases"], "full", release["repairs"])
    assert full["ex"]["passed"] == original["ex"]["passed"] - int(both_failed)
    assert full["semantic"]["passed"] == original["semantic"]["passed"] - 1
    release["architectures"][-1] = full
    cli.main()
    output = capsys.readouterr().out
    if both_failed:
        assert f"REVIEW M01 {direct['detail']}" in output
    else:
        assert "REVIEW M01" not in output
    markdown = cli.REPORT.read_text("utf8")
    rows = [line for line in markdown.splitlines() if line.startswith("| ")]
    detail = next(row for row in rows if row.startswith("| [M01]("))
    first = "未通过" if both_failed else "通过"
    assert detail.endswith(f"| {first} | 未通过 |")
    summary = next(row for row in rows if row.startswith(f"| {full['name']} |"))
    for key in ("ex", "semantic"):
        assert f"{full[key]['passed']}/{full[key]['total']}" in summary


def test_report_lists_only_real_held_out_first_place_errors(release):
    experiment = release["retrieval"]
    titles = experiment["titles"]
    errors = []
    for case in experiment["holdout"]["cases"]:
        rank = case["rank"]
        if rank["full"] == 1:
            continue
        change = f"{rank['previous'] or '未召回'} → {rank['full'] or '未召回'}"
        candidates = "、".join(titles[key] for key in case["top3"]["full"]) or "无"
        errors.append([case["id"], case["question"], titles[case["target"]], change, candidates])
    rows = [
        line[2:-2].split(" | ") for line in render(release).splitlines() if line.startswith("| T")
    ]
    assert rows == errors


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    return Agent(Settings(tmp_path_factory.mktemp("controls")), LLMClient(mode="local"))


@pytest.fixture(scope="module")
def attribution_cases(agent):
    return {
        case["id"]: (case, reference(agent.warehouse, case))
        for case in cli.load_cases()
        if case["category"] == "attribution"
    }


# Single-turn baselines have enough information for the current-period aggregate,
# except for A04's missing delivery threshold. The five-step score must remain separate.
@pytest.mark.parametrize("variant", ["direct", "schema"])
@pytest.mark.parametrize(
    "example",
    [
        ("A01", "2025-10-01", "2025-12-31", "华东", "", "净GMV"),
        ("A02", "2025-10-01", "2025-12-31", "华东", "渠道", "退款率"),
        ("A03", "2025-11-01", "2025-11-30", "", "区域", "退款金额"),
        ("A04", "2025-07-01", "2025-09-30", "华北", "渠道", "履约延迟率"),
        ("A05", "2025-10-01", "2025-12-31", "华南", "渠道", "实付GMV"),
        ("A06", "2025-01-01", "2025-12-31", "", "区域", "平均配送天数"),
    ],
    ids=lambda example: example[0],
)
def test_single_turn_control_retains_current_read_without_drill_credit(
    agent, attribution_cases, variant, example
):
    key, since, until, area, group, measure = example
    case, gold = attribution_cases[key]
    run = ablate(agent, case, variant)
    assert not run.drills and not score_run(run, case, gold)["passed"]
    if key == "A04":
        assert run.status == "clarify" and "阈值" in run.message
        assert not run.rows and not run.sql
        return
    assert run.status == "completed" and run.rows, run.message
    columns = {group, measure} if group else {measure}
    assert all(set(row) == columns for row in run.rows)
    with closing(sqlite3.connect(agent.warehouse.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        control = db.execute(
            """
            SELECT CASE ? WHEN '区域' THEN u.region WHEN '渠道' THEN u.channel ELSE '' END AS label,
                   ROUND(SUM(o.paid_amount) - TOTAL(r.amount), 2) AS 净GMV,
                   ROUND(100.0 * COUNT(r.amount) / COUNT(*), 2) AS 退款率,
                   ROUND(TOTAL(r.amount), 2) AS 退款金额,
                   ROUND(SUM(o.paid_amount), 2) AS 实付GMV,
                   ROUND(AVG(o.delivery_days), 2) AS 平均配送天数
            FROM users u JOIN orders o USING (user_id) LEFT JOIN refunds r USING (order_id)
            WHERE u.is_test=0 AND o.status='paid' AND o.order_date BETWEEN ? AND ?
              AND (?='' OR u.region=?)
            GROUP BY label
            """,
            (group, since, until, area, area),
        ).fetchall()
    assert sorted((r.get(group, ""), r[measure]) for r in run.rows) == sorted(
        (r["label"], r[measure]) for r in control
    )


@pytest.mark.parametrize("variant", ["direct", "schema"])
def test_non_attribution_controls_retain_explicit_calendar_comparisons(agent, variant):
    case = {"id": "non-scored", "question": "2025 年华东按月净 GMV 同比", "category": "basic"}
    run = ablate(agent, case, variant)
    assert run.status == "completed" and not run.drills
    assert [(r["月份"], r["基期"]) for r in run.rows] == [
        (f"2025-{m:02}", f"2024-{m:02}") for m in range(1, 13)
    ]
