"""Run the fixed 25 pairs on a temporary, authenticated llama.cpp loopback server."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from backend.config import Settings
from backend.eval.real_llm import (
    BANK_SHA256,
    MODEL,
    MODEL_SHA256,
    EvidenceClient,
    ProbeAgent,
    deny_generation,
    paired_case,
    summary,
    tasks,
    verify,
)
from backend.warehouse import stats
from scripts.gpu_lease import gpu_lease

HOST = "127.0.0.1"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def loopback(server: Path, model: Path, device: str, layers: int, runtime: dict):
    """Hold the cross-project lease until the child and its listener are gone."""
    with gpu_lease() as lease:
        runtime["gpu_lease"] = lease
        with _server(server, model, device, layers, runtime) as http:
            yield http


@contextmanager
def _server(server: Path, model: Path, device: str, layers: int, runtime: dict):
    with socket.socket() as reservation:
        reservation.bind((HOST, 0))
        port = reservation.getsockname()[1]
    secret = secrets.token_hex(32)
    with TemporaryDirectory() as folder:
        keyfile = Path(folder) / "key"
        keyfile.write_text(secret + "\n", encoding="ascii")
        args = [
            str(server),
            "-m",
            str(model),
            "--alias",
            MODEL,
            "--host",
            HOST,
            "--port",
            str(port),
            "--api-key-file",
            str(keyfile),
            "--offline",
            "--no-ui",
            "--no-slots",
            "--no-agent",
            "--parallel",
            "1",
            "--ctx-size",
            "8192",
            "--seed",
            "0",
            "--device",
            device,
            "--gpu-layers",
            str(layers),
            "--flash-attn",
            "on",
            "--cache-ram",
            "0",
            "--no-cache-prompt",
            "--threads",
            "4",
        ]
        runtime.update(
            server_sha256=sha256(server),
            device=device,
            gpu_layers=layers,
            seed=0,
            context=8192,
            parallel=1,
            cache_prompt=False,
            threads=4,
            flash_attention=True,
            stopped=False,
        )
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LLAMA_")}
        proc = subprocess.Popen(
            args,
            cwd=server.parent,
            env=env,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            print(f"Started child PID {proc.pid} on loopback port {port}", flush=True)
            with httpx.Client(
                base_url=f"http://{HOST}:{port}",
                trust_env=False,
                follow_redirects=False,
                headers={"Authorization": "Bearer " + secret},
                timeout=240,
            ) as http:
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError("llama-server exited during startup")
                    try:
                        if http.get("/health", timeout=3).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.5)
                else:
                    raise TimeoutError("llama-server startup timed out")
                models = http.get("/v1/models").raise_for_status().json()["data"]
                if [m["id"] for m in models] != [MODEL]:
                    raise RuntimeError("Unexpected model alias")
                props = http.get("/props").raise_for_status().json()
                runtime["build"] = props["build_info"]
                meta = models[0].get("meta", {})
                runtime["model_meta"] = {
                    k: meta[k] for k in ("n_params", "size", "n_ctx_train") if k in meta
                }
                if "n_params" in meta and not 7_000_000_000 <= meta["n_params"] < 8_000_000_000:
                    raise RuntimeError("Expected a 7B model")
                print("Ready", runtime, flush=True)
                yield http
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
            with socket.socket() as probe:
                probe.settimeout(1)
                if probe.connect_ex((HOST, port)) == 0:
                    raise RuntimeError("Loopback port still listening")
            runtime["stopped"] = True
            print(f"Reaped child PID {proc.pid}, port closed", flush=True)


def run(args: argparse.Namespace) -> None:
    server, model = args.server.resolve(strict=True), args.model.resolve(strict=True)
    digest = sha256(model)
    if digest != MODEL_SHA256:
        raise ValueError("Expected the official Qwen2.5-Coder-7B-Instruct Q4_K_M GGUF")
    runtime = {"sqlite": sqlite3.sqlite_version}
    rows = []
    archive = {
        "started_utc": now(),
        "model": {"name": MODEL, "sha256": digest, "bytes": model.stat().st_size},
        "bank_sha256": BANK_SHA256,
        "runtime": runtime,
        "cases": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    journal = args.output.with_suffix(".responses.jsonl")
    with TemporaryDirectory() as folder:
        agent = ProbeAgent(Settings(Path(folder)), EvidenceClient(deny_generation))
        archive["warehouse"] = stats(agent.warehouse)
        if sum(archive["warehouse"].values()) != 75_306:
            raise ValueError("Unexpected warehouse")
        with (
            journal.open("x", encoding="utf-8", newline="\n") as log,
            loopback(server, model, args.device, args.gpu_layers, runtime) as http,
        ):

            def complete(payload: dict) -> dict:
                start = time.perf_counter()
                response = http.post("/v1/chat/completions", json=payload)
                duration = round((time.perf_counter() - start) * 1000, 2)
                data = response.raise_for_status().json()
                record = {"request": payload, "response": data, "latency_ms": duration}
                log.write(json.dumps(record, ensure_ascii=False) + "\n")
                log.flush()
                return record

            for i, (group, case) in enumerate(tasks()):
                row = paired_case(agent, group, case, complete, reverse=bool(i % 2))
                rows.append(row)
                print(case["id"], summary(rows), flush=True)
    archive.update(finished_utc=now(), summary=summary(rows))
    draft = args.output.with_suffix(".pending.json")
    with draft.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(archive, indent=2, ensure_ascii=False) + "\n")
    verify(archive)
    draft.replace(args.output)
    journal.unlink()
    print("Verified", args.output, archive["summary"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--device", default="Vulkan0")
    parser.add_argument("--gpu-layers", type=int, default=99)
    parser.add_argument("--output", type=Path, default=Path(".local/qwen-rerun.json"))
    run(parser.parse_args())


if __name__ == "__main__":
    main()
