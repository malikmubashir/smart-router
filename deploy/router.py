#!/usr/bin/env python3
"""
Smart Router v2 — Proxy between Claude Code / Cowork and local Ollama.

Default behaviour: route to Ollama. Only fall back to Claude ("passthrough")
when the prompt clearly asks for judgment, opinion, or reasoning.

Two-tier model:
  - fast_model (e.g. gemma4:e4b) for short prompts
  - model     (e.g. gpt-oss:20b) for longer ones

Preloads fast_model on startup so first real call is not a cold start.
Writes a JSONL metric line for every decision with a reason code.
"""

import asyncio
import json
import logging
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import httpx
import uvicorn

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.yaml"

with open(CONFIG_PATH) as f:
    CFG = yaml.safe_load(f)

OLLAMA_URL = CFG["ollama"]["base_url"]
OLLAMA_MODEL = CFG["ollama"]["model"]
OLLAMA_FAST = CFG["ollama"].get("fast_model", OLLAMA_MODEL)
OLLAMA_TIMEOUT = CFG["ollama"]["timeout"]
_CLS_CFG = CFG.get("classifier", {})
CLASSIFIER_ENABLED = _CLS_CFG.get("enabled", True)
CLASSIFIER_TIMEOUT = _CLS_CFG.get("timeout", 30)
WARMUP_ON_START = CFG["ollama"].get("warmup_on_start", False)

PROXY_HOST = CFG["proxy"]["host"]
PROXY_PORT = CFG["proxy"]["port"]
LOG_FILE = BASE_DIR / CFG["proxy"]["log_file"]
METRICS_FILE = BASE_DIR / CFG["proxy"]["metrics_file"]

CLAUDE_ONLY = [k.lower() for k in CFG["routing"]["claude_only_phrases"]]
OLLAMA_HINTS = [k.lower() for k in CFG["routing"]["ollama_phrases"]]
DEFAULT_ROUTE = CFG["routing"].get("default_route", "ollama").lower()
SHORT_WORD_LIMIT = int(CFG["routing"].get("short_prompt_word_limit", 300))
MAX_OUT_TOKENS = int(CFG["routing"].get("max_ollama_output_tokens", 4096))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("smart-router")

# ---------------------------------------------------------------------------
# Metrics helper
# ---------------------------------------------------------------------------
def record_metric(entry: dict):
    entry["timestamp"] = datetime.now(timezone.utc).isoformat()
    with open(METRICS_FILE, "a") as f:
        f.write(json.dumps(entry) + "\n")


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------
def _last_user_text(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            return m["content"]
    return ""


_CLASSIFIER_SYSTEM = (
    "You are a routing classifier. Read the user's request and decide if it is "
    "STRATEGIC or MECHANICAL.\n"
    "STRATEGIC = requires judgment: analysis, evaluation, recommendations, "
    "decisions, tradeoffs, architecture or system design, strategy, planning, "
    "prioritisation, risk/security/compliance/governance/legal matters, "
    "stakeholder-sensitive or board-level writing, root-cause diagnosis, or "
    "anything ambiguous.\n"
    "MECHANICAL = transformation of given material or routine generation: "
    "summarizing, extracting, translating, reformatting, rewriting, proofreading, "
    "drafting boilerplate text or code, unit tests, regex, SQL, templates, "
    "parsing, listing, converting.\n"
    "Answer with exactly one word: STRATEGIC or MECHANICAL. Nothing else."
)


async def _semantic_route(text: str) -> str | None:
    """Concept-level classification using the local tier model that would run
    the task anyway (avoids model-swap thrash on unified memory).
    Returns 'passthrough' | 'ollama' | None (classifier unavailable)."""
    model = OLLAMA_FAST if len(text.split()) <= SHORT_WORD_LIMIT else OLLAMA_MODEL
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _CLASSIFIER_SYSTEM},
            {"role": "user", "content": text[:4000]},
        ],
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_predict": 8},
    }
    try:
        async with httpx.AsyncClient(timeout=CLASSIFIER_TIMEOUT) as client:
            resp = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
            resp.raise_for_status()
            verdict = resp.json().get("message", {}).get("content", "").strip().upper()
        if "STRATEGIC" in verdict:
            return "passthrough"
        if "MECHANICAL" in verdict:
            return "ollama"
        log.warning("Semantic classifier returned unparseable verdict: %r", verdict)
        return None
    except (httpx.HTTPError, httpx.ConnectError) as exc:
        log.warning("Semantic classifier failed: %s", exc)
        return None


async def classify(messages: list[dict]) -> dict:
    """
    Return {'route': 'ollama'|'passthrough', 'reason': str, 'model': str|None}.
    Rules, in order (v4 — concept-based):
      1. Any claude_only phrase anywhere     → passthrough (fast path, judgment wins)
      2. Any ollama phrase in last user msg  → ollama (fast path)
      3. Semantic classification (local LLM) → STRATEGIC=passthrough / MECHANICAL=ollama
      4. default_route                       → ollama or passthrough

    Model pick: short prompts (<= SHORT_WORD_LIMIT words) → fast_model,
    otherwise → main model.
    """
    full_text = " ".join(
        m.get("content", "") for m in messages if isinstance(m.get("content"), str)
    ).lower()

    for kw in CLAUDE_ONLY:
        if kw in full_text:
            return {"route": "passthrough", "reason": f"claude_only:{kw}", "model": None}

    last = _last_user_text(messages).lower()
    for kw in OLLAMA_HINTS:
        if kw in last:
            model = OLLAMA_FAST if len(last.split()) <= SHORT_WORD_LIMIT else OLLAMA_MODEL
            return {"route": "ollama", "reason": f"ollama_hint:{kw}", "model": model}

    if CLASSIFIER_ENABLED and last.strip():
        verdict = await _semantic_route(_last_user_text(messages))
        if verdict == "passthrough":
            return {"route": "passthrough", "reason": "semantic:strategic", "model": None}
        if verdict == "ollama":
            model = OLLAMA_FAST if len(last.split()) <= SHORT_WORD_LIMIT else OLLAMA_MODEL
            return {"route": "ollama", "reason": "semantic:mechanical", "model": model}

    if DEFAULT_ROUTE == "ollama":
        model = OLLAMA_FAST if len(last.split()) <= SHORT_WORD_LIMIT else OLLAMA_MODEL
        return {"route": "ollama", "reason": "default_ollama", "model": model}

    return {"route": "passthrough", "reason": "default_passthrough", "model": None}

# ---------------------------------------------------------------------------
# Ollama call
# ---------------------------------------------------------------------------
async def call_ollama(messages: list[dict], model: str, temperature: float = 0.7,
                      max_tokens: int | None = None) -> dict | None:
    """POST to Ollama's native /api/chat (think disabled) and adapt the
    response to OpenAI shape. Thinking mode is forced off: offload tasks are
    transformations, and runaway reasoning chains crash the 0.31.x runner."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": temperature},
    }
    if max_tokens:
        payload["options"]["num_predict"] = min(max_tokens, MAX_OUT_TOKENS)

    async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
        try:
            resp = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            msg = data.get("message", {})
            return {
                "id": "smart-router-ollama",
                "object": "chat.completion",
                "model": data.get("model", model),
                "choices": [{
                    "index": 0,
                    "message": {"role": msg.get("role", "assistant"),
                                "content": msg.get("content", "")},
                    "finish_reason": data.get("done_reason", "stop"),
                }],
                "usage": {
                    "prompt_tokens": data.get("prompt_eval_count", 0),
                    "completion_tokens": data.get("eval_count", 0),
                    "total_tokens": data.get("prompt_eval_count", 0) + data.get("eval_count", 0),
                },
            }
        except (httpx.HTTPError, httpx.ConnectError) as exc:
            log.warning("Ollama call failed (model=%s): %s", model, exc)
            return None


async def warmup():
    """Preload fast_model with a trivial prompt so the first real call is warm."""
    log.info("Warming up fast_model=%s ...", OLLAMA_FAST)
    t0 = time.monotonic()
    res = await call_ollama(
        [{"role": "user", "content": "ok"}],
        model=OLLAMA_FAST,
        temperature=0,
        max_tokens=4,
    )
    dt = int((time.monotonic() - t0) * 1000)
    if res is None:
        log.warning("Warmup FAILED for %s after %dms", OLLAMA_FAST, dt)
    else:
        log.info("Warmup OK for %s in %dms", OLLAMA_FAST, dt)

# ---------------------------------------------------------------------------
# FastAPI app with lifespan (runs warmup on start)
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    if WARMUP_ON_START:
        try:
            await warmup()
        except Exception as exc:
            log.warning("Warmup raised: %s", exc)
    yield


app = FastAPI(title="Smart Router", version="2.0.0", lifespan=lifespan)


@app.get("/health")
async def health():
    ollama_ok = False
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(f"{OLLAMA_URL}/api/tags")
            ollama_ok = r.status_code == 200
    except Exception:
        pass
    return {
        "status": "ok",
        "ollama": "connected" if ollama_ok else "unreachable",
        "model": OLLAMA_MODEL,
        "fast_model": OLLAMA_FAST,
        "default_route": DEFAULT_ROUTE,
        "port": PROXY_PORT,
    }


@app.get("/metrics")
async def get_metrics():
    if not METRICS_FILE.exists():
        return {"total": 0, "ollama": 0, "passthrough": 0, "ollama_failures": 0}

    ollama_count = passthrough_count = failures = 0
    tokens_saved = total_ms = 0
    by_model: dict[str, int] = {}
    for line in METRICS_FILE.read_text().strip().split("\n"):
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("route") == "ollama":
            ollama_count += 1
            tokens_saved += e.get("estimated_tokens", 0)
            total_ms += e.get("duration_ms", 0)
            m = e.get("model_used", "?")
            by_model[m] = by_model.get(m, 0) + 1
            if e.get("ollama_failed"):
                failures += 1
        elif e.get("route") == "passthrough":
            passthrough_count += 1

    total = ollama_count + passthrough_count
    return {
        "total": total,
        "ollama": ollama_count,
        "passthrough": passthrough_count,
        "ollama_pct": round(ollama_count / total * 100, 1) if total else 0,
        "ollama_failures": failures,
        "estimated_claude_tokens_saved": tokens_saved,
        "avg_ollama_latency_ms": round(total_ms / ollama_count) if ollama_count else 0,
        "by_model": by_model,
    }


@app.get("/metrics/detail")
async def get_metrics_detail():
    if not METRICS_FILE.exists():
        return []
    lines = METRICS_FILE.read_text().strip().split("\n")
    out = []
    for line in lines[-50:]:
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


# ---------------------------------------------------------------------------
# OpenAI-compatible endpoint
# ---------------------------------------------------------------------------
@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    messages = body.get("messages", [])
    model_requested = body.get("model", "unknown")

    decision = await classify(messages)
    route = decision["route"]
    reason = decision["reason"]
    model = decision["model"]

    t0 = time.monotonic()
    total_chars = sum(
        len(m.get("content", "")) for m in messages if isinstance(m.get("content"), str)
    )
    est_tokens = total_chars // 4

    metric = {
        "route": route,
        "reason": reason,
        "model_requested": model_requested,
        "model_used": model,
        "estimated_tokens": est_tokens,
        "message_count": len(messages),
    }

    if route == "ollama":
        log.info("→ OLLAMA [%s] reason=%s est_tokens=%d", model, reason, est_tokens)
        result = await call_ollama(
            messages,
            model=model,
            temperature=body.get("temperature", 0.7),
            max_tokens=body.get("max_tokens"),
        )
        elapsed = int((time.monotonic() - t0) * 1000)
        metric["duration_ms"] = elapsed
        if result is None:
            metric["ollama_failed"] = True
            record_metric(metric)
            log.warning("← OLLAMA FAILED, returning 503")
            return JSONResponse(
                status_code=503,
                content={"error": "ollama_unavailable", "fallback": "use_claude"},
            )
        metric["ollama_failed"] = False
        if "choices" in result and result["choices"]:
            result["choices"][0]["_routed_via"] = "ollama"
            result["choices"][0]["_model_used"] = model
        result["_smart_router"] = {
            "route": "ollama",
            "reason": reason,
            "model_used": model,
            "duration_ms": elapsed,
            "estimated_tokens_saved": est_tokens,
        }
        record_metric(metric)
        log.info("← OLLAMA OK in %dms", elapsed)
        return JSONResponse(content=result)

    # passthrough
    elapsed = int((time.monotonic() - t0) * 1000)
    metric["duration_ms"] = elapsed
    record_metric(metric)
    log.info("→ CLAUDE (passthrough) reason=%s est_tokens=%d", reason, est_tokens)
    return JSONResponse(
        status_code=204, content=None,
        headers={"X-Smart-Route": "passthrough", "X-Smart-Reason": reason},
    )


# ---------------------------------------------------------------------------
# Anthropic-native endpoint
# ---------------------------------------------------------------------------
@app.post("/v1/messages")
async def anthropic_messages(request: Request):
    body = await request.json()
    messages = body.get("messages", [])
    decision = await classify(messages)
    route = decision["route"]
    reason = decision["reason"]
    model = decision["model"]

    t0 = time.monotonic()
    total_chars = sum(
        len(m.get("content", "")) for m in messages if isinstance(m.get("content"), str)
    )
    est_tokens = total_chars // 4
    metric = {
        "route": route,
        "reason": reason,
        "model_requested": body.get("model", "unknown"),
        "model_used": model,
        "estimated_tokens": est_tokens,
        "message_count": len(messages),
    }

    if route == "ollama":
        log.info("→ OLLAMA (Anthropic fmt) [%s] reason=%s", model, reason)
        # Convert Anthropic format to OpenAI for Ollama
        openai_messages = []
        if body.get("system"):
            sys_content = body["system"]
            if isinstance(sys_content, list):
                sys_content = " ".join(
                    b["text"] for b in sys_content if b.get("type") == "text"
                )
            openai_messages.append({"role": "system", "content": sys_content})
        for m in messages:
            content = m.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    b.get("text", "") for b in content if isinstance(b, dict)
                )
            openai_messages.append({"role": m.get("role", "user"), "content": content})

        result = await call_ollama(
            openai_messages,
            model=model,
            temperature=body.get("temperature", 0.7),
            max_tokens=body.get("max_tokens"),
        )
        elapsed = int((time.monotonic() - t0) * 1000)
        metric["duration_ms"] = elapsed
        if result is None:
            metric["ollama_failed"] = True
            record_metric(metric)
            return JSONResponse(
                status_code=503,
                content={"error": "ollama_unavailable", "fallback": "use_claude"},
            )
        metric["ollama_failed"] = False
        record_metric(metric)
        text = ""
        if result.get("choices") and result["choices"][0].get("message"):
            text = result["choices"][0]["message"]["content"]
        resp = {
            "id": f"msg_ollama_{int(time.time())}",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
            "model": model,
            "stop_reason": "end_turn",
            "usage": {"input_tokens": est_tokens, "output_tokens": len(text) // 4},
            "_smart_router": {
                "route": "ollama",
                "reason": reason,
                "model_used": model,
                "duration_ms": elapsed,
                "estimated_tokens_saved": est_tokens,
            },
        }
        log.info("← OLLAMA OK (Anthropic fmt) in %dms", elapsed)
        return JSONResponse(content=resp)

    elapsed = int((time.monotonic() - t0) * 1000)
    metric["duration_ms"] = elapsed
    record_metric(metric)
    log.info("→ CLAUDE (passthrough, Anthropic fmt) reason=%s", reason)
    return JSONResponse(
        status_code=204, content=None,
        headers={"X-Smart-Route": "passthrough", "X-Smart-Reason": reason},
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    log.info("Smart Router v2 starting on %s:%d", PROXY_HOST, PROXY_PORT)
    log.info("Ollama: %s  model=%s  fast_model=%s", OLLAMA_URL, OLLAMA_MODEL, OLLAMA_FAST)
    log.info("Default route: %s  short_word_limit=%d", DEFAULT_ROUTE, SHORT_WORD_LIMIT)
    log.info("Metrics: %s", METRICS_FILE)
    uvicorn.run(app, host=PROXY_HOST, port=PROXY_PORT, log_level="warning")
