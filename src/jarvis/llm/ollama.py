"""Ollama: lifecycle helpers + a native streaming chat client.

Why not LiteLLM for the local path? Measured 2026-10-09: LiteLLM adds ~2.1 s to the first token whenever its HTTP
connection has been idle > 5 s (it rebuilds its client, which on Windows is slow), plus a 2.5 s import. Talking to
Ollama's `/api/chat` directly over one persistent connection gives 40–100 ms to first token, streamed tool calls,
`think` control and server-side timing stats. LiteLLM is still used for cloud providers.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from jarvis import winjob

# Returned by an `on_text` callback to stop the generation right there (the HTTP stream is closed, which makes Ollama
# abort the request). The agent uses it to cut a reply short as soon as its first words show which lane it belongs to.
STOP: Any = object()


@dataclass
class OllamaStats:
    prompt_tokens: int = 0
    prompt_eval_s: float = 0.0  # time spent on the *uncached* part of the prompt
    load_s: float = 0.0  # > 0 means the model was (re)loaded for this request
    gen_tokens: int = 0
    gen_s: float = 0.0

    @property
    def tok_per_s(self) -> float:
        return self.gen_tokens / self.gen_s if self.gen_s else 0.0


def to_ollama_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OpenAI-style history → Ollama's native message format.

    - assistant `tool_calls[].function.arguments` must be an object, not a JSON string
    - tool results use `tool_name` (no `tool_call_id`)
    - multimodal user content (`image_url` data URLs) becomes `content` + `images: [base64]`
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fn = tc.get("function", {})
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args) if args.strip() else {}
                    except json.JSONDecodeError:
                        args = {"_raw": args}
                calls.append({"function": {"name": fn.get("name", ""), "arguments": args}})
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        elif role == "tool":
            out.append({"role": "tool", "content": str(m.get("content", "")), "tool_name": m.get("name", "")})
        elif isinstance(m.get("content"), list):
            text_parts: list[str] = []
            images: list[str] = []
            for part in m["content"]:
                if part.get("type") == "text":
                    text_parts.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    url = part.get("image_url", {}).get("url", "")
                    images.append(url.split(",", 1)[1] if url.startswith("data:") and "," in url else url)
            msg: dict[str, Any] = {"role": role, "content": "\n".join(text_parts)}
            if images:
                msg["images"] = images
            out.append(msg)
        else:
            out.append({"role": role, "content": m.get("content") or ""})
    return out


class OllamaClient:
    """Thin async client for `/api/chat` streaming. One instance per app; reuses a single keep-alive connection."""

    def __init__(self, base_url: str, *, num_ctx: int, keep_alive: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.num_ctx = num_ctx
        self.keep_alive = keep_alive
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            # keepalive_expiry: never let the pooled connection go stale between voice commands.
            limits = httpx.Limits(max_connections=4, max_keepalive_connections=4, keepalive_expiry=3600)
            self._client = httpx.AsyncClient(base_url=self.base_url, limits=limits, trust_env=False)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def chat_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        on_text: Callable[[str], Awaitable[None] | None] | None = None,
        temperature: float = 0.6,
        max_tokens: int = 400,
        timeout: float = 60.0,
        think: bool | None = False,
    ) -> tuple[str, list[dict[str, Any]], OllamaStats, int | None, bool]:
        """Returns (text, raw tool_calls, stats, first_token_ms, stopped). `on_text` receives text deltas as they
        stream; if it returns `STOP` the generation is aborted (`stopped` is then True and `stats` are empty).

        `think=None` omits the flag: reasoning models then think natively and Ollama returns the chain of thought in
        `message.thinking`, which we ignore — only `content` and `tool_calls` reach the caller.
        """
        body: dict[str, Any] = {
            "model": model,
            "messages": to_ollama_messages(messages),
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": {"num_ctx": self.num_ctx, "temperature": temperature, "num_predict": max_tokens},
        }
        if think is not None:
            body["think"] = think
        if tools:
            body["tools"] = tools
        t0 = time.perf_counter()
        first: int | None = None
        text = ""
        tool_calls: list[dict[str, Any]] = []
        stats = OllamaStats()
        stopped = False
        async with self._http().stream("POST", "/api/chat", json=body, timeout=httpx.Timeout(timeout, connect=5.0)) as r:
            if r.status_code != 200:
                detail = (await r.aread()).decode("utf-8", "replace")[:300]
                raise RuntimeError(f"Ollama HTTP {r.status_code}: {detail}")
            async for line in r.aiter_lines():
                if not line:
                    continue
                j = json.loads(line)
                if "error" in j:
                    raise RuntimeError(f"Ollama error: {j['error']}")
                msg = j.get("message") or {}
                delta = msg.get("content") or ""
                calls = msg.get("tool_calls") or []
                if (delta or calls) and first is None:
                    first = int((time.perf_counter() - t0) * 1000)
                tool_calls.extend(calls)
                if delta:
                    text += delta
                    if on_text:
                        res = on_text(delta)
                        if res is not None and hasattr(res, "__await__"):
                            res = await res
                        if res is STOP:
                            # Leaving the `async with` closes the connection mid-body; Ollama notices and stops generating.
                            stopped = True
                            break
                if j.get("done"):
                    stats = OllamaStats(
                        prompt_tokens=j.get("prompt_eval_count", 0),
                        prompt_eval_s=j.get("prompt_eval_duration", 0) / 1e9,
                        load_s=j.get("load_duration", 0) / 1e9,
                        gen_tokens=j.get("eval_count", 0),
                        gen_s=j.get("eval_duration", 0) / 1e9,
                    )
        return text, tool_calls, stats, first, stopped

    async def chat_json(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        schema: dict[str, Any],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 40,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """One short, non-streamed reply that Ollama constrains to a JSON schema (`format`), at temperature 0 — for
        putting a multiple-choice question to the model about the conversation so far. `tools` should be passed
        whenever the chat requests pass them, so the prompt prefix (and with it the prompt cache) stays the same.
        Returns {} if the reply is not valid JSON; raises on HTTP errors."""
        body: dict[str, Any] = {
            "model": model,
            "messages": to_ollama_messages(messages),
            "stream": False,
            "format": schema,
            "think": False,
            "keep_alive": self.keep_alive,
            "options": {"num_ctx": self.num_ctx, "temperature": 0, "num_predict": max_tokens},
        }
        if tools:
            body["tools"] = tools
        r = await self._http().post("/api/chat", json=body, timeout=httpx.Timeout(timeout, connect=5.0))
        r.raise_for_status()
        try:
            reply = json.loads((r.json().get("message") or {}).get("content") or "{}")
        except ValueError:
            return {}
        return reply if isinstance(reply, dict) else {}

    async def unload(self, model: str, wait_s: float = 5.0) -> None:
        """Evict a model from VRAM and wait until it is really gone.

        The unload request returns before the memory is released; loading the next model in that window makes
        Ollama's scheduler see too little free VRAM and offload layers to the CPU (measured: 11 s vs 1.3 s prompt eval).
        """
        import asyncio

        try:
            t0 = time.perf_counter()
            await self._http().post("/api/generate", json={"model": model, "keep_alive": 0}, timeout=30)
            while time.perf_counter() - t0 < wait_s:
                ps = (await self._http().get("/api/ps", timeout=3)).json().get("models", [])
                family = model.split(":", 1)[0]
                if not any(m.get("name", "").split(":", 1)[0] == family and m.get("size_vram", 0) > 0 for m in ps):
                    break
                await asyncio.sleep(0.1)
            logger.debug("ollama unloaded {} in {:.0f} ms", model, (time.perf_counter() - t0) * 1000)
        except Exception as e:  # noqa: BLE001
            logger.debug("ollama unload {}: {}", model, e)

    async def warm(self, model: str, timeout: float = 300) -> None:
        """Load a model into VRAM (no generation) and arm its keep_alive.

        `num_ctx` MUST match what chat requests use: Ollama treats a different context size as a different runner
        configuration and would reload the model on the next chat call (measured: +3–4 s per turn).
        """
        try:
            t0 = time.perf_counter()
            body = {"model": model, "keep_alive": self.keep_alive, "options": {"num_ctx": self.num_ctx}}
            await self._http().post("/api/generate", json=body, timeout=timeout)
            logger.debug("ollama warmed {} in {:.1f}s", model, time.perf_counter() - t0)
        except Exception as e:  # noqa: BLE001
            logger.debug("ollama warm {}: {}", model, e)


def is_up(base_url: str, timeout: float = 2.0) -> bool:
    try:
        return httpx.get(f"{base_url}/api/tags", timeout=timeout).status_code == 200
    except Exception:  # noqa: BLE001
        return False


_server: subprocess.Popen | None = None  # the `ollama serve` we started ourselves, if any
_server_job: int | None = None  # kill-on-close job holding it (and its model runners)


def _find_exe() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(cand) if cand.exists() else None


def _launch() -> str:
    """Start the Ollama *server* (`ollama serve`) with no window at all.

    Not the desktop app (`ollama app.exe`): started by another program it opens its chat window, and it runs a
    PowerShell probe of its own that flashes a terminal — both popped up on every Jarvis start (traced 2026-11-27).

    CREATE_NO_WINDOW gives the server a hidden console that its model runners inherit, so nothing is ever drawn.
    The server is put in a kill-on-close job: an Ollama that Jarvis started lives exactly as long as Jarvis and frees
    its VRAM when he quits. An Ollama that was already running (yours) is simply used and never touched.
    """
    global _server, _server_job
    exe = _find_exe()
    if exe is None:
        raise FileNotFoundError("ollama.exe not found — is Ollama installed? (winget install Ollama.Ollama)")
    _server = subprocess.Popen(
        [exe, "serve"],
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    _server_job = _server_job or winjob.make_kill_on_close_job()
    if not winjob.assign(_server_job, _server._handle):  # type: ignore[attr-defined]
        logger.debug("could not tie the Ollama server to this process; it will keep running after Jarvis exits")
    return f"`ollama serve` (pid {_server.pid}, no window)"


def ensure_running(base_url: str, wait_s: float = 25.0) -> bool:
    """Return True once the Ollama API answers; starts it if needed. Never raises."""
    if is_up(base_url):
        return True
    try:
        how = _launch()
    except Exception as e:  # noqa: BLE001
        logger.error("could not start Ollama: {}", e)
        return False
    logger.info("Ollama was not running; started {} — waiting for the API", how)
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if is_up(base_url, timeout=1.0):
            logger.info("Ollama API up after {:.1f}s", time.time() - t0)
            return True
        time.sleep(0.5)
    logger.error("Ollama API still unreachable after {:.0f}s", wait_s)
    return False
