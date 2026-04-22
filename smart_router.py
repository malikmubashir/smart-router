#!/usr/bin/env python3
"""
Smart Router Proxy — Task-Aware Multi-Model Orchestrator
=========================================================
Routes tasks to the right model based on complexity classification.
Preserves Claude credits for high-value work, offloads commodity tasks to Ollama/Kimi.

Author: Dr. Mubashir / Global Apex
Stack: Python 3.11+, FastAPI, httpx, Ollama, Anthropic API, Kimi/OpenClaw
"""

import os
import re
import json
import time
import hashlib
import logging
from enum import Enum
from datetime import datetime, timezone
from dataclasses import dataclass, field, asdict
from typing import Optional
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# ─── Configuration ───────────────────────────────────────────────────────────

LOG_DIR = Path.home() / ".smart-router" / "logs"
METRICS_FILE = Path.home() / ".smart-router" / "metrics.jsonl"
CONFIG_FILE = Path.home() / ".smart-router" / "config.json"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "router.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("smart-router")


# ─── Model Registry ─────────────────────────────────────────────────────────

class ModelTier(str, Enum):
    LOCAL_FAST = "local_fast"       # Ollama small models — drafts, reformatting
    LOCAL_HEAVY = "local_heavy"     # Ollama large models — code gen, analysis
    CLOUD_CHEAP = "cloud_cheap"     # Kimi / GPT-4o-mini — translation, summaries
    CLOUD_MID = "cloud_mid"         # Claude Haiku / Sonnet — structured work
    CLOUD_PREMIUM = "cloud_premium" # Claude Opus — deep reasoning, strategy


@dataclass
class ModelConfig:
    name: str
    tier: ModelTier
    endpoint: str
    model_id: str
    cost_per_1k_input: float   # USD
    cost_per_1k_output: float  # USD
    max_context: int           # tokens
    supports_tools: bool = False
    supports_vision: bool = False
    active: bool = True


DEFAULT_MODELS = {
    # ── Local (Ollama) — reflects models actually installed on the target Mac ──
    # v2: switched default small model from Qwen 2.5 7B to Gemma 4 e4b (8B) for
    # snappier first-token on short transformation tasks. CodeLlama dropped — not
    # installed in the current stack; gemma4:31b takes its slot for heavy local work.
    "ollama-gemma-small": ModelConfig(
        name="Gemma 4 e4b 8B (Local, fast)",
        tier=ModelTier.LOCAL_FAST,
        endpoint="http://localhost:11434/api/chat",
        model_id="gemma4:e4b",
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        max_context=32768,
    ),
    "ollama-gpt-oss": ModelConfig(
        name="GPT-OSS 20B (Local)",
        tier=ModelTier.LOCAL_HEAVY,
        endpoint="http://localhost:11434/api/chat",
        model_id="gpt-oss:20b",
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        max_context=32768,
        supports_tools=True,
    ),
    "ollama-gemma-large": ModelConfig(
        name="Gemma 4 31B (Local, heavy)",
        tier=ModelTier.LOCAL_HEAVY,
        endpoint="http://localhost:11434/api/chat",
        model_id="gemma4:31b",
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        max_context=32768,
    ),

    # ── Cloud Cheap ──
    "kimi-k2.5": ModelConfig(
        name="Kimi K2.5 (Cloud)",
        tier=ModelTier.CLOUD_CHEAP,
        endpoint="http://localhost:18790/v1/chat/completions",  # OpenClaw bridge
        model_id="kimi-k2.5",
        cost_per_1k_input=0.001,
        cost_per_1k_output=0.002,
        max_context=128000,
        supports_tools=True,
    ),

    # ── Claude (via API) ──
    "claude-haiku": ModelConfig(
        name="Claude Haiku 4.5",
        tier=ModelTier.CLOUD_MID,
        endpoint="https://api.anthropic.com/v1/messages",
        model_id="claude-haiku-4-5-20251001",
        cost_per_1k_input=0.0008,
        cost_per_1k_output=0.004,
        max_context=200000,
        supports_tools=True,
        supports_vision=True,
    ),
    "claude-sonnet": ModelConfig(
        name="Claude Sonnet 4.6",
        tier=ModelTier.CLOUD_MID,
        endpoint="https://api.anthropic.com/v1/messages",
        model_id="claude-sonnet-4-6",
        cost_per_1k_input=0.003,
        cost_per_1k_output=0.015,
        max_context=200000,
        supports_tools=True,
        supports_vision=True,
    ),
    "claude-opus": ModelConfig(
        name="Claude Opus 4.6",
        tier=ModelTier.CLOUD_PREMIUM,
        endpoint="https://api.anthropic.com/v1/messages",
        model_id="claude-opus-4-6",
        cost_per_1k_input=0.015,
        cost_per_1k_output=0.075,
        max_context=200000,
        supports_tools=True,
        supports_vision=True,
    ),
}


# ─── Task Classification Engine ─────────────────────────────────────────────

class TaskCategory(str, Enum):
    FORMATTING = "formatting"           # Reformat, convert, clean text
    TRANSLATION = "translation"         # Language translation
    EXTRACTION = "extraction"           # Pull data from text/docs
    SUMMARIZATION = "summarization"     # Condense content
    SIMPLE_QA = "simple_qa"             # Factual lookups
    CODE_SIMPLE = "code_simple"         # Small scripts, one-liners
    CODE_COMPLEX = "code_complex"       # Architecture, debugging, multi-file
    WRITING_DRAFT = "writing_draft"     # First drafts, brainstorming
    WRITING_FINAL = "writing_final"     # Polished output, client-facing
    ANALYSIS = "analysis"              # Data analysis, comparisons
    STRATEGY = "strategy"              # Board-level thinking, decisions
    RESEARCH = "research"              # Deep web research, synthesis
    CONVERSATION = "conversation"       # Chat, discussion
    VISION = "vision"                  # Image analysis


# Keyword patterns for classification
TASK_PATTERNS: dict[TaskCategory, list[str]] = {
    TaskCategory.FORMATTING: [
        r"\b(format|reformat|indent|prettify|clean up|markdown|restructure)\b",
        r"\b(convert to|change format|fix formatting|beautify)\b",
        r"\b(tabulate|to bullets?|bullet points?|to table|as a table)\b",
    ],
    TaskCategory.TRANSLATION: [
        r"\b(translate|traduire|traduction|ترجم[ہھ])\b",
        r"\b(in french|in urdu|en français|in english|in arabic)\b",
    ],
    TaskCategory.EXTRACTION: [
        r"\b(extract|pull out|get the|list all|find all|parse)\b",
        r"\b(scrape|harvest|collect from)\b",
    ],
    TaskCategory.SUMMARIZATION: [
        r"\b(summarize|summarise|summary|tldr|tl;dr|résumé|condense|brief)\b",
        r"\b(key points|main takeaways|overview of)\b",
        r"\b(minutes of|meeting notes|procès.?verbal|compte.?rendu)\b",
        r"\b(one.?pager|readout|debrief|recap|executive recap)\b",
    ],
    TaskCategory.SIMPLE_QA: [
        r"\b(what is|who is|when did|where is|how many|define)\b",
        r"\b(explain briefly|quick question|tell me about)\b",
    ],
    TaskCategory.CODE_SIMPLE: [
        r"\b(write a function|one-liner|regex for|script to|snippet)\b",
        r"\b(fix this error|debug this line|simple script)\b",
    ],
    TaskCategory.CODE_COMPLEX: [
        r"\b(architect|refactor|design pattern|multi-file|full app)\b",
        r"\b(system design|api design|database schema|microservice)\b",
        r"\b(debug complex|race condition|memory leak|performance)\b",
    ],
    TaskCategory.WRITING_DRAFT: [
        r"\b(draft|brainstorm|rough version|first pass|outline)\b",
        r"\b(ideas for|sketch out|initial thoughts)\b",
        r"\b(rewrite|rephrase|reword|shorten|expand|proofread|correct the)\b",
        r"\b(subject line|headline|tagline|title for)\b",
    ],
    TaskCategory.WRITING_FINAL: [
        r"\b(polish|finalize|client.?facing|board.?level|publication)\b",
        r"\b(motivation letter|executive summary|formal report)\b",
        r"\b(professional email|lettre de motivation)\b",
        r"\b(board pack|steering committee|comité de pilotage|copil)\b",
        r"\b(kpi report|status report|monthly report|quarterly report)\b",
    ],
    TaskCategory.ANALYSIS: [
        r"\b(analyze|analyse|compare|benchmark|evaluate|assess)\b",
        r"\b(pros and cons|trade.?offs|cost.?benefit|swot)\b",
    ],
    TaskCategory.STRATEGY: [
        r"\b(strategy|strategic|roadmap|vision|governance)\b",
        r"\b(board presentation|investment thesis|negotiation)\b",
        r"\b(48 laws|stakeholder management|transformation)\b",
    ],
    TaskCategory.RESEARCH: [
        r"\b(research|investigate|deep dive|comprehensive review)\b",
        r"\b(literature review|state of the art|market analysis)\b",
    ],
    TaskCategory.VISION: [
        r"\b(image|photo|screenshot|picture|diagram|scan)\b",
        r"\b(what do you see|describe this image|ocr)\b",
    ],
}

# Category → Default model tier mapping.
# v2 policy: local-first. Ollama handles everything transformation-shaped
# (formatting, extraction, translation, summarization, simple QA, drafting).
# Kimi moves to fallback for when local is cold or fails. Claude only for
# judgment-heavy work (analysis, complex code, final writing, strategy, vision).
CATEGORY_ROUTING: dict[TaskCategory, list[str]] = {
    # Tier 1: Free local models — commodity transformation
    TaskCategory.FORMATTING:     ["ollama-gemma-small", "ollama-gpt-oss"],
    TaskCategory.EXTRACTION:     ["ollama-gpt-oss", "ollama-gemma-small"],
    TaskCategory.SIMPLE_QA:      ["ollama-gemma-small", "ollama-gpt-oss", "kimi-k2.5"],
    TaskCategory.CONVERSATION:   ["ollama-gemma-small", "ollama-gpt-oss", "kimi-k2.5"],

    # Tier 2: Local first, cloud cheap as fallback
    TaskCategory.TRANSLATION:    ["ollama-gemma-small", "ollama-gpt-oss", "kimi-k2.5"],
    TaskCategory.SUMMARIZATION:  ["ollama-gemma-small", "ollama-gpt-oss", "kimi-k2.5"],
    TaskCategory.CODE_SIMPLE:    ["ollama-gpt-oss", "ollama-gemma-large", "claude-haiku"],
    TaskCategory.WRITING_DRAFT:  ["ollama-gemma-small", "ollama-gpt-oss", "kimi-k2.5"],

    # Tier 3: Claude Haiku/Sonnet — quality matters
    TaskCategory.ANALYSIS:       ["claude-haiku", "claude-sonnet"],
    TaskCategory.CODE_COMPLEX:   ["claude-sonnet", "claude-haiku"],
    TaskCategory.WRITING_FINAL:  ["claude-sonnet", "claude-opus"],
    TaskCategory.RESEARCH:       ["claude-sonnet", "claude-haiku"],

    # Tier 4: Claude Opus only — strategic, high-stakes
    TaskCategory.STRATEGY:       ["claude-opus", "claude-sonnet"],

    # Special: requires vision capability
    TaskCategory.VISION:         ["claude-haiku", "claude-sonnet"],
}


def classify_task(prompt: str) -> tuple[TaskCategory, float]:
    """
    Classify a task based on prompt content.
    Returns (category, confidence) where confidence is 0.0-1.0.

    Uses a scoring approach: each category accumulates pattern match scores,
    with additional heuristics for prompt length and structural cues.
    """
    prompt_lower = prompt.lower()
    scores: dict[TaskCategory, float] = {cat: 0.0 for cat in TaskCategory}

    # Pattern matching
    for category, patterns in TASK_PATTERNS.items():
        for pattern in patterns:
            matches = re.findall(pattern, prompt_lower)
            scores[category] += len(matches) * 1.0

    # Length heuristics — long prompts likely need stronger models
    word_count = len(prompt.split())
    if word_count > 500:
        scores[TaskCategory.ANALYSIS] += 0.5
        scores[TaskCategory.RESEARCH] += 0.5
        scores[TaskCategory.SUMMARIZATION] += 0.3
    elif word_count < 5:
        # Very short prompts are almost always conversational
        scores[TaskCategory.CONVERSATION] += 1.0
    elif word_count < 20:
        scores[TaskCategory.CONVERSATION] += 0.3

    # Code detection
    code_indicators = [
        r"```", r"def ", r"class ", r"import ", r"function ",
        r"const ", r"let ", r"var ", r"SELECT ", r"CREATE TABLE",
    ]
    code_score = sum(1 for p in code_indicators if re.search(p, prompt))
    if code_score >= 3:
        scores[TaskCategory.CODE_COMPLEX] += 1.5
    elif code_score >= 1:
        scores[TaskCategory.CODE_SIMPLE] += 1.0

    # Pick winner
    best_category = max(scores, key=scores.get)
    best_score = scores[best_category]
    total_score = sum(scores.values())

    if total_score == 0:
        return TaskCategory.CONVERSATION, 0.3

    confidence = min(best_score / max(total_score, 1.0), 1.0)

    # If confidence is very low, default to conversation
    if confidence < 0.2:
        return TaskCategory.CONVERSATION, confidence

    return best_category, confidence


def select_model(
    category: TaskCategory,
    force_model: Optional[str] = None,
    require_vision: bool = False,
    require_tools: bool = False,
    min_context: int = 0,
) -> ModelConfig:
    """
    Select the best model for a task category.
    Respects capability requirements and falls through the preference chain.
    """
    if force_model and force_model in DEFAULT_MODELS:
        model = DEFAULT_MODELS[force_model]
        if model.active:
            return model

    candidates = CATEGORY_ROUTING.get(category, ["ollama-gpt-oss"])

    for model_key in candidates:
        if model_key not in DEFAULT_MODELS:
            continue
        model = DEFAULT_MODELS[model_key]
        if not model.active:
            continue
        if require_vision and not model.supports_vision:
            continue
        if require_tools and not model.supports_tools:
            continue
        if min_context > 0 and model.max_context < min_context:
            continue
        return model

    # Ultimate fallback
    return DEFAULT_MODELS["ollama-gpt-oss"]


# ─── Model Adapters ──────────────────────────────────────────────────────────

async def call_ollama(model: ModelConfig, messages: list[dict], **kwargs) -> dict:
    """Call Ollama local API."""
    payload = {
        "model": model.model_id,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": kwargs.get("temperature", 0.7),
            "num_predict": kwargs.get("max_tokens", 4096),
        },
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(model.endpoint, json=payload)
        resp.raise_for_status()
        data = resp.json()
    return {
        "content": data.get("message", {}).get("content", ""),
        "model": model.model_id,
        "input_tokens": data.get("prompt_eval_count", 0),
        "output_tokens": data.get("eval_count", 0),
        "duration_ms": data.get("total_duration", 0) / 1_000_000,
    }


async def call_openai_compat(model: ModelConfig, messages: list[dict], **kwargs) -> dict:
    """Call OpenAI-compatible API (Kimi/OpenClaw, etc.)."""
    payload = {
        "model": model.model_id,
        "messages": messages,
        "temperature": kwargs.get("temperature", 0.7),
        "max_tokens": kwargs.get("max_tokens", 4096),
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("OPENAI_API_KEY", "")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(model.endpoint, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    choice = data.get("choices", [{}])[0]
    usage = data.get("usage", {})
    return {
        "content": choice.get("message", {}).get("content", ""),
        "model": model.model_id,
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "duration_ms": 0,
    }


async def call_anthropic(model: ModelConfig, messages: list[dict], **kwargs) -> dict:
    """Call Anthropic Claude API."""
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY not set")

    # Convert from OpenAI message format to Anthropic format
    system_msg = ""
    anthropic_messages = []
    for msg in messages:
        if msg["role"] == "system":
            system_msg = msg["content"]
        else:
            anthropic_messages.append({
                "role": msg["role"],
                "content": msg["content"],
            })

    payload = {
        "model": model.model_id,
        "max_tokens": kwargs.get("max_tokens", 4096),
        "messages": anthropic_messages,
    }
    if system_msg:
        payload["system"] = system_msg

    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(model.endpoint, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    content_blocks = data.get("content", [])
    text = " ".join(b.get("text", "") for b in content_blocks if b.get("type") == "text")
    usage = data.get("usage", {})
    return {
        "content": text,
        "model": model.model_id,
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "duration_ms": 0,
    }


async def dispatch(model: ModelConfig, messages: list[dict], **kwargs) -> dict:
    """Route to the correct adapter based on model endpoint."""
    start = time.monotonic()

    if "localhost:11434" in model.endpoint:
        result = await call_ollama(model, messages, **kwargs)
    elif "anthropic.com" in model.endpoint:
        result = await call_anthropic(model, messages, **kwargs)
    else:
        result = await call_openai_compat(model, messages, **kwargs)

    elapsed = (time.monotonic() - start) * 1000
    if result["duration_ms"] == 0:
        result["duration_ms"] = elapsed

    return result


# ─── Metrics & Logging ───────────────────────────────────────────────────────

@dataclass
class RequestMetric:
    timestamp: str
    task_category: str
    confidence: float
    model_selected: str
    model_tier: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: float
    prompt_hash: str   # privacy: hash not full prompt
    forced: bool

    def to_json(self) -> str:
        return json.dumps(asdict(self))


def log_metric(metric: RequestMetric):
    """Append metric to JSONL file."""
    METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(METRICS_FILE, "a") as f:
        f.write(metric.to_json() + "\n")


def compute_cost(model: ModelConfig, input_tokens: int, output_tokens: int) -> float:
    """Calculate cost in USD."""
    return (
        (input_tokens / 1000) * model.cost_per_1k_input
        + (output_tokens / 1000) * model.cost_per_1k_output
    )


def load_metrics(last_n: int = 0) -> list[dict]:
    """Load metrics from JSONL file."""
    if not METRICS_FILE.exists():
        return []
    lines = METRICS_FILE.read_text().strip().split("\n")
    metrics = [json.loads(line) for line in lines if line.strip()]
    if last_n > 0:
        return metrics[-last_n:]
    return metrics


# ─── FastAPI Application ─────────────────────────────────────────────────────

app = FastAPI(
    title="Smart Router Proxy",
    description="Task-aware multi-model routing for Dr. Mubashir's AI stack",
    version="2.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _warmup_local_models() -> None:
    """
    v2: preload the LOCAL_FAST model so the first user call doesn't pay the
    cold-start tax (which on Ollama can be 3-8s for an 8B). Fire-and-forget
    intent: we log and move on if it fails — the router must come up either
    way. Controlled by SMART_ROUTER_WARMUP=0 to skip (useful for CI).
    """
    if os.getenv("SMART_ROUTER_WARMUP", "1") == "0":
        log.info("Warmup disabled by SMART_ROUTER_WARMUP=0")
        return
    target = DEFAULT_MODELS.get("ollama-gemma-small")
    if not target or not target.enabled:
        log.info("Warmup skipped: ollama-gemma-small not available")
        return
    try:
        log.info(f"Warming up {target.name} ({target.model_id}) ...")
        await call_ollama(
            target,
            [{"role": "user", "content": "ok"}],
            temperature=0.0,
            max_tokens=4,
        )
        log.info(f"Warmup complete for {target.model_id}")
    except Exception as e:
        log.warning(f"Warmup failed (non-fatal): {e}")


class ChatRequest(BaseModel):
    messages: list[dict] = Field(..., description="OpenAI-format messages")
    force_model: Optional[str] = Field(None, description="Override model selection")
    force_category: Optional[str] = Field(None, description="Override task classification")
    temperature: float = Field(0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(4096, ge=1, le=200000)
    require_vision: bool = False
    require_tools: bool = False


class ClassifyRequest(BaseModel):
    prompt: str


# ── Routes ──

@app.post("/v1/chat/completions")
async def chat_completions(req: ChatRequest):
    """
    OpenAI-compatible endpoint with automatic task routing.
    Drop-in replacement: just change your base_url to this proxy.
    """
    # Extract the user prompt for classification
    user_prompt = ""
    for msg in reversed(req.messages):
        if msg.get("role") == "user":
            content = msg.get("content", "")
            if isinstance(content, str):
                user_prompt = content
            elif isinstance(content, list):
                user_prompt = " ".join(
                    p.get("text", "") for p in content if p.get("type") == "text"
                )
            break

    # Classify
    if req.force_category:
        try:
            category = TaskCategory(req.force_category)
            confidence = 1.0
        except ValueError:
            category, confidence = classify_task(user_prompt)
    else:
        category, confidence = classify_task(user_prompt)

    # Select model
    model = select_model(
        category,
        force_model=req.force_model,
        require_vision=req.require_vision,
        require_tools=req.require_tools,
    )

    forced = req.force_model is not None or req.force_category is not None

    log.info(
        f"[ROUTE] category={category.value} confidence={confidence:.2f} "
        f"model={model.name} tier={model.tier.value} forced={forced}"
    )

    # Dispatch
    try:
        result = await dispatch(model, req.messages, temperature=req.temperature, max_tokens=req.max_tokens)
    except Exception as e:
        log.error(f"[ERROR] {model.name}: {e}")
        # Try fallback
        fallback_models = CATEGORY_ROUTING.get(category, [])
        result = None
        for fallback_key in fallback_models:
            if fallback_key == req.force_model:
                continue
            fb_model = DEFAULT_MODELS.get(fallback_key)
            if fb_model and fb_model.active:
                try:
                    log.info(f"[FALLBACK] Trying {fb_model.name}")
                    result = await dispatch(fb_model, req.messages, temperature=req.temperature, max_tokens=req.max_tokens)
                    model = fb_model
                    break
                except Exception:
                    continue
        if result is None:
            raise HTTPException(status_code=502, detail=f"All models failed for {category.value}")

    # Metrics
    cost = compute_cost(model, result["input_tokens"], result["output_tokens"])
    metric = RequestMetric(
        timestamp=datetime.now(timezone.utc).isoformat(),
        task_category=category.value,
        confidence=confidence,
        model_selected=model.name,
        model_tier=model.tier.value,
        input_tokens=result["input_tokens"],
        output_tokens=result["output_tokens"],
        cost_usd=cost,
        duration_ms=result["duration_ms"],
        prompt_hash=hashlib.sha256(user_prompt.encode()).hexdigest()[:12],
        forced=forced,
    )
    log_metric(metric)

    # Return OpenAI-compatible response
    return {
        "id": f"sr-{int(time.time())}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model.model_id,
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": result["content"],
            },
            "finish_reason": "stop",
        }],
        "usage": {
            "prompt_tokens": result["input_tokens"],
            "completion_tokens": result["output_tokens"],
            "total_tokens": result["input_tokens"] + result["output_tokens"],
        },
        # Extra metadata not in OpenAI spec
        "_routing": {
            "task_category": category.value,
            "confidence": confidence,
            "model_name": model.name,
            "model_tier": model.tier.value,
            "cost_usd": cost,
            "forced": forced,
        },
    }


@app.post("/v1/classify")
async def classify_endpoint(req: ClassifyRequest):
    """Classify a prompt without executing it. Useful for testing routing logic."""
    category, confidence = classify_task(req.prompt)
    model = select_model(category)
    candidates = CATEGORY_ROUTING.get(category, [])
    return {
        "category": category.value,
        "confidence": confidence,
        "selected_model": model.name,
        "model_tier": model.tier.value,
        "candidate_chain": candidates,
    }


@app.get("/v1/models")
async def list_models():
    """List all registered models and their status."""
    return {
        "models": [
            {
                "key": key,
                "name": m.name,
                "tier": m.tier.value,
                "active": m.active,
                "cost_input_1k": m.cost_per_1k_input,
                "cost_output_1k": m.cost_per_1k_output,
                "max_context": m.max_context,
                "vision": m.supports_vision,
                "tools": m.supports_tools,
            }
            for key, m in DEFAULT_MODELS.items()
        ]
    }


@app.get("/v1/metrics")
async def get_metrics(last_n: int = 50):
    """Get recent routing metrics."""
    metrics = load_metrics(last_n)
    total_cost = sum(m.get("cost_usd", 0) for m in metrics)
    by_tier = {}
    by_category = {}
    for m in metrics:
        tier = m.get("model_tier", "unknown")
        cat = m.get("task_category", "unknown")
        by_tier[tier] = by_tier.get(tier, 0) + 1
        by_category[cat] = by_category.get(cat, 0) + 1

    return {
        "total_requests": len(metrics),
        "total_cost_usd": round(total_cost, 6),
        "requests_by_tier": by_tier,
        "requests_by_category": by_category,
        "recent": metrics[-10:],
    }


@app.get("/v1/metrics/savings")
async def get_savings():
    """
    Calculate how much Claude credit was saved by routing to cheaper models.
    Compares actual cost vs hypothetical cost if everything went to Sonnet.
    """
    metrics = load_metrics()
    actual_cost = sum(m.get("cost_usd", 0) for m in metrics)

    # Hypothetical: everything at Sonnet pricing
    sonnet = DEFAULT_MODELS["claude-sonnet"]
    hypothetical_cost = sum(
        compute_cost(sonnet, m.get("input_tokens", 0), m.get("output_tokens", 0))
        for m in metrics
    )

    saved = hypothetical_cost - actual_cost
    return {
        "actual_cost_usd": round(actual_cost, 6),
        "hypothetical_sonnet_cost_usd": round(hypothetical_cost, 6),
        "saved_usd": round(saved, 6),
        "savings_pct": round((saved / hypothetical_cost * 100) if hypothetical_cost > 0 else 0, 1),
        "total_requests": len(metrics),
    }


@app.post("/v1/models/{model_key}/toggle")
async def toggle_model(model_key: str):
    """Enable/disable a model."""
    if model_key not in DEFAULT_MODELS:
        raise HTTPException(status_code=404, detail=f"Model {model_key} not found")
    model = DEFAULT_MODELS[model_key]
    model.active = not model.active
    return {"model": model_key, "active": model.active}


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    """Live metrics dashboard."""
    return DASHBOARD_HTML


# ─── Dashboard HTML ──────────────────────────────────────────────────────────

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Smart Router — Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    --bg: #0f1117; --surface: #1a1d27; --border: #2a2d3a;
    --text: #e4e4e7; --muted: #8b8d97; --accent: #6366f1;
    --green: #22c55e; --yellow: #eab308; --red: #ef4444; --blue: #3b82f6;
  }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { background: var(--bg); color: var(--text); font-family: 'SF Mono', 'Fira Code', monospace; font-size: 14px; padding: 24px; }
  h1 { font-size: 20px; margin-bottom: 24px; color: var(--accent); }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; margin-bottom: 24px; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 20px; }
  .card h3 { font-size: 12px; text-transform: uppercase; color: var(--muted); letter-spacing: 1px; margin-bottom: 8px; }
  .card .value { font-size: 28px; font-weight: 700; }
  .green { color: var(--green); } .yellow { color: var(--yellow); }
  .red { color: var(--red); } .blue { color: var(--blue); }
  table { width: 100%; border-collapse: collapse; }
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 1px; }
  .tier-badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600; }
  .tier-local_fast { background: #1a3a1a; color: var(--green); }
  .tier-local_heavy { background: #1a2a3a; color: var(--blue); }
  .tier-cloud_cheap { background: #3a3a1a; color: var(--yellow); }
  .tier-cloud_mid { background: #3a2a1a; color: #f97316; }
  .tier-cloud_premium { background: #3a1a2a; color: var(--red); }
  .refresh-btn { background: var(--accent); color: white; border: none; padding: 8px 16px; border-radius: 6px; cursor: pointer; font-family: inherit; margin-bottom: 24px; }
  .refresh-btn:hover { opacity: 0.85; }
  #status { color: var(--muted); font-size: 12px; margin-left: 12px; }
</style>
</head>
<body>
<h1>⚡ Smart Router — Metrics Dashboard</h1>
<button class="refresh-btn" onclick="refresh()">Refresh</button>
<span id="status"></span>

<div class="grid" id="summary"></div>

<div class="card" style="margin-bottom:24px">
  <h3>Routing by Category</h3>
  <div id="by-category"></div>
</div>

<div class="card" style="margin-bottom:24px">
  <h3>Routing by Tier</h3>
  <div id="by-tier"></div>
</div>

<div class="card">
  <h3>Recent Requests</h3>
  <div style="overflow-x:auto">
    <table>
      <thead><tr>
        <th>Time</th><th>Category</th><th>Confidence</th>
        <th>Model</th><th>Tier</th><th>Tokens</th><th>Cost</th><th>Latency</th>
      </tr></thead>
      <tbody id="recent"></tbody>
    </table>
  </div>
</div>

<script>
async function refresh() {
  document.getElementById('status').textContent = 'Loading...';
  try {
    const [metrics, savings] = await Promise.all([
      fetch('/v1/metrics?last_n=200').then(r => r.json()),
      fetch('/v1/metrics/savings').then(r => r.json()),
    ]);

    // Summary cards
    document.getElementById('summary').innerHTML = `
      <div class="card"><h3>Total Requests</h3><div class="value blue">${metrics.total_requests}</div></div>
      <div class="card"><h3>Total Cost</h3><div class="value yellow">$${metrics.total_cost_usd.toFixed(4)}</div></div>
      <div class="card"><h3>Saved vs All-Sonnet</h3><div class="value green">$${savings.saved_usd.toFixed(4)} (${savings.savings_pct}%)</div></div>
      <div class="card"><h3>Local Offload Rate</h3><div class="value green">${localRate(metrics)}%</div></div>
    `;

    // By category
    const catHtml = Object.entries(metrics.requests_by_category)
      .sort((a,b) => b[1]-a[1])
      .map(([k,v]) => `<div style="display:flex;justify-content:space-between;padding:4px 0"><span>${k}</span><span style="color:var(--accent)">${v}</span></div>`)
      .join('');
    document.getElementById('by-category').innerHTML = catHtml || '<span style="color:var(--muted)">No data</span>';

    // By tier
    const tierHtml = Object.entries(metrics.requests_by_tier)
      .sort((a,b) => b[1]-a[1])
      .map(([k,v]) => `<div style="display:flex;justify-content:space-between;padding:4px 0"><span class="tier-badge tier-${k}">${k}</span><span>${v}</span></div>`)
      .join('');
    document.getElementById('by-tier').innerHTML = tierHtml || '<span style="color:var(--muted)">No data</span>';

    // Recent table
    const rows = (metrics.recent || []).reverse().map(m => `
      <tr>
        <td>${new Date(m.timestamp).toLocaleTimeString()}</td>
        <td>${m.task_category}</td>
        <td>${(m.confidence*100).toFixed(0)}%</td>
        <td>${m.model_selected}</td>
        <td><span class="tier-badge tier-${m.model_tier}">${m.model_tier}</span></td>
        <td>${m.input_tokens + m.output_tokens}</td>
        <td>$${m.cost_usd.toFixed(6)}</td>
        <td>${m.duration_ms.toFixed(0)}ms</td>
      </tr>
    `).join('');
    document.getElementById('recent').innerHTML = rows || '<tr><td colspan="8" style="color:var(--muted)">No requests yet</td></tr>';

    document.getElementById('status').textContent = 'Updated ' + new Date().toLocaleTimeString();
  } catch(e) {
    document.getElementById('status').textContent = 'Error: ' + e.message;
  }
}

function localRate(metrics) {
  const tiers = metrics.requests_by_tier || {};
  const local = (tiers.local_fast || 0) + (tiers.local_heavy || 0);
  const total = Object.values(tiers).reduce((a,b) => a+b, 0);
  return total ? ((local/total)*100).toFixed(0) : '0';
}

refresh();
setInterval(refresh, 10000);
</script>
</body>
</html>"""


# ─── Entry Point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.getenv("SMART_ROUTER_PORT", "8100"))
    log.info(f"Starting Smart Router v2.0.0 on port {port}")
    log.info("Policy: local-first (Ollama) for transformation, Claude for judgment")
    log.info(f"Dashboard: http://localhost:{port}/dashboard")
    log.info(f"API: http://localhost:{port}/v1/chat/completions")
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
