"""Only place that talks to the model. OpenAI-compatible /chat/completions, so Ollama (dev) and vLLM (prod)
are the same code. Start-up values come from LLM_* env vars; the platform console can change them at runtime."""
import json
import os
import threading
import time
from collections import deque

import httpx

CONFIG = {
    "base_url": os.environ.get("LLM_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/"),  # not localhost: on Windows it tries IPv6 first, +2 s per call
    "model": os.environ.get("LLM_MODEL", "qwen2.5:7b"),
    "api_key": os.environ.get("LLM_API_KEY", "none"),
    "temperature": 0.0,
    "max_tokens": 400,
    "turn_timeout": float(os.environ.get("LLM_TIMEOUT", 20)),  # whole chat turn; 20 s fits a GPU, a CPU box needs ~120
}
# The embedding model is fixed by env, not editable at runtime: stored vectors only compare with the same model.
EMBED_MODEL = os.environ.get("LLM_EMBED_MODEL", "bge-m3")
DEFAULTS = dict(CONFIG)  # the env-var start values, restored when the console clears its overrides
BREAK_AFTER, BREAK_WINDOW, BREAK_FOR = 3, 60, 30  # 3 failures within 60 s -> skip the model for 30 s

_lock = threading.Lock()
_failures: list[float] = []
_open_until = 0.0
CALLS: deque = deque(maxlen=200)  # recent calls for the console: no prompts or replies, only timing and outcome


class LLMUnavailable(Exception):
    pass


def _fail():
    global _open_until
    with _lock:
        now = time.time()
        _failures[:] = [t for t in _failures if now - t < BREAK_WINDOW] + [now]
        if len(_failures) >= BREAK_AFTER:
            _open_until, _failures[:] = now + BREAK_FOR, []


def reset():
    global _open_until
    with _lock:
        _failures.clear()
        _open_until = 0.0


def breaker() -> dict:
    with _lock:
        return {"open": time.time() < _open_until, "open_for_s": max(0, round(_open_until - time.time(), 1)),
                "recent_failures": len(_failures)}


def chat(messages: list[dict], tools: list[dict] | None, timeout: float = 20, guarded: bool = True) -> dict:
    """-> {"content": str, "tool_calls": [{"id", "name", "arguments": dict}], "usage": dict}.
    Any failure or odd shape -> LLMUnavailable. guarded=False (console playground) neither trips nor obeys the breaker."""
    if guarded and time.time() < _open_until:
        raise LLMUnavailable("circuit open")
    cfg = dict(CONFIG)
    payload = {"model": cfg["model"], "messages": messages, "temperature": cfg["temperature"], "max_tokens": cfg["max_tokens"]}
    if tools:
        payload["tools"] = tools
    t0 = time.monotonic()
    try:
        r = httpx.post(cfg["base_url"] + "/chat/completions", json=payload, timeout=max(timeout, 1),
                       headers={"Authorization": f"Bearer {cfg['api_key']}"})
        r.raise_for_status()
        body = r.json()
        msg = body["choices"][0]["message"]
        content = msg.get("content") or ""
        calls = []
        for i, c in enumerate(msg.get("tool_calls") or []):
            fn = c["function"]
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                args = json.loads(args) if args.strip() else {}
            if not isinstance(fn["name"], str) or not isinstance(args, dict) or not isinstance(content, str):
                raise TypeError("bad tool call")
            calls.append({"id": str(c.get("id") or f"call_{i}"), "name": fn["name"], "arguments": args})
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        CALLS.append({"ts": time.time(), "ms": round((time.monotonic() - t0) * 1000), "ok": False,
                      "model": cfg["model"], "error": f"{type(e).__name__}: {e}"[:200]})
        if guarded:
            _fail()
        raise LLMUnavailable(str(e)) from e
    CALLS.append({"ts": time.time(), "ms": round((time.monotonic() - t0) * 1000), "ok": True, "model": cfg["model"],
                  "tool_calls": len(calls), "prompt_tokens": usage.get("prompt_tokens"),
                  "completion_tokens": usage.get("completion_tokens")})
    if guarded:
        with _lock:
            _failures.clear()
    return {"content": content, "tool_calls": calls, "usage": usage}


def probe(timeout: float = 5) -> dict:
    """Is the model server reachable, how fast, and which models does it offer (GET /models)."""
    cfg = dict(CONFIG)
    t0 = time.monotonic()
    try:
        r = httpx.get(cfg["base_url"] + "/models", timeout=timeout, headers={"Authorization": f"Bearer {cfg['api_key']}"})
        r.raise_for_status()
        models = sorted(str(m.get("id")) for m in r.json().get("data", []) if isinstance(m, dict))
        return {"reachable": True, "ms": round((time.monotonic() - t0) * 1000), "models": models,
                "model_available": cfg["model"] in models}
    except (httpx.HTTPError, ValueError, AttributeError, TypeError) as e:
        return {"reachable": False, "ms": round((time.monotonic() - t0) * 1000), "error": f"{type(e).__name__}: {e}"[:200]}


def embed(texts: list[str], timeout: float = 120) -> list[list[float]]:
    """Vectors for texts, same order, unit length. Same server as chat (OpenAI-compatible /embeddings)."""
    cfg = dict(CONFIG)
    try:
        r = httpx.post(cfg["base_url"] + "/embeddings", json={"model": EMBED_MODEL, "input": texts}, timeout=timeout,
                       headers={"Authorization": f"Bearer {cfg['api_key']}"})
        r.raise_for_status()
        rows = sorted(r.json()["data"], key=lambda d: d["index"])
        vecs = [[float(x) for x in d["embedding"]] for d in rows]
        if len(vecs) != len(texts) or not all(vecs):
            raise ValueError("wrong number of embeddings")
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise LLMUnavailable(f"embeddings: {e}") from e
    out = []
    for v in vecs:
        n = sum(x * x for x in v) ** 0.5 or 1.0
        out.append([x / n for x in v])
    return out
