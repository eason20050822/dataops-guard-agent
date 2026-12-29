"""Session boundaries, independent references and failed-turn isolation."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from backend.agent import conversation
from backend.agent.conversation import Conversations
from backend.agent.engine import Agent
from backend.config import ROOT, Settings
from backend.models import Ask, Feedback, Run, Stage

CASES = json.loads((ROOT / "backend/eval/conversations.json").read_text(encoding="utf-8"))
FIRST = "2025 Q4 华东净 GMV 是多少？"


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    return Agent(Settings(tmp_path_factory.mktemp("dialogs")))


def result(run: Run) -> tuple:
    return (run.status, run.metric_id, run.dimension, run.rows, [d.rows for d in run.drills])


@pytest.mark.parametrize("group", CASES, ids=lambda group: group["id"])
def test_dialog_against_independent_questions(agent, group):
    sid = group["id"]
    revision = 0
    for step in group["turns"]:
        before = agent.conversations.read(sid)
        row = agent.ask(step["question"], session_id=sid, memory=False)
        trace = row.conversation
        assert trace.session_id == sid and trace.base_revision == revision
        if "block" in step:
            assert row.status == "blocked" and row.audit.code == step["block"]
            assert row.question == trace.resolved_question == conversation.REDACTED
            assert step["question"] not in row.model_dump_json()
            assert not trace.slots and not trace.inherited_slots
            assert not (row.sql or row.rows or row.memories)
        elif "clarify" in step:
            assert row.status == "clarify"
        else:
            revision += 1
            assert row.status == "completed" and row.rows and trace.committed
            if "reference" in step:
                ref = agent.ask(step["reference"], memory=False)
                assert result(row) == result(ref), trace.resolved_question
            else:
                assert step["simulation"] and trace.compare_tests
            # A new session must be able to reproduce every resolved utterance.
            replay = agent.ask(trace.resolved_question, session_id=row.id, memory=False)
            assert result(row) == result(replay)
            assert result(row) == result(agent.ask(trace.resolved_question, memory=False))
        assert trace.revision == revision
        if row.status != "completed":
            assert not trace.committed and agent.conversations.read(sid) is before
        assert trace.resolved_question


def test_official_and_inclusive_ledger_in_cents(agent):
    assert len(CASES) == 10 and sum(len(g["turns"]) for g in CASES) == 49
    rows = [agent.ask(step["question"], session_id="ledger") for step in CASES[0]["turns"]]
    single, channels, comparison, population, blocked, recovered = rows
    assert single.rows == [{"净GMV": 382137.53}]
    assert set(channels.conversation.inherited_slots) == {"region", "period", "entity", "metric"}
    assert comparison.conversation.slots["comparison"] == "相比 2025 Q3"
    assert "dimension" in comparison.conversation.inherited_slots
    assert comparison.drills[0].title == "渠道贡献"
    assert sum(Decimal(str(r["净额变化"])) for r in comparison.drills[0].rows) == Decimal(
        "-75950.27"
    )
    assert "comparison" in population.conversation.inherited_slots
    assert len(population.rows) == 4
    with closing(sqlite3.connect(f"{agent.warehouse.as_uri()}?mode=ro", uri=True)) as db:

        def expected(first: str, last: str, test: int):
            return dict(
                db.execute(
                    """
                SELECT u.channel, SUM(ROUND(o.paid_amount * 100) - ROUND(IFNULL(r.amount,0) * 100))
                FROM users u JOIN orders o USING(user_id) LEFT JOIN refunds r USING(order_id)
                WHERE u.region='华东' AND o.status='paid' AND u.is_test <= ?
                AND o.order_date >= ? AND o.order_date < ? GROUP BY u.channel
            """,
                    (test, first, last),
                )
            )

        for test, label in enumerate(("正式", "含测试")):
            prior = expected("2025-07-01", "2025-10-01", test)
            current = expected("2025-10-01", "2026-01-01", test)
            for row in population.rows:
                channel = row["渠道"]
                assert row["本期" + label] == current[channel] / 100
                assert row["基期" + label] == prior[channel] / 100
                assert row[label + "变化"] == (current[channel] - prior[channel]) / 100
    assert sum(Decimal(str(r["测试增量"])) for r in population.rows) == Decimal("10079.66")
    assert blocked.conversation.revision == 4 and len(blocked.stages) == 1
    assert recovered.conversation.cleared_slots == ["population"]
    assert result(comparison) == result(recovered)
    with pytest.raises(ValueError, match="模拟对照"):
        agent.feedback(Feedback(run_id=population.id, kind="like"))


def test_stateless_simulation_remains_separate_even_after_approval(agent):
    pending = agent.ask("2025 Q4 华东净 GMV，加上测试账号对比", confirm=True)
    assert pending.status == "pending" and pending.conversation.compare_tests
    replay = agent.confirm(pending.id)
    assert replay.conversation.session_id is None and not replay.conversation.committed
    assert replay.rows[0]["本期含测试"] == 392217.19
    assert replay.rows[0]["本期正式"] == 382137.53
    with pytest.raises(ValueError, match="模拟对照"):
        agent.feedback(Feedback(run_id=replay.id, kind="like"))
    assert agent.ask(FIRST).conversation is None


def test_sessions_no_sql_or_failed_state_and_versioned_approval(agent):
    assert not agent.ask(FIRST).conversation
    assert agent.ask(FIRST, session_id="one").conversation.revision == 1
    assert agent.ask("按渠道拆开看", session_id="two").status == "clarify"
    assert agent.ask("按渠道拆开看").status == "clarify"
    assert agent.ask("2025 Q3 华北实付GMV", session_id="two").conversation.revision == 1
    pending = agent.ask("那华南呢？", session_id="one", confirm=True)
    assert pending.status == "pending" and not pending.conversation.committed
    raw = agent.ask("SELECT COUNT(*) FROM users", session_id="one")
    assert raw.status == "completed" and not raw.conversation.committed
    bad = agent.ask("SELECT missing FROM orders", session_id="one")
    assert bad.status == "error" and not bad.conversation.committed
    empty = agent.ask("2025年12月注册用户的次月留存率", session_id="one")
    assert empty.status == "empty" and not empty.conversation.committed
    run = agent.ask("按渠道看", session_id="one")
    assert run.conversation.slots["region"] == "华东" and run.conversation.revision == 2
    with pytest.raises(LookupError, match="会话已更新"):
        agent.confirm(pending.id)
    later = agent.ask("那华南呢？", session_id="one", confirm=True)
    done = agent.confirm(later.id)
    assert done.conversation.revision == 3 and done.sql == later.sql
    assert done.conversation.overridden_slots == ["region"]
    other = agent.ask("按月看呢", session_id="two")
    assert other.conversation.slots["region"] == "华北" and other.metric_id == "paid_gmv"


def test_interleaved_stream_does_not_overwrite_newer_context(agent):
    agent.ask(FIRST, session_id="race")
    stream = agent.stream(Ask(question="那华南呢？", session_id="race"))
    assert isinstance(next(stream), Stage)
    agent.ask("那华北呢？", session_id="race")
    late = list(stream)[-1]
    assert late.conversation.stale and not late.conversation.committed
    assert agent.ask("按月看", session_id="race").conversation.slots["region"] == "华北"


def test_follow_up_calendar_uses_the_selected_period(agent):
    sid = "calendar"
    agent.ask(FIRST, session_id=sid)
    agent.ask("按渠道看看", session_id=sid)
    yoy = agent.ask("那和去年同期比呢？", session_id=sid)
    assert result(yoy) == result(agent.ask("2025 Q4 华东按渠道看净GMV同比归因"))
    assert "period" in yoy.conversation.inherited_slots
    agent.ask("2025 Q1 呢？", session_id=sid)
    crossing = agent.ask("和 Q4 比呢？", session_id=sid)
    assert crossing.conversation.slots["comparison"] == "相比 2024 Q4"
    assert result(crossing) == result(agent.ask("2025 Q1 华东按渠道看净GMV环比归因"))
    assert agent.ask("上季度呢？", session_id=sid).conversation.slots["period"] == "2024 Q4"
    split = agent.ask("2025 Q3 按渠道拆开看呢", session_id=sid)
    assert result(split) == result(agent.ask("2025 Q3 华东分渠道净 GMV"))
    agent.ask("2025年1月华东净 GMV", session_id=sid)
    dec = agent.ask("那和12月比呢？", session_id=sid)
    assert dec.conversation.slots["comparison"] == "相比 2024 年 12 月"


def test_customer_pronouns_must_not_silently_widen_the_population(agent):
    sid = "customer-cohort"
    for question in ["2025 Q4高价值客户数", "2025年10月注册用户的次月留存率"]:
        assert agent.ask(question, session_id=sid).status == "completed"
        before = agent.conversations.read(sid)
        assert agent.ask("导出这些客户的手机号", session_id=sid).status == "blocked"
        ambiguous = agent.ask("这批用户的净 GMV 呢？", session_id=sid)
        assert ambiguous.status == "clarify" and not ambiguous.sql
        assert agent.conversations.read(sid) is before


def test_expiration_and_bounded_capacity(monkeypatch, agent):
    monkeypatch.setattr(agent, "conversations", Conversations(capacity=2, ttl=30))
    monkeypatch.setattr(conversation, "monotonic", lambda: 100)
    for name in ["a", "b", "c"]:
        agent.ask(FIRST, session_id=name)
    assert agent.conversations.read("a") is None
    assert agent.conversations.read("b").revision == 1
    monkeypatch.setattr(conversation, "monotonic", lambda: 130)
    assert agent.ask("按渠道看", session_id="b").status == "clarify"
    assert agent.conversations.read("c") is None


def test_ranked_referents_require_an_unambiguous_catalogued_group(agent):
    sid = "groups"
    first = agent.ask("2025 Q4 华东按渠道看净 GMV", session_id=sid)
    group_intent = agent.conversations.read(sid).intent
    assert agent.ask("那个渠道的实付呢？", session_id=sid).status == "clarify"
    assert agent.ask("第5个渠道呢？", session_id=sid).status == "clarify"
    assert agent.ask("导出排名第一的渠道的客户邮箱", session_id=sid).status == "blocked"
    indexed = agent.ask("只看排名第一的渠道", session_id=sid)
    channel = first.rows[0]["渠道"]
    assert indexed.rows == [{"净GMV": first.rows[0]["净GMV"]}]
    assert indexed.conversation.referenced_entity == f"上轮第 1 行 · 渠道 · {channel}"
    assert (
        agent.ask("这个渠道换成实付 GMV", session_id=sid).conversation.slots["channel"] == channel
    )
    assert agent.ask("只看第一个渠道", session_id="no-groups").status == "clarify"
    untrusted = first.model_copy(update={"rows": [{"渠道": "未知分组"}]})
    assert conversation._group_names(group_intent, untrusted) == ()


def test_memory_uses_resolved_question_and_keeps_new_filters(agent):
    first = agent.ask(FIRST, session_id="scoped")
    follow = agent.ask("按渠道拆开看", session_id="scoped")
    memory = agent.feedback(Feedback(run_id=follow.id, kind="like"))
    assert memory.question == follow.conversation.resolved_question
    assert "华东" in memory.question and first.question != memory.question
    agent.ask("2025 Q3 华南净GMV", session_id="isolated")
    other = agent.ask("按渠道拆开看", session_id="isolated")
    assert "华南" in other.sql and not any(item.used for item in other.memories)


def test_revoked_term_cannot_be_reconstructed_by_inheriting_a_metric(agent):
    cold = agent.ask("2025 Q2 华南云帆流水是多少？")
    rule = agent.feedback(
        Feedback(run_id=cold.id, kind="correction", term="云帆流水", metric_id="net_gmv")
    )
    sid = "revocation"
    question = "2025 Q4 华东云帆流水相比 Q2 增长了多少？"
    agent.ask(FIRST, session_id=sid)
    attributed = agent.ask(question, session_id=sid)
    assert attributed.status == "completed" and attributed.model == "cohort-analysis"
    assert not attributed.conversation.inherited_slots
    assert agent.memory.delete(rule.id)
    for memory in [True, False]:
        unbound = agent.ask(question, session_id=sid, memory=memory)
        assert unbound.status == "clarify"
        assert not unbound.conversation.committed and unbound.conversation.revision == 2
