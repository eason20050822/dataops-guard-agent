"""SSE boundaries under interleaving, cancellation, malformed input, and restarts."""

import asyncio
import json
import shutil
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from backend.agent import engine
from backend.api.app import create_app, sse
from backend.config import Settings
from backend.guardrails import execute_readonly
from backend.llm import LLMClient
from backend.models import STAGES, Ask, Run, Stage
from backend.warehouse import ensure_warehouse

pytestmark = pytest.mark.anyio
STREAM = "/api/ask/stream"
QUESTION = "2025 年华北净 GMV"
EMPTY = "SELECT user_id FROM users WHERE user_id < 0"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return ensure_warehouse(tmp_path_factory.mktemp("sse") / "warehouse.sqlite3")


@pytest.fixture
def settings(tmp_path: Path, snapshot: Path):
    runtime = Settings(tmp_path)
    shutil.copyfile(snapshot, runtime.warehouse)
    return runtime


@asynccontextmanager
async def server(settings):
    app = create_app(settings, LLMClient(mode="local"))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        yield app, client


def decode(response: httpx.Response) -> Run:
    """Validate wire events against typed contracts, including truncated paths."""
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    payloads = [
        line.removeprefix("data: ")
        for line in response.raise_for_status().text.split("\n")
        if line.startswith("data: ")
    ]
    assert len(payloads) >= 2
    result = Run.model_validate_json(payloads.pop())
    assert result.stages == [Stage.model_validate_json(body) for body in payloads]
    assert tuple(stage.key for stage in result.stages) == STAGES[: len(payloads)]
    assert all(stage.status == "ok" for stage in result.stages[:-1])
    assert result.audit.run_id == result.id
    return result


async def test_distinct_plans_confirmed_in_reverse_order_keep_their_scope(settings):
    regions = ("华东", "华南", "西部", "华北")
    async with server(settings) as (_, client):
        responses = await asyncio.gather(
            *(
                client.post(STREAM, json={"question": f"2025 年{region}净 GMV", "confirm": True})
                for region in regions
            )
        )
        pending = [decode(response) for response in responses]
        assert len({plan.id for plan in pending}) == len(regions)
        for region, plan in zip(regions, pending, strict=True):
            assert plan.status == plan.stages[-1].status == "pending"
            assert len(plan.stages) == 3 and not plan.rows
            assert region in plan.question and region in plan.sql

        approvals = await asyncio.gather(
            *(client.post(f"/api/confirm/{plan.id}") for plan in reversed(pending))
        )
        audit = (await client.get("/api/audit")).raise_for_status().json()
        assert len(audit) == 2 * len(regions)
        for plan, response in zip(reversed(pending), approvals, strict=True):
            run = Run.model_validate(response.raise_for_status().json())
            assert run.status == "completed" and all(s.status == "ok" for s in run.stages)
            assert (run.id, run.sql, run.question) == (plan.id, plan.sql, plan.question)
            assert run.rows == execute_readonly(settings.warehouse, plan.sql)
            assert run.audit.fingerprint == plan.audit.fingerprint
            assert [row for row in audit if row["run_id"] == plan.id] == [
                run.audit.model_dump(),
                plan.audit.model_dump(),
            ]


async def test_retrying_feedback_across_identical_runs_preserves_one_correction(settings):
    async with server(settings) as (_, client):
        first, second = [
            decode(r)
            for r in await asyncio.gather(
                *(client.post(STREAM, json={"question": QUESTION}) for _ in range(2))
            )
        ]
        assert first.id != second.id and first.sql == second.sql
        correction = {"run_id": first.id, "kind": "correction", "note": "退款按原订单归属"}
        like = {"run_id": second.id, "kind": "like"}
        replies = await asyncio.gather(
            *(
                client.post("/api/feedback", json=body)
                for body in (like, correction, correction, like)
            )
        )
        ids = {reply.raise_for_status().json()["id"] for reply in replies}
        [entry] = (await client.get("/api/memories")).raise_for_status().json()
        assert ids == {entry["id"]}
        assert entry["kind"] == "correction" and entry["note"] == correction["note"]
        assert entry["sql"] == first.sql
        revisit = decode(await client.post(STREAM, json={"question": QUESTION}))
        assert [item.id for item in revisit.memories if item.used] == [entry["id"]]
        assert revisit.rows == first.rows


async def test_pending_review_is_not_replanned_when_memory_changes(settings):
    """An edit affects the next question, never a plan already shown for approval."""
    question = "蓝标会员有多少？"
    async with server(settings) as (_, client):
        cold = decode(await client.post(STREAM, json={"question": question}))
        assert cold.status == "clarify"
        plans = []
        for region in ("华北", "华东"):
            sql = f"SELECT COUNT(*) AS members FROM users WHERE is_test=0 AND region='{region}'"
            feedback = {"run_id": cold.id, "kind": "correction", "sql": sql}
            saved = (await client.post("/api/feedback", json=feedback)).raise_for_status().json()
            plan = decode(await client.post(STREAM, json={"question": question, "confirm": True}))
            assert plan.status == "pending" and plan.sql == saved["sql"]
            assert [m.sql for m in plan.memories if m.used] == [plan.sql]
            plans.append(plan)
        assert plans[0].sql != plans[1].sql

        for plan in reversed(plans):
            response = await client.post(f"/api/confirm/{plan.id}")
            run = Run.model_validate(response.raise_for_status().json())
            assert run.sql == plan.sql and run.rows == execute_readonly(
                settings.warehouse, plan.sql
            )

        like = {"run_id": plans[0].id, "kind": "like"}
        (await client.post("/api/feedback", json=like)).raise_for_status()
        [current] = (await client.get("/api/memories")).raise_for_status().json()
        assert current["kind"] == "correction" and current["sql"] == plans[1].sql


async def test_restart_revokes_in_flight_approvals_and_feedback_but_retains_audits(settings):
    async with server(settings) as (_, client):
        pending = decode(await client.post(STREAM, json={"question": QUESTION, "confirm": True}))
        complete = decode(await client.post(STREAM, json={"question": QUESTION}))
        before = (await client.get("/api/audit")).json()
        assert [event["run_id"] for event in before] == [complete.id, pending.id]
    async with server(settings) as (_, client):
        assert (await client.post(f"/api/confirm/{pending.id}")).status_code == 409
        like = {"run_id": complete.id, "kind": "like"}
        assert (await client.post("/api/feedback", json=like)).status_code == 404
        assert (await client.get("/api/audit")).json() == before
        assert (await client.get("/api/memories")).json() == []


@pytest.mark.parametrize(
    ("question", "status", "last", "decision", "like_status"),
    [
        (" \r\n\t", "blocked", 1, "block", 404),
        ("蓝标会员有多少？", "clarify", 2, "clarify", 422),
        ("SELECT email FROM users", "blocked", 3, "block", 404),
        ("SELECT missing_column FROM users", "error", 4, "error", 404),
        (EMPTY, "empty", 5, "allow", 404),
    ],
)
async def test_partial_paths_have_one_terminal_event_and_cannot_be_liked(
    settings, question, status, last, decision, like_status
):
    async with server(settings) as (_, client):
        run = decode(await client.post(STREAM, json={"question": question}))
        assert run.status == status and len(run.stages) == last
        assert run.stages[-1].status == ("ok" if status == "empty" else status)
        assert run.audit.decision == decision
        assert not run.rows and not run.drills
        assert (await client.post(f"/api/confirm/{run.id}")).status_code == 409
        like = {"run_id": run.id, "kind": "like"}
        assert (await client.post("/api/feedback", json=like)).status_code == like_status
        assert (await client.get("/api/audit")).json() == [run.audit.model_dump()]
        assert (await client.get("/api/memories")).json() == []


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b'{"question":"private-marker"', 422),
        (b'{"question":"private-marker\xff"}', 400),
        (b'{"question":"private-marker\\ud800"}', 422),
        (b'{"question":["private-marker"]}', 422),
        (b'{"question":"private-marker","memory":null}', 422),
        (b'{"question":"private-marker","confirm":"maybe"}', 422),
    ],
)
async def test_malformed_stream_request_is_json_and_never_enters_agent(
    settings, monkeypatch, body, code
):
    async with server(settings) as (app, client):
        stream = Mock(wraps=app.state.agent.stream)
        monkeypatch.setattr(app.state.agent, "stream", stream)
        response = await client.post(
            STREAM, content=body, headers={"content-type": "application/json"}
        )
        assert response.status_code == code
        assert response.headers["content-type"].startswith("application/json")
        assert set(response.json()) == {"detail"} and "private-marker" not in response.text
        stream.assert_not_called()
        assert (await client.get("/api/audit")).json() == []


async def test_asgi_disconnect_after_first_frame_cancels_before_execution(settings, monkeypatch):
    """Drive the ASGI receive channel directly. HTTPX buffers a whole SSE response."""
    async with server(settings) as (app, client):
        execute = Mock(wraps=engine.run_with_repair)
        monkeypatch.setattr(engine, "run_with_repair", execute)
        scope = {
            "type": "http",
            "method": "POST",
            "path": STREAM,
            "query_string": b"",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
        }
        body = json.dumps({"question": QUESTION}).encode()
        disconnected = asyncio.Event()
        frames = []

        async def receive():
            nonlocal body
            if body:
                packet, body = body, b""
                return {"type": "http.request", "body": packet, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and message["body"]:
                frames.append(message["body"])
                disconnected.set()

        await asyncio.wait_for(app(scope, receive, send), timeout=10)
        assert frames and STAGES[0].encode() in frames[0]
        assert all(b"event: stage\n" in frame for frame in frames)
        execute.assert_not_called()
        assert not app.state.agent.audit.recent()
        assert decode(await client.post(STREAM, json={"question": QUESTION})).status == "completed"
        execute.assert_called_once()


@pytest.mark.parametrize("question", [QUESTION, EMPTY, "为什么 2025 Q4 华东净 GMV 环比下滑？"])
async def test_close_on_database_frame_keeps_read_audit_without_completing(settings, question):
    """Stop exactly before analysis, including the empty and multi-query paths."""
    async with server(settings) as (app, client):
        agent = app.state.agent
        with (
            closing(agent.stream(Ask(question=question))) as events,
            closing(sse(events)) as stream,
        ):
            for stage in STAGES[:4]:
                assert stage in next(stream)
            [read] = agent.audit.recent()
            assert (read.decision, read.layer, read.code) == ("allow", "database", "readonly")
        assert agent.audit.recent() == [read]
        like = {"run_id": read.run_id, "kind": "like"}
        assert (await client.post("/api/feedback", json=like)).status_code == 404
