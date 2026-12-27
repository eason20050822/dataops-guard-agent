"""Loopback-only API. The public demo never needs this service or a model key."""

import json
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.agent.engine import Agent
from backend.api.limits import LimitBody
from backend.config import Settings
from backend.guardrails import GuardViolation
from backend.llm import LLMClient
from backend.models import Ask, Audit, Experience, Feedback, Metric, Run, Stage
from backend.semantic_layer.catalog import all_metrics, retrieve
from backend.semantic_layer.schema import public_schema
from backend.warehouse import stats

_REPORT = Path(__file__).resolve().parents[1] / "eval" / "results.json"


def sse(events: Iterator[Stage | Run]) -> Iterator[str]:
    """One JSON payload per event, including literal newlines escaped by the serializer."""
    for sequence, item in enumerate(events, 1):
        kind = "stage" if isinstance(item, Stage) else "result"
        yield f"id: {sequence}\nevent: {kind}\ndata: {item.model_dump_json()}\n\n"


def create_app(settings: Settings | None = None, llm: LLMClient | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = settings or Settings.from_env()
        app.state.agent = Agent(runtime, llm or LLMClient.from_env())
        yield

    app = FastAPI(
        title="DataOps GuardAgent",
        version="1.0.0",
        lifespan=lifespan,
        description="本机合成数仓、只读自然语言问数与人工反馈。",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d{1,5})?",
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
    )
    app.add_middleware(LimitBody)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.middleware("http")
    async def request_limits(request: Request, call_next):
        length = request.headers.get("content-length", "0")
        if not length.isdecimal() or len(length) > 9 or int(length) > 65_536:
            return JSONResponse({"detail": "请求体超过 64 KiB。"}, status_code=413)
        if request.method in {"POST", "DELETE"}:
            origin = request.headers.get("origin")
            if origin is not None:
                import re

                if not re.fullmatch(r"http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?", origin):
                    return JSONResponse({"detail": "只接受本机控制台操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Never echo a rejected payload or a potential credential.
        return JSONResponse({"detail": "请求字段、格式或长度不正确。"}, status_code=422)

    @app.get("/api/health")
    def health() -> dict:
        agent: Agent = app.state.agent
        counts = stats(agent.warehouse)
        return {
            "status": "ok",
            "mode": agent.llm.mode,
            "model": agent.llm.model,
            "tables": len(counts),
            "rows": sum(counts.values()),
            "metrics": len(all_metrics()),
            "as_of": "2025-12-31",
        }

    @app.post("/api/ask")
    def ask(body: Ask) -> Run:
        agent: Agent = app.state.agent
        return agent.ask(body.question, memory=body.memory, confirm=body.confirm)

    @app.post("/api/ask/stream", response_class=StreamingResponse)
    def ask_stream(body: Ask) -> StreamingResponse:
        agent: Agent = app.state.agent
        return StreamingResponse(
            sse(agent.stream(body)),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
        )

    @app.post("/api/confirm/{run_id}")
    def confirm(run_id: str) -> Run:
        try:
            return app.state.agent.confirm(run_id)
        except LookupError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/feedback")
    def feedback(body: Feedback) -> Experience:
        try:
            return app.state.agent.feedback(body)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except GuardViolation as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/metrics")
    def metrics(q: Annotated[str, Query(max_length=200)] = "") -> list[Metric]:
        if q.strip():
            return [
                Metric(**hit.model_dump(exclude={"score", "cosine", "bm25"}))
                for hit in retrieve(q, k=12)
            ]
        return all_metrics()

    @app.get("/api/schema")
    def schema() -> list[dict]:
        return public_schema(app.state.agent.warehouse)

    @app.get("/api/memories")
    def memories() -> list[Experience]:
        return app.state.agent.memory.list_all()

    @app.delete("/api/memories/{memory_id}")
    def forget(memory_id: str) -> dict[str, bool]:
        if not app.state.agent.memory.delete(memory_id):
            raise HTTPException(404, "指定记忆已不存在。")
        return {"deleted": True}

    @app.get("/api/audit")
    def audit(limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[Audit]:
        return app.state.agent.audit.recent(limit)

    @app.get("/api/eval")
    def results() -> dict:
        if not _REPORT.exists():
            raise HTTPException(404, "尚未生成评测数据，请先运行离线评测。")
        return json.loads(_REPORT.read_text(encoding="utf-8"))

    return app
