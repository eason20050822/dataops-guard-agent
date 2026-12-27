"""Provider contract tests. Every request terminates at an in-process mock."""

import json

import httpx
import pytest

from backend.llm import LLMClient, LLMError

KEY = "mock-credential-for-tests"
CONTEXT = "orders(order_id, order_date, status, paid_amount)。只统计已支付订单。"
QUERY = "SELECT SUM(paid_amount) AS gmv FROM orders WHERE status='paid'"


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    for variable in ("LLM_MODE", "BASE_URL", "MODEL", "API_KEY"):
        monkeypatch.delenv(f"DATAOPS_{variable}", raising=False)


def fail_on_request(request):
    pytest.fail("unexpected outbound request")


def completion(content, reason="stop"):
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}, "finish_reason": reason}]}
    )


@pytest.mark.parametrize(("mode", "key"), [("auto", ""), ("local", KEY), (" AUTO ", "  ")])
def test_offline_does_not_require_valid_remote_config_or_http(mode, key, monkeypatch):
    monkeypatch.setenv("DATAOPS_LLM_MODE", mode)
    monkeypatch.setenv("DATAOPS_API_KEY", key)
    monkeypatch.setenv("DATAOPS_BASE_URL", "not a server")
    client = LLMClient.from_env(transport=httpx.MockTransport(fail_on_request))
    assert (client.mode, client.model) == ("local", "deterministic-sql")
    with pytest.raises(LLMError) as exc:
        client.generate("GMV", CONTEXT)
    assert exc.value.code == "local_mode"


@pytest.mark.parametrize(
    ("base", "model", "key", "expected"),
    [
        ("", "", KEY, "https://api.openai.com/v1/chat/completions"),
        (
            "https://api.openai.com/v1",
            "configured-model",
            KEY,
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "https://api.deepseek.com/v1/",
            "deepseek-chat",
            KEY,
            "https://api.deepseek.com/v1/chat/completions",
        ),
        (
            "https://qwen.example/compatible-mode/v1",
            "qwen-plus",
            KEY,
            "https://qwen.example/compatible-mode/v1/chat/completions",
        ),
        (
            "https://glm.example/v4/chat/completions",
            "glm-4",
            KEY,
            "https://glm.example/v4/chat/completions",
        ),
        (
            "http://127.0.0.1:11434/v1",
            "qwen2.5:7b",
            "",
            "http://127.0.0.1:11434/v1/chat/completions",
        ),
        ("http://[::1]:11434/v1", "qwen2.5:7b", "", "http://[::1]:11434/v1/chat/completions"),
    ],
)
def test_chat_compatible_requests(monkeypatch, base, model, key, expected):
    monkeypatch.setenv("DATAOPS_API_KEY", key)
    monkeypatch.setenv("DATAOPS_BASE_URL", base)
    monkeypatch.setenv("DATAOPS_MODEL", model)
    if not key:
        monkeypatch.setenv("DATAOPS_LLM_MODE", "remote")
    seen = []

    def respond(request):
        seen.append(request)
        return completion(f"```sql\n{QUERY};\n```")

    client = LLMClient.from_env(transport=httpx.MockTransport(respond))
    assert client.mode == "remote"
    assert KEY not in repr(client)
    assert client.generate("GMV", CONTEXT) == QUERY
    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == expected and request.method == "POST"
    assert request.headers.get("Authorization") == (f"Bearer {key}" if key else None)
    assert KEY.encode() not in request.content
    assert request.extensions["timeout"]["connect"] == 5
    payload = json.loads(request.content)
    assert payload["model"] == (model or "gpt-6-luna")
    if expected == "https://api.openai.com/v1/chat/completions":
        assert payload["max_completion_tokens"] == 2048
        assert payload.get("reasoning_effort") == ("none" if not model else None)
        assert "temperature" not in payload and "max_tokens" not in payload
    else:
        assert payload["temperature"] == 0 and payload["max_tokens"] == 2048
        assert "max_completion_tokens" not in payload and "reasoning_effort" not in payload
    system, user = payload["messages"]
    assert system["role"] == "system" and "SQLite" in system["content"]
    assert user["role"] == "user"
    assert json.loads(user["content"]) == {"question": "GMV", "context": CONTEXT}


@pytest.mark.parametrize(
    "settings",
    [
        {"mode": "fallback"},
        {"mode": "remote"},
        {"base_url": "http://example.com/v1", "api_key": KEY, "model": "demo"},
        {"base_url": "http://localhost.example.com/v1", "api_key": KEY, "model": "demo"},
        {"base_url": "http://localhost@example.com/v1", "mode": "remote", "model": "demo"},
        {"base_url": "http://127.0.0.1\\@example.com", "mode": "remote", "model": "demo"},
        {"base_url": "https://example.com/v1?token=secret", "api_key": KEY, "model": "demo"},
        {"base_url": "https://example.com/v1", "mode": "remote", "model": "demo"},
        {"base_url": "https://example.com/v1", "api_key": KEY},
        {"base_url": "https://example.com:99999/v1", "api_key": KEY, "model": "demo"},
        {"base_url": "https://example.com:port/v1", "api_key": KEY, "model": "demo"},
        {"base_url": "not a url", "api_key": KEY},
        {"api_key": "bad\nheader"},
        {"api_key": KEY, "model": KEY},
        {"api_key": KEY, "base_url": f"https://example.com/{KEY}", "model": "demo"},
        {"api_key": KEY, "model": "x\nheader"},
    ],
)
def test_invalid_settings_fail_closed(settings):
    with pytest.raises(LLMError) as exc:
        LLMClient(**settings)
    assert exc.value.code == "config" and not exc.value.retryable
    assert KEY not in str(exc.value)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("no such column: o.total", "o.total"),
        ("no such table: receipts", "receipts"),
        ("empty result", "结果为空"),
        ("interrupted", "执行超时"),
        ("bad SQL: secret@example.com, /private/db", "执行失败"),
    ],
)
def test_repair_never_forwards_raw_exceptions(error, expected):
    def respond(request):
        payload = json.loads(request.content)
        prompt = json.loads(payload["messages"][1]["content"])
        assert prompt["previous_sql"] == QUERY
        assert expected in prompt["diagnostic"]
        assert error not in prompt["diagnostic"]
        return completion("WITH x AS (SELECT ';' AS name) SELECT name FROM x;")

    client = LLMClient(api_key=KEY, transport=httpx.MockTransport(respond))
    result = client.generate("GMV", CONTEXT, previous_sql=QUERY, error=error)
    assert result == "WITH x AS (SELECT ';' AS name) SELECT name FROM x"


@pytest.mark.parametrize(
    ("channel", "value", "code"),
    [
        ("question", "联系 test@example.com", "privacy"),
        ("question", "１３８　００００　００００", "privacy"),
        ("question", "客户 138-0000-0000", "privacy"),
        ("question", "客户 138\u200b00000000", "privacy"),
        ("question", "bad\ud800", "encoding"),
        ("context", '{"rows": [{"paid_amount": 3}]}', "privacy"),
        ("context", KEY, "privacy"),
        ("context", "sk-thisisasecretexample", "privacy"),
        ("previous_sql", "SELECT 'someone@example.com' FROM orders", "privacy"),
        ("question", "a" * 2001, "input_size"),
        ("context", "表" * 24001, "input_size"),
        ("previous_sql", "a" * 8001, "input_size"),
    ],
)
def test_sensitive_values_do_not_reach_provider(channel, value, code):
    inputs = {"question": "GMV", "context": CONTEXT, channel: value}
    client = LLMClient(api_key=KEY, transport=httpx.MockTransport(fail_on_request))
    with pytest.raises(LLMError) as exc:
        client.generate(**inputs)
    assert exc.value.code == code
    assert value not in str(exc.value)


@pytest.mark.parametrize(
    ("response", "code", "retryable"),
    [
        (httpx.Response(307, headers={"Location": "https://another.example/"}), "http_307", False),
        (httpx.Response(401, text=KEY), "http_401", False),
        (httpx.Response(429, text=KEY), "http_429", True),
        (httpx.Response(500, text=KEY), "http_500", True),
        (httpx.ReadTimeout(KEY), "timeout", True),
        (httpx.ConnectError(KEY), "transport", True),
        (httpx.Response(200, text="a" * 65_537), "size", False),
        (httpx.Response(200, text="not JSON"), "invalid_response", False),
        (httpx.Response(200, headers={"Content-Encoding": "custom"}), "encoding", False),
        (
            httpx.Response(200, content=rb'{"choices":[{"message":{"content":"SELECT \ud800"}}]}'),
            "invalid_response",
            False,
        ),
        (httpx.Response(200, json={"choices": []}), "invalid_response", False),
        (completion(QUERY, "length"), "invalid_response", False),
        (completion(["non-string"]), "invalid_response", False),
        (completion("Here is your SQL\n" + QUERY), "invalid_response", False),
        (completion("SELECT 1;\nSELECT 2;"), "invalid_response", False),
        (completion("SELECT 1;;"), "invalid_response", False),
        (completion("SELECT 'bad"), "invalid_response", False),
        (completion("SELECT 1\x00"), "invalid_response", False),
        (completion(f"SELECT '{KEY}'"), "privacy", False),
        (completion("SELECT 'test@example.com'"), "privacy", False),
        (completion("SELECT " + "x" * 8_000), "invalid_response", False),
    ],
)
def test_remote_failures_are_explicit_and_sanitized(response, code, retryable):
    seen = []

    def respond(request):
        seen.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    client = LLMClient(api_key=KEY, transport=httpx.MockTransport(respond))
    with pytest.raises(LLMError) as exc:
        client.generate("GMV", CONTEXT)
    assert exc.value.code == code and exc.value.retryable is retryable
    assert KEY not in str(exc.value)
    assert len(seen) == 1


@pytest.mark.parametrize("language", ["sql", "SQLite", ""])
def test_repeated_queries_and_markdown_fences(language):
    def respond(request):
        return completion(f"```{language}\n{QUERY}\n```")

    client = LLMClient(api_key=KEY, transport=httpx.MockTransport(respond))
    for _ in range(2):
        assert client.generate("GMV", CONTEXT) == QUERY


def test_wall_clock_timeout_during_response(monkeypatch):
    ticks = iter([0, 36])
    monkeypatch.setattr("backend.llm.client.monotonic", lambda: next(ticks))
    client = LLMClient(api_key=KEY, transport=httpx.MockTransport(lambda _: completion(QUERY)))
    with pytest.raises(LLMError) as exc:
        client.generate("GMV", CONTEXT)
    assert exc.value.code == "timeout" and exc.value.retryable


def test_embedded_configured_credential_never_becomes_a_public_model_name():
    test_marker = "public-example-name-marker"
    with pytest.raises(LLMError) as failure:
        LLMClient(mode="remote", api_key=test_marker, model=f"demo/{test_marker}")
    assert test_marker not in str(failure.value)
