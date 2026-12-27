"""Release entry points must be repeatable even on a configured developer machine."""

import asyncio
import json
import socket
from pathlib import Path

import httpx
import pytest

from backend.api.app import create_app
from backend.config import Settings
from backend.eval import run_dataops_eval as cli
from backend.llm import LLMClient
from scripts.smoke_test import check_ports, verify, verify_temporary_feedback

BASE = "http://127.0.0.1:8067"
API = BASE + "/api"
WEB = "http://127.0.0.1:5167"


def test_real_entrypoint_reopens_the_same_local_store_without_loading_dotenv(tmp_path, monkeypatch):
    from backend.main import app

    runtime = tmp_path / "含空格的 试运行"
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("DATAOPS_DATA_DIR", str(runtime))
    monkeypatch.setenv("DATAOPS_LLM_MODE", "auto")
    monkeypatch.setenv("DATAOPS_API_KEY", "")
    monkeypatch.setenv("DATAOPS_BASE_URL", "")
    monkeypatch.setenv("DATAOPS_MODEL", "")
    assert not runtime.exists()

    async def open_session():
        async with app.router.lifespan_context(app):
            assert app.state.agent.llm.mode == "local"
            assert app.state.agent.warehouse == Settings(runtime).warehouse
            return app.state.agent

    first = asyncio.run(open_session())
    assert first.memory.list_all() == []
    asked = first.ask("2025年华东支付订单量")
    assert asked.status == "completed"
    reopened = asyncio.run(open_session())
    assert reopened is not first
    assert reopened.audit.recent()[0].id == asked.audit.id


@pytest.mark.parametrize("ports", [(8000, 8000), (80, 5173), (8000, 65536)])
def test_invalid_ports_fail_before_startup(ports):
    with pytest.raises(RuntimeError):
        check_ports(*ports)


def test_port_check_leaves_an_existing_listener_untouched():
    with socket.socket() as owner:
        owner.bind(("127.0.0.1", 0))
        owner.listen()
        port = owner.getsockname()[1]
        with pytest.raises(RuntimeError, match=str(port)):
            check_ports(port, 5173 if port != 5173 else 5174)
        assert owner.getsockname()[1] == port


def test_smoke_test_exercises_the_full_local_lifecycle(tmp_path, monkeypatch, capsys):
    other = tmp_path / "personal"
    monkeypatch.setenv("DATAOPS_DATA_DIR", str(other))
    monkeypatch.setenv("DATAOPS_LLM_MODE", "remote")
    app = create_app(Settings(tmp_path / "disposable"), LLMClient(mode="local"))

    async def inspect():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client,
        ):
            health = (await client.get(API + "/health")).raise_for_status().json()
            await verify(client, API, WEB, health)
            assert (await client.get(API + "/memories")).json() == []
            events = (await client.get(API + "/audit")).json()
            assert {"pending", "allow", "block", "clarify"} <= {e["decision"] for e in events}
            assert {"scope_choice", "approval", "feedback", "readonly"} <= {
                e["code"] for e in events
            }

    asyncio.run(inspect())
    assert not other.exists()
    summary = capsys.readouterr().out
    assert (
        "SSE 5/5" in summary and "approval once" in summary and "4 channels -> revoked" in summary
    )


def test_check_refuses_to_train_if_the_store_is_already_populated():
    calls = []

    def respond(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json=[{"id": "existing"}])

    async def inspect():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url=BASE
        ) as client:
            with pytest.raises(RuntimeError, match="空白"):
                await verify_temporary_feedback(client, API)

    asyncio.run(inspect())
    assert calls == [("GET", "/api/memories")]


def test_full_offline_eval_matches_published_payload_with_unrelated_live_settings(
    tmp_path: Path, monkeypatch
):
    """Exercise the real 50 questions, history, paired snapshots and feedback replay together."""
    other = tmp_path / "personal"
    monkeypatch.setenv("DATAOPS_DATA_DIR", str(other))
    monkeypatch.setenv("DATAOPS_LLM_MODE", "remote")
    monkeypatch.setenv("DATAOPS_API_KEY", "")

    def unexpected(*args, **kwargs):
        pytest.fail("offline evaluation tried to use a configured generator")

    monkeypatch.setattr(LLMClient, "from_env", unexpected)
    monkeypatch.setattr(LLMClient, "generate", unexpected)
    monkeypatch.setattr(Settings, "from_env", unexpected)
    result = cli.evaluate(tmp_path / "measure")
    assert not other.exists()
    assert result == json.loads(cli.RESULTS.read_bytes())
    assert (tmp_path / "measure/main/warehouse.sqlite3").is_file()
    assert (tmp_path / "measure/holdout/warehouse.sqlite3").is_file()
