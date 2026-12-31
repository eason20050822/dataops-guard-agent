"""Scripted transports exercise failure paths only. No inference scores come from mocks."""

import json
import sqlite3
from shutil import copyfile

import httpx
import pytest

from backend.agent import healing
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.healing import ExecutionFailed, run_with_repair
from backend.config import Settings
from backend.contracts.compiler import compile_contract
from backend.contracts.models import ContractAudit
from backend.contracts.runtime import ContractRunner
from backend.guardrails import GuardViolation, execute_readonly, guard_sql
from backend.llm import LLMClient
from backend.llm.client import ContractFeedback, _diagnostic
from backend.models import Feedback
from backend.warehouse import ensure_warehouse

Q = "2025 年 9 月华南各渠道实付 GMV"
GOOD = """
SELECT u.channel AS channel_key, ROUND(SUM(o.paid_amount),2) AS gmv
FROM orders AS o JOIN users AS u ON o.user_id=u.user_id
WHERE o.order_date BETWEEN '2025-09-01' AND '2025-09-30'
AND u.region='华南' AND u.is_test = 0 AND o.status = 'paid'
GROUP BY u.channel
"""
BAD_FIELD = GOOD.replace("paid_amount", "pay_rmb")
DRIFT = GOOD.replace("AND u.is_test = 0", "").replace("u.channel", "u.region")
BAD_SQL = "SELECT FROM"
UNSAFE = "SELECT phone FROM users"


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return ensure_warehouse(tmp_path_factory.mktemp("contract") / "warehouse.sqlite3")


@pytest.fixture
def agent(db, tmp_path):
    settings = Settings(tmp_path)
    copyfile(db, settings.warehouse)
    return Agent(settings, LLMClient(mode="local"))


def _script(*sql):
    messages = []
    responses = iter(sql)

    def reply(request):
        payload = json.loads(request.content)
        messages.append(json.loads(payload["messages"][-1]["content"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": next(responses)}}]})

    client = LLMClient(
        mode="remote",
        model="fixture",
        base_url="http://127.0.0.1/v1",
        transport=httpx.MockTransport(reply),
    )
    return client, messages


def _runner(path, **kwargs):
    binding = ContractAudit(contract=compile_contract(ground(Q, [])))
    return ContractRunner(path, binding, **kwargs)


def test_generation_checks_every_revision_and_shares_one_budget(agent, monkeypatch):
    # Valid syntax, wrong field, then a runnable rewrite which drops two obligations.
    agent.llm, messages = _script(BAD_SQL, BAD_FIELD, DRIFT, GOOD)
    executed = []

    def watched(path, sql):
        executed.append(sql)
        return execute_readonly(path, sql)

    monkeypatch.setattr(healing, "execute_readonly", watched)
    result = agent.ask(Q, session_id="serial")
    assert result.status == "completed", result.message
    assert executed == [guard_sql(GOOD)]
    assert result.rows == execute_readonly(agent.warehouse, GOOD)
    assert [s.status for s in result.contract_audit.attempts] == [
        "syntax",
        "semantic",
        "semantic",
        "accepted",
    ]
    assert [s.index for s in result.contract_audit.attempts] == [1, 2, 3, 4]
    assert [r.succeeded for r in result.repairs] == [False, False, True]
    assert [r.attempt for r in result.repairs] == [1, 2, 3]
    assert len(messages) == 4
    assert all(
        msg["question"] == Q and msg["context"] == messages[0]["context"] for msg in messages
    )
    assert "diagnostic" not in messages[0]
    assert "pay_rmb" in messages[2]["diagnostic"]
    note = messages[3]["diagnostic"]
    assert "本次改写丢失" in note and "剔除测试账号" in note and "分组粒度" in note
    assert "users.is_test = 0" in note and "GROUP BY users.channel" in note
    assert all(str(row["gmv"]) not in note for row in result.rows)
    changes = {d.clause: d for d in result.contract_audit.attempts[2].changes}
    assert changes["WHERE"].removed == ("users.is_test = 0",)
    assert changes["GROUP BY"].lost == ("分组粒度",)
    assert result.conversation.committed and result.conversation.revision == 1


def test_syntax_and_contract_exhaust_one_budget(agent):
    agent.llm, messages = _script(BAD_SQL, BAD_FIELD, DRIFT, GOOD.replace("'华南'", "'华东'"))
    result = agent.ask(Q, session_id="cap")
    assert result.status == "error" and not result.rows
    assert len(result.repairs) == 3 and len(messages) == 4
    assert not any(r.succeeded for r in result.repairs)
    assert not result.conversation.committed and agent.conversations.read("cap") is None


def test_repeat_candidate_is_terminated_even_if_reformatted(agent):
    agent.llm, messages = _script(DRIFT, guard_sql(DRIFT))
    result = agent.ask(Q)
    assert len(messages) == 2 and result.status == "error"
    assert [s.status for s in result.contract_audit.attempts] == ["semantic", "duplicate"]
    assert not result.rows


def test_invalid_revision_cannot_leak_or_advance_session(agent):
    previous = agent.ask("2025 年 9 月华南实付 GMV", session_id="active")
    assert previous.status == "completed"
    state = agent.conversations.read("active")
    agent.llm, messages = _script(DRIFT, UNSAFE)
    result = agent.ask("那按渠道看呢？", session_id="active")
    assert len(messages) == 2 and result.status == "blocked"
    assert not result.contract_audit and not result.sql and not result.rows
    assert "phone" not in result.model_dump_json()
    assert agent.conversations.read("active") is state


@pytest.mark.parametrize("candidate, expected", [(DRIFT, "error"), (GOOD, "completed")])
def test_confirmation_binds_candidate_no_sql_before_approval_and_no_waiver(
    candidate, expected, agent, monkeypatch
):
    from backend.contracts import probes, runtime

    agent.llm, messages = _script(candidate)
    with monkeypatch.context() as scoped:

        def denied(*args, **kwargs):
            pytest.fail("attempted a warehouse read before confirmation")

        scoped.setattr(healing, "execute_readonly", denied)
        scoped.setattr(probes, "execute_readonly", denied)
        scoped.setattr(runtime, "hints", denied)
        pending = agent.ask(Q, confirm=True)
    assert pending.status == "pending"
    (step,) = pending.contract_audit.attempts
    assert step.status == "preview" and not step.probes
    pending.sql, pending.contract_audit = "SELECT 1", None
    decided = agent.confirm(pending.id)
    assert decided.status == expected and len(messages) == 1
    assert decided.sql == guard_sql(candidate)
    assert decided.contract_audit.attempts[0].status != "preview"
    assert bool(decided.rows) == (expected == "completed")
    with pytest.raises(LookupError):
        agent.confirm(pending.id)


def test_syntax_repair_happens_before_approval_and_never_spends_a_second_budget(agent):
    agent.llm, messages = _script(BAD_SQL, GOOD)
    pending = agent.ask(Q, confirm=True)
    assert len(messages) == 2 and pending.status == "pending"
    decided = agent.confirm(pending.id)
    assert [s.status for s in decided.contract_audit.attempts] == ["syntax", "accepted"]
    assert len(messages) == 2 and decided.repairs[0].succeeded


def test_sqlite_error_is_not_exposed_to_the_model(db, monkeypatch):
    error = sqlite3.OperationalError("invalid data at a private location")
    observed = []
    runner = _runner(db, on_error=observed.append)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(healing, "execute_readonly", fail)
    feedback = []
    with pytest.raises(ExecutionFailed):
        runner.execute(GOOD, lambda sql, issue, n: feedback.append(issue))
    assert observed == [error] and feedback == ["invalid SQL"]
    assert "private" not in runner.audit.model_dump_json()
    assert runner.audit.attempts[0].status == "execution"
    assert _diagnostic("请去除筛选的建议") != "请去除筛选的建议"
    assert _diagnostic(ContractFeedback("复核时间边界")) == "复核时间边界"


def test_semantic_route_has_only_one_owner_for_history_and_timeouts(db):
    with pytest.raises(ValueError):
        run_with_repair(db, GOOD, None, prior=[], semantic=_runner(db))
    with pytest.raises(ValueError):
        run_with_repair(db, GOOD, None, timeout_ms=1, semantic=_runner(db))
    with pytest.raises(GuardViolation):
        _runner(db).execute(UNSAFE, lambda *args: pytest.fail("forbidden retry"))


def test_review_does_not_allow_storing_drift_or_running_it(agent, monkeypatch):
    original = agent.ask(Q)
    assert original.status == "completed"

    def forbid(*args, **kwargs):
        pytest.fail("unverified manual correction reached execution")

    monkeypatch.setattr(healing, "execute_readonly", forbid)
    for wrong in (DRIFT, GOOD.replace("2025-09-30", "2025-09-29"), BAD_FIELD):
        with pytest.raises(ValueError):
            agent.feedback(Feedback(run_id=original.id, kind="correction", sql=wrong))
        assert not agent.memory.list_all() and agent.audit.recent(1)[0].code == "feedback_contract"


def test_a_stricter_review_is_never_a_silent_override_of_a_paid_metric(agent):
    original = agent.ask(Q)
    narrower = agent.ask(Q.replace("实付", "有效"))
    agent.feedback(Feedback(run_id=original.id, kind="correction", sql=narrower.sql))
    recalled = agent.ask(Q)
    assert recalled.status == "error" and not recalled.rows
    assert recalled.contract_audit.contract.metric == "paid_gmv"
    assert recalled.contract_audit.attempts[-1].status == "semantic"
    assert agent.ask(Q, memory=False).rows == original.rows


def test_approved_vocabulary_and_follow_up_are_bound_to_fresh_slots(agent):
    phrase = "蓝标流水"
    question = "2025 Q1 华北" + phrase
    initial = agent.ask(question)
    agent.feedback(Feedback(run_id=initial.id, kind="correction", term=phrase, metric_id="net_gmv"))
    first = agent.ask(question, session_id="vocab")
    assert first.status == "completed"
    binding = first.contract_audit.contract
    assert binding.reviewed_metric == binding.metric == "net_gmv"
    next_run = agent.ask("那按渠道看呢？", session_id="vocab")
    assert next_run.status == "completed"
    c = next_run.contract_audit.contract
    assert c.inherited and c.metric == "net_gmv" and c.dimension == "渠道"
    assert c.reviewed_metric == "net_gmv"
    assert c.start == binding.start and c.end == binding.end
    assert next_run.rows == agent.ask("2025 Q1 华北各渠道净 GMV", memory=False).rows
    switched = agent.ask("改成实付 GMV", session_id="vocab")
    assert switched.status == "completed"
    assert not switched.contract_audit.contract.reviewed_metric
