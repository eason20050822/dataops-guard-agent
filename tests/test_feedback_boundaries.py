"""Feedback follows the reviewed source even if execution takes a different path."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shutil import copyfile
from threading import Barrier

import pytest

from backend.agent.engine import Agent
from backend.config import Settings
from backend.llm import LLMClient
from backend.models import Feedback
from backend.warehouse import ensure_warehouse


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    return ensure_warehouse(tmp_path_factory.mktemp("feedback") / "warehouse.sqlite3")


@pytest.fixture
def agent(tmp_path: Path, snapshot: Path) -> Agent:
    settings = Settings(tmp_path)
    copyfile(snapshot, settings.warehouse)
    return Agent(settings, LLMClient(mode="local"))


def reopen(agent: Agent) -> Agent:
    return Agent(agent.settings, LLMClient(mode="local"))


def bind(agent: Agent, term: str, metric: str):
    initial = agent.ask("2025年第二季度华南" + term, memory=False)
    assert initial.status == "clarify"
    return agent.feedback(
        Feedback(run_id=initial.id, kind="correction", term=term, metric_id=metric)
    )


@pytest.mark.parametrize(
    ("term", "metric", "title", "question"),
    [
        ("严选流水", "net_gmv", "净GMV", "为什么2025 Q4华东严选流水下滑？"),
        ("审定流水", "net_gmv", "净GMV", "2025年第四季度华北审定流水相比第二季度下降多少"),
        ("蓝标笔数", "order_count", "支付订单数", "2025年11月华东蓝标笔数与10月环比"),
        ("售后红线", "refund_amount", "退款金额", "2025年11月15日至30日华东售后红线较上月同期"),
    ],
)
def test_attribution_feedback_never_creates_a_standalone_copy_of_a_binding(
    agent, term, metric, title, question
):
    saved = bind(agent, term, metric)
    canonical = agent.ask(question.replace(term, title), memory=False)
    assert canonical.status == "completed" and canonical.drills

    pending = agent.ask(question, confirm=True)
    assert pending.status == "pending" and pending.sql == canonical.sql != saved.sql
    assert [d.sql for d in pending.drills] == [d.sql for d in canonical.drills]
    # The client cannot change the provenance of the eventual feedback.
    pending.memories.clear()
    approved = agent.confirm(pending.id)
    assert approved.model == "cohort-analysis" and approved.metric_id == metric
    assert approved.rows == canonical.rows and approved.drills == canonical.drills
    assert [m.id for m in approved.memories if m.used] == [saved.id]
    approved.memories.clear()

    assert agent.feedback(Feedback(run_id=approved.id, kind="like")) == saved
    note = "已核对指定的两期范围"
    annotated = agent.feedback(Feedback(run_id=approved.id, kind="correction", note=note))
    assert annotated == saved.model_copy(update={"note": note})
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=approved.id, kind="correction", sql=saved.sql))
    assert reopen(agent).memory.list_all() == [annotated]

    assert agent.memory.delete(saved.id)
    cold = reopen(agent).ask(question)
    assert cold.status == "clarify" and not (cold.sql or cold.rows or cold.memories)


@pytest.mark.parametrize("change", ["delete", "replace", "recreate"])
def test_a_pending_comparison_cannot_reinstate_a_changed_term(agent, change):
    term = "严选流水"
    saved = bind(agent, term, "net_gmv")
    question = "2025年12月华东严选流水与10月比较"
    pending = agent.ask(question, confirm=True)
    assert pending.status == "pending"
    writer = reopen(agent)
    with pytest.raises(LookupError):
        writer.confirm(pending.id)
    if change in {"delete", "recreate"}:
        assert writer.memory.delete(saved.id)
    if change == "replace":
        updated = bind(writer, term, "paid_gmv")
        assert updated.id == saved.id
    if change == "recreate":
        updated = bind(writer, term, "net_gmv")
        assert updated.id != saved.id
    expected = writer.memory.list_all()

    # Approval consumes the exact reviewed SQL. A stale like or annotation
    # must still fail under the current, independently committed vocabulary.
    approved = agent.confirm(pending.id)
    assert approved.status == "completed" and approved.sql == pending.sql
    assert approved.metric_id == "net_gmv"
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=approved.id, kind="like"))
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=approved.id, kind="correction", note="旧答案"))
    assert reopen(agent).memory.list_all() == expected


def test_explicit_rebinding_requires_a_fresh_question_after_revocation(agent):
    term = "严选流水"
    saved = bind(agent, term, "net_gmv")
    reviewed = agent.ask(saved.question)
    assert reviewed.model == "reviewed-term"
    form = Feedback(run_id=reviewed.id, kind="correction", term=term, metric_id="paid_gmv")
    with pytest.raises(ValueError):
        agent.feedback(form)
    assert agent.memory.list_all() == [saved]
    assert reopen(agent).memory.delete(saved.id)
    with pytest.raises(ValueError):
        agent.feedback(form)
    assert not reopen(agent).memory.list_all()
    fresh = bind(agent, term, "paid_gmv")
    assert fresh.id != saved.id and reopen(agent).ask(saved.question).metric_id == "paid_gmv"


MEMBERS = "2025年华东蓝标会员有多少？"
ALL_MEMBERS = "SELECT COUNT(*) AS members FROM users WHERE is_test = 0 AND region = '华东'"
NEW_MEMBERS = ALL_MEMBERS + " AND signup_date >= '2025-01-01'"


def correct_members(agent: Agent, sql: str):
    result = agent.ask(MEMBERS)
    return agent.feedback(Feedback(run_id=result.id, kind="correction", sql=sql))


def test_old_notes_and_likes_do_not_roll_back_a_newer_sql(agent):
    original = correct_members(agent, ALL_MEMBERS)
    old = agent.ask("请问，2025年华东蓝标会员是多少？")
    assert old.model == "reviewed-sql" and old.sql == original.sql
    writer = reopen(agent)
    current = correct_members(writer, NEW_MEMBERS)
    assert current.id == original.id and current.sql != original.sql
    assert writer.ask(MEMBERS).rows != old.rows
    assert agent.feedback(Feedback(run_id=old.id, kind="like")) == current

    # Both a note-only form and the UI's prefilled old SQL mean the same thing.
    for sql in (None, old.sql):
        with pytest.raises(ValueError):
            agent.feedback(Feedback(run_id=old.id, kind="correction", note="按旧口径补充", sql=sql))
    assert reopen(agent).memory.list_all() == [current]
    refreshed = agent.ask(MEMBERS)
    assert refreshed.sql == current.sql
    note = agent.feedback(Feedback(run_id=refreshed.id, kind="correction", note="仅本年新注册"))
    assert note.id == current.id and note.sql == current.sql and note.note == "仅本年新注册"


@pytest.mark.parametrize("recreate", [False, True])
def test_old_sql_feedback_cannot_follow_a_deleted_entry_even_when_sql_is_identical(agent, recreate):
    original = correct_members(agent, ALL_MEMBERS)
    old = agent.ask(MEMBERS)
    assert old.model == "reviewed-sql"
    writer = reopen(agent)
    assert writer.memory.delete(original.id)
    expected = []
    if recreate:
        replacement = correct_members(writer, ALL_MEMBERS)
        assert replacement.sql == original.sql and replacement.id != original.id
        expected.append(replacement)
    for feedback in (
        Feedback(run_id=old.id, kind="like"),
        Feedback(run_id=old.id, kind="correction", note="旧会话说明"),
        Feedback(run_id=old.id, kind="correction", sql=NEW_MEMBERS),
    ):
        with pytest.raises(ValueError):
            agent.feedback(feedback)
    assert reopen(agent).memory.list_all() == expected


def test_an_unaware_note_only_form_cannot_overwrite_a_new_correction(agent):
    question = "2025年华东支付订单数"
    original = agent.ask(question, memory=False)
    assert original.status == "completed" and not original.memories
    writer = reopen(agent)
    revised_sql = writer.ask("2025年华东有效订单数", memory=False).sql
    corrected = writer.feedback(
        Feedback(run_id=writer.ask(question).id, kind="correction", sql=revised_sql)
    )
    assert corrected.sql != original.sql
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=original.id, kind="correction", note="旧表单补充"))
    assert reopen(agent).memory.list_all() == [corrected]


def test_a_simultaneous_note_cannot_undo_the_reviewers_sql(agent):
    previous = correct_members(agent, ALL_MEMBERS)
    editor = reopen(agent)
    review = agent.ask(MEMBERS)
    note = editor.ask(MEMBERS)
    assert review.sql == note.sql == previous.sql
    ready = Barrier(2, timeout=10)

    def revise():
        ready.wait()
        return agent.feedback(Feedback(run_id=review.id, kind="correction", sql=NEW_MEMBERS))

    def annotate():
        ready.wait()
        try:
            saved = editor.feedback(Feedback(run_id=note.id, kind="correction", note="旧口径"))
        except ValueError as exc:
            # If the SQL committed first, the annotation must see the change.
            assert "重新问数" in str(exc)
        else:
            assert saved.id == previous.id and saved.sql == previous.sql

    with ThreadPoolExecutor(max_workers=2) as pool:
        change, annotation = pool.submit(revise), pool.submit(annotate)
        updated = change.result()
        annotation.result()
    assert updated.id == previous.id and updated.sql != previous.sql
    assert reopen(agent).memory.list_all() == [updated]
