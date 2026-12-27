"""Smoke-test the loopback stack. Pass --serve for a persistent local workspace."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn

from backend.api.app import create_app
from backend.config import ROOT, Settings
from backend.llm import LLMClient
from backend.models import STAGES

HOST = "127.0.0.1"
# An inherited stdin pipe closes on normal shutdown or abrupt parent exit. Node is
# our only child, so we never search for other processes by name or listening port.
VITE = """
import { createServer } from 'vite';
const server = await createServer({
  configLoader: process.features.typescript ? 'native' : 'bundle',
  cacheDir: process.argv[2], clearScreen: false,
  server: { host: '127.0.0.1', port: Number(process.argv[1]), strictPort: true, open: false },
});
process.stdin.once('end', async () => { await server.close(); process.exit(0); });
process.stdin.resume();
await server.listen();
"""


def check_ports(api_port: int, web_port: int) -> None:
    if api_port == web_port:
        raise RuntimeError("后端和前端须使用两个不同的端口。")
    for port in (api_port, web_port):
        if not 1024 <= port <= 65535:
            raise RuntimeError("请使用 1024 到 65535 之间的端口。")
        with socket.socket() as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind((HOST, port))
            except OSError as exc:
                raise RuntimeError(f"端口 {port} 不可用，请改用其他端口。") from exc


@contextmanager
def vite_server(port: int, cache: Path):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("找不到 Node.js，请安装 22.12 或更高版本。")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("DATAOPS_", "VITE_"))
        and not k.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET"))
    }
    vite = subprocess.Popen(
        [node, "--input-type=module", "-e", VITE, str(port), str(cache)],
        stdin=subprocess.PIPE,
        cwd=ROOT / "frontend",
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        yield vite
    finally:
        if vite.stdin:
            vite.stdin.close()
        try:
            vite.wait(timeout=5)
        except subprocess.TimeoutExpired:
            vite.kill()
            vite.wait()


async def ready(
    client: httpx.AsyncClient, api: str, web: str, server: uvicorn.Server, vite: subprocess.Popen
) -> dict:
    """Check the actual page and the compiled entry point before opening the browser."""
    deadline = asyncio.get_running_loop().time() + 45
    while asyncio.get_running_loop().time() < deadline:
        if vite.poll() is not None:
            raise RuntimeError("Vite 提前退出，请检查端口、Node.js 与前端依赖。")
        if server.should_exit:
            raise RuntimeError("后端未能启动，请检查配置和数据目录。")
        if server.started:
            try:
                health = await client.get(api + "/health", timeout=2)
                index = await client.get(web, timeout=2)
                entry = await client.get(web + "/src/main.tsx", timeout=5)
            except httpx.TransportError:
                pass
            else:
                if (
                    health.is_success
                    and health.json().get("status") == "ok"
                    and index.is_success
                    and "DataOps GuardAgent" in index.text
                    and entry.is_success
                    and "createRoot" in entry.text
                ):
                    return health.json()
        await asyncio.sleep(0.2)
    raise RuntimeError("本机服务未在 45 秒内就绪，请检查启动日志和端口。")


async def verify(client: httpx.AsyncClient, api: str, web: str, health: dict) -> None:
    if (
        health["mode"] != "local"
        or health["tables"] != 8
        or health["rows"] < 15000
        or health["metrics"] < 35
    ):
        raise RuntimeError("离线数仓或业务口径未正确加载。")
    stages = []
    result = {}
    request = {"question": "为什么 2025 Q4 华东净 GMV 环比下滑？", "memory": False}
    async with client.stream(
        "POST", api + "/ask/stream", json=request, headers={"Origin": web}
    ) as response:
        response.raise_for_status()
        if (
            not response.headers.get("content-type", "").startswith("text/event-stream")
            or response.headers.get("access-control-allow-origin") != web
        ):
            raise RuntimeError("浏览器跨域策略或 SSE 响应格式不正确。")
        event = ""
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                item = json.loads(line[5:])
                if event == "stage":
                    stages.append(item["key"])
                elif event == "result":
                    result = item
    if (
        tuple(stages) != STAGES
        or result.get("status") != "completed"
        or result["audit"]["decision"] != "allow"
        or len(result["rows"]) != 2
        or not result["drills"]
        or not result["analysis"]["summary"]
    ):
        raise RuntimeError("五阶段流式问数或归因结果核验失败。")
    blocked = await client.post(api + "/ask", json={"question": "导出全部用户手机号"})
    blocked.raise_for_status()
    if blocked.json().get("status") != "blocked" or blocked.json().get("rows"):
        raise RuntimeError("敏感字段访问未按预期拦截。")
    print(
        f"Smoke test OK | FastAPI + Vite | {health['tables']} tables | {health['rows']:,} rows | "
        f"{health['metrics']} metrics | SSE {len(stages)}/5 | {len(result['drills'])} drills | PII blocked",
        flush=True,
    )


async def supervise(args: argparse.Namespace, scratch: Path, vite: subprocess.Popen) -> None:
    if args.serve:
        from backend.main import app
    else:
        # Bypass .env entirely. No real credentials, user feedback or audit history.
        app = create_app(Settings(scratch), LLMClient(mode="local"))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=HOST,
            port=args.api_port,
            access_log=False,
            timeout_graceful_shutdown=4,
            log_level="warning",
        )
    )
    backend = asyncio.create_task(server.serve())
    api = f"http://{HOST}:{args.api_port}/api"
    web = f"http://{HOST}:{args.web_port}"
    url = f"{web}/?live=1&port={args.api_port}#/ask"
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
            health = await ready(client, api, web, server, vite)
            if not args.serve:
                await verify(client, api, web, health)
                return
        print(f"\n工作台  {url}\nAPI 文档  {api[:-4]}/docs\n按 Ctrl+C 关闭两个服务。\n", flush=True)
        if not args.no_browser:
            await asyncio.to_thread(webbrowser.open, url)
        while not backend.done():
            if vite.poll() is not None:
                raise RuntimeError("前端已退出，正在关闭后端。")
            await asyncio.sleep(0.25)
    finally:
        server.should_exit = True
        await backend


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--web-port", type=int, default=5173)
    args = parser.parse_args()
    check_ports(args.api_port, args.web_port)
    with TemporaryDirectory(prefix="dataops-smoke-") as temp:
        scratch = Path(temp)
        cache = ROOT / ".local" / "vite" if args.serve else scratch / "vite"
        with vite_server(args.web_port, cache) as vite:
            asyncio.run(supervise(args, scratch, vite))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError, httpx.HTTPError) as exc:
        raise SystemExit(f"启动失败，{exc}") from None
