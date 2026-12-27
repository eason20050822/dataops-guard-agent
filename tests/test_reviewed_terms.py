"""Test reviewed vocabulary at the HTTP, planner and persistence boundaries."""

import asyncio
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from pathlib import Path

import httpx
import pytest

from backend.agent.engine import Agent
from backend.api.app import create_app
from backend.config import Settings
from backend.guardrails import execute_readonly
from backend.llm import LLMClient
from backend.memory import MemoryStore
from backend.memory.terms import validate_term
from backend.models import Feedback
from backend.warehouse import ensure_warehouse

TERM = "严选流水"
TRAIN = "2025 Q2 华南严选流水是多少？"
FOLLOW_UP = "请分渠道看2025 Q4华东的严选流水"
BINDING = {"term": TERM, "metric_id": "valid_gmv"}
SQL = "SELECT COUNT(*) AS 单量 FROM orders"


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return ensure_warehouse(tmp_path_factory.mktemp("vocabulary") / "warehouse.sqlite3")


@pytest.fixture
def settings(tmp_path: Path, snapshot: Path) -> Settings:
    settings = Settings(tmp_path)
    shutil.copyfile(snapshot, settings.warehouse)
    return settings


@pytest.fixture
def agent(settings: Settings) -> Agent:
    return Agent(settings, LLMClient(mode="local"))


def teach(agent: Agent, question: str = TRAIN, binding: dict | None = None):
    result = agent.ask(question)
    return agent.feedback(Feedback(run_id=result.id, kind="correction", **(binding or BINDING)))


@asynccontextmanager
async def client(settings: Settings):
    app = create_app(settings, LLMClient(mode="local"))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as http,
    ):
        yield http


async def ask(http: httpx.AsyncClient, question: str, **options) -> dict:
    response = await http.post("/api/ask", json={"question": question, **options})
    return response.raise_for_status().json()


def test_directory_only_advertises_bindings_that_execute(settings: Settings):
    """Every displayed target must accept feedback and re-plan a second time window."""

    async def exercise():
        async with client(settings) as http:
            directory = (await http.get("/api/metrics")).raise_for_status().json()
            filtered = (await http.get("/api/metrics", params={"q": "有效 GMV"})).json()
            valid = {m["id"] for m in directory if m["bindable"]}
            assert len(valid) >= 36 and "valid_gmv" in valid
            assert filtered[0]["id"] == "valid_gmv"
            assert all(m["bindable"] == (m["id"] in valid) for m in filtered)
            for card in directory:
                metric = card["id"]
                if not card["bindable"]:
                    with pytest.raises(ValueError):
                        validate_term(TRAIN, TERM, metric)
                    continue
                # Calendar-year windows also work for campaigns and signup cohorts.
                initial = await ask(http, "2025 年严选流水")
                assert initial["status"] == "clarify", metric
                response = await http.post(
                    "/api/feedback",
                    json={
                        "run_id": initial["id"],
                        "kind": "correction",
                        "term": TERM,
                        "metric_id": metric,
                    },
                )
                stored = response.raise_for_status().json()
                again = await ask(http, "2024 年严选流水")
                assert again["status"] == "completed" and again["rows"], metric
                assert again["metric_id"] == metric and again["model"] == "reviewed-term"
                assert again["sql"] != stored["sql"], metric
                (await http.delete(f"/api/memories/{stored['id']}")).raise_for_status()
            assert (await http.get("/api/memories")).json() == []

    asyncio.run(exercise())


def test_http_restarts_recompile_scope_and_persist_revocation(settings: Settings):
    # Use an independent query over the same snapshot. A full refund excludes an
    # order, whereas a partial refund contributes the entire original paid amount.
    reference = execute_readonly(
        settings.warehouse,
        """
        SELECT u.channel, SUM(ROUND(100*o.paid_amount)) AS cents
        FROM users u JOIN orders o ON o.user_id=u.user_id
        WHERE u.is_test=0 AND u.region='华东' AND o.status='paid'
          AND o.order_date>='2025-10-01' AND o.order_date<'2026-01-01'
          AND NOT EXISTS (
            SELECT 1 FROM refunds f WHERE f.order_id=o.order_id AND f.amount>=o.paid_amount
          )
        GROUP BY u.channel
    """,
    )
    expected = {r["channel"]: r["cents"] for r in reference}
    assert len(expected) == 4

    async def exercise():
        async with client(settings) as http:
            cold = await ask(http, FOLLOW_UP)
            initial = await ask(http, TRAIN)
            assert cold["status"] == initial["status"] == "clarify"
            payload = {"run_id": initial["id"], "kind": "correction", **BINDING}
            assert (
                await http.post("/api/feedback", json=payload | {"sql": SQL})
            ).status_code == 422
            assert (
                await http.post("/api/feedback", json=payload | {"kind": "like"})
            ).status_code == 422
            assert (await http.get("/api/memories")).json() == []
            stored = (await http.post("/api/feedback", json=payload)).raise_for_status().json()
            assert stored["term"] == TERM and stored["metric_id"] == "valid_gmv"
        async with client(settings) as http:
            off = await ask(http, FOLLOW_UP, memory=False)
            assert off["status"] == "clarify" and not off["memories"]
            pending = await ask(http, FOLLOW_UP, confirm=True)
            assert pending["status"] == "pending" and not pending["rows"]
            assert pending["sql"] != stored["sql"] and "华南" not in pending["sql"]
            endpoint = f"/api/confirm/{pending['id']}"
            warm = (await http.post(endpoint)).raise_for_status().json()
            assert warm["status"] == "completed" and warm["sql"] == pending["sql"]
            assert warm["model"] == "reviewed-term" and warm["dimension"] == "渠道"
            assert [m["id"] for m in warm["memories"] if m["used"]] == [stored["id"]]
            assert {r["渠道"]: round(r["有效GMV"] * 100) for r in warm["rows"]} == expected
            assert (await http.post(endpoint)).status_code == 409
            removed = await http.delete(f"/api/memories/{stored['id']}")
            assert removed.raise_for_status().json() == {"deleted": True}
        async with client(settings) as http:
            reverted = await ask(http, FOLLOW_UP)
            assert reverted["status"] == cold["status"]
            assert not reverted["rows"] and not reverted["memories"]
            canonical = await ask(http, FOLLOW_UP.replace(TERM, "有效 GMV"))
            assert canonical["rows"] == warm["rows"]

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "term",
    [
        "有效客单价",  # exact glossary title
        "店铺复购率",  # contains a formal metric
        "退款订",  # fragment of 退款订单数
        "有效客",  # fragment of 有效客单价
        "上个月严选流水",
        "前十名流水",
        "每月严选流水",
        "华东严选流水",
        "严选流\u200b水",
        "严选流\x00水",
        "严选流2水",
    ],
)
def test_names_cannot_absorb_conditions_or_shadow_a_formal_metric(term: str):
    with pytest.raises(ValueError):
        validate_term(f"请查{term}", term, "valid_gmv")


@pytest.mark.parametrize(
    ("question", "metric"),
    [("请查别的口径", "valid_gmv"), (TERM + TERM, "valid_gmv"), (TRAIN, "not_a_metric")],
)
def test_binding_requires_one_literal_occurrence_and_a_real_target(question: str, metric: str):
    with pytest.raises(ValueError):
        validate_term(question, TERM, metric)


def test_conflicting_mentions_never_choose_an_arbitrary_binding(agent: Agent):
    teach(agent)
    teach(agent, "2024 年二购渗透率", {"term": "二购渗透率", "metric_id": "repeat_rate"})
    for question in (
        "严选流水和二购渗透率",
        "严选流水与 2024 年严选流水相比",
        "严选流水与净 GMV 的差额",
        "2025 年非严选流水",
        "不含华南的严选流水",
    ):
        result = agent.ask(question)
        assert result.status == "clarify", question
        assert not (result.sql or result.rows or any(m.used for m in result.memories))
    canonical = agent.ask("2025 Q4 华东的有效客单价")
    assert canonical.status == "completed" and canonical.metric_id == "valid_aov"
    assert not any(m.used for m in canonical.memories)


def test_binding_cannot_be_approved_from_raw_sql_or_an_attribution(agent: Agent):
    for question in (
        "SELECT COUNT(*) AS 严选流水 FROM orders",
        "为什么 2025 Q4 华东净 GMV 下滑？",
    ):
        result = agent.ask(question)
        assert result.status == "completed"
        with pytest.raises(ValueError):
            agent.feedback(Feedback(run_id=result.id, kind="correction", **BINDING))
    assert not agent.memory.list_all()


def test_additive_migration_preserves_v1_and_prioritizes_a_term_across_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """An approved term outranks even an exact older SQL when transferring a definition."""
    path = tmp_path / "existing.sqlite3"
    question = "华北严选流水"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE agent_memories (
                id TEXT PRIMARY KEY, intent TEXT NOT NULL UNIQUE, question TEXT NOT NULL,
                sql TEXT NOT NULL, note TEXT NOT NULL, kind TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )
        """)
        db.execute(
            "INSERT INTO agent_memories VALUES ('v1',?,?,?,'旧查询','like','2024','2024')",
            (question, question, SQL),
        )
    store = MemoryStore(path)
    [legacy] = store.list_all()
    assert legacy.id == "v1" and legacy.term == legacy.metric_id == ""
    bound = store.save(TRAIN, SQL, "", "correction", **BINDING)
    store.save("2025 净 GMV", SQL, "", "like")
    reopened = MemoryStore(path)
    assert len(reopened.list_all()) == 3
    monkeypatch.setattr("backend.memory.store._RECENT_LIMIT", 1)
    assert reopened.search(question, k=1)[0].id == bound.id
    assert reopened.delete(bound.id)
    assert reopened.search(question, k=1)[0].id == legacy.id


def test_likes_and_annotations_do_not_demote_or_duplicate_a_binding(agent: Agent):
    saved = teach(agent)
    for question in (TRAIN, FOLLOW_UP):
        repeat = agent.ask(question)
        assert repeat.model == "reviewed-term"
        assert agent.feedback(Feedback(run_id=repeat.id, kind="like")).id == saved.id
        note = "财务已复核" + repeat.period
        updated = agent.feedback(Feedback(run_id=repeat.id, kind="correction", note=note))
        [current] = agent.memory.list_all()
        assert current == updated
        assert current.note == note and current.id == saved.id
        assert current.term == TERM and current.metric_id == "valid_gmv"
        assert current.question == TRAIN and current.sql == saved.sql
        with pytest.raises(ValueError):
            agent.feedback(Feedback(run_id=repeat.id, kind="correction", sql=SQL))
        assert agent.memory.list_all() == [updated]


def test_a_stale_form_does_not_resurrect_a_revoked_or_replaced_binding(agent: Agent):
    saved = teach(agent)
    old = agent.ask(FOLLOW_UP)
    assert agent.memory.delete(saved.id)
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=old.id, kind="like"))
    assert not agent.memory.list_all()
    new = teach(agent, binding={"term": TERM, "metric_id": "net_gmv"})
    assert new.id != saved.id
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=old.id, kind="correction", note="不同口径的旧备注"))
    assert agent.memory.list_all() == [new]
    assert agent.ask(FOLLOW_UP).metric_id == "net_gmv"


def test_an_older_sql_review_cannot_erase_a_concurrent_binding(agent: Agent):
    old = agent.ask(TRAIN)
    saved = teach(agent)
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=old.id, kind="correction", sql=SQL))
    assert agent.memory.list_all() == [saved]
    reviewed = agent.feedback(
        Feedback(run_id=old.id, kind="correction", sql=saved.sql, note="人工复核一致")
    )
    assert reviewed.id == saved.id and reviewed.term == saved.term
    assert reviewed.metric_id == saved.metric_id and reviewed.note == "人工复核一致"


def test_latest_explicit_binding_wins_and_old_receipts_cannot_change_it(agent: Agent):
    first = agent.ask(TRAIN)
    second = agent.ask(TRAIN)
    original = agent.feedback(Feedback(run_id=first.id, kind="correction", **BINDING))
    old_result = agent.ask(FOLLOW_UP)
    changed = agent.feedback(
        Feedback(run_id=second.id, kind="correction", term=TERM, metric_id="net_gmv")
    )
    assert original.id == changed.id
    assert agent.memory.list_all() == [changed]
    assert old_result.metric_id == "valid_gmv"
    with pytest.raises(ValueError):
        agent.feedback(Feedback(run_id=old_result.id, kind="correction", note="已过时的口径说明"))
    new_result = agent.ask(FOLLOW_UP)
    assert new_result.metric_id == "net_gmv" and new_result.rows != old_result.rows
    assert agent.memory.list_all() == [changed]


def test_reviewed_scope_stays_local_and_policy_still_precedes_recall(agent: Agent):
    def fail_on_model_request(request: httpx.Request):
        pytest.fail("A reviewed term must use the local compiler")

    teach(agent)
    configured = LLMClient(
        mode="remote",
        model="mock",
        base_url="http://127.0.0.1/v1",
        transport=httpx.MockTransport(fail_on_model_request),
    )
    reopened = Agent(agent.settings, configured)
    success = reopened.ask(FOLLOW_UP)
    assert (
        success.status == "completed"
        and success.mode == "local"
        and success.model == "reviewed-term"
    )
    rejected = reopened.ask(FOLLOW_UP + "，附上手机号")
    assert rejected.status == "blocked" and rejected.audit.layer == "pii"
    assert not (rejected.sql or rejected.rows or rejected.memories)


def test_concurrent_submissions_remain_unambiguous_across_writers(tmp_path: Path):
    path = tmp_path / "shared.sqlite3"

    def write(pair: tuple[str, str]):
        region, metric = pair
        try:
            return MemoryStore(path).save(
                region + TERM, SQL, "", "correction", term=TERM, metric_id=metric
            )
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = list(pool.map(write, [("华北", "valid_gmv"), ("西部", "net_gmv")]))
    store = MemoryStore(path)
    [winner] = store.list_all()
    assert [record for record in saved if record] == [winner]
    with pytest.raises(ValueError):
        store.save(
            "请查本店严选流水", SQL, "", "correction", term="本店严选流水", metric_id="net_gmv"
        )
    assert store.list_all() == [winner]


def test_reopening_revalidates_legacy_bindings_before_reuse(tmp_path: Path):
    path = tmp_path / "stale.sqlite3"
    store = MemoryStore(path)
    item = store.save(TRAIN, SQL, "", "correction", **BINDING)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE agent_memories SET metric_id='retired_metric' WHERE id=?", (item.id,))
    reopened = MemoryStore(path)
    assert reopened.search(TRAIN) == reopened.list_all() == []
