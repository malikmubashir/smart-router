# Smart Router Proxy

**v2.0.0** — Task-aware multi-model routing for AI workloads. Classifies prompts by complexity and routes them to the cheapest capable model. Save your premium API credits for work that actually needs them.

## What's new in v2.0

**Local-first by default.** Transformation-shaped work (formatting, extraction, translation, summarization, simple QA, first drafts) now goes to Ollama before Kimi. v1 flipped this the other way — v2 prefers free local inference when it's good enough, and only falls through to cloud when local is unavailable.

**New default Ollama models.** Dropped `qwen2.5:7b` and `codellama:13b` (not part of the current stack); added `gemma4:e4b` (8B, LOCAL_FAST) and `gemma4:31b` (LOCAL_HEAVY). `gpt-oss:20b` remains for balanced reasoning at Q4.

**Startup warmup.** The router preloads the LOCAL_FAST model on boot with a tiny prompt so the first real request doesn't pay the 3-8s cold-start tax. Set `SMART_ROUTER_WARMUP=0` to disable.

**Consultant-oriented keyword patterns.** Added triggers for realistic knowledge-worker phrasing: *minutes of*, *meeting notes*, *procès verbal*, *one-pager*, *readout*, *debrief*, *board pack*, *steering committee*, *comité de pilotage*, *KPI report*, *status report*, *rewrite*, *rephrase*, *proofread*, *subject line*, *tabulate*, *bullet points*.

**Version banner.** Startup log now announces `Smart Router v2.0.0` and the active policy.

See [CHANGELOG.md](CHANGELOG.md) for the full list.

## v2.1.0 — MCP companion bridge added

The repo now ships a second artifact in [`mcp-bridge/`](mcp-bridge/): a Node.js
MCP server that exposes seven task-specific local-Ollama tools to Claude Code
and other MCP clients. Where the Smart Router is a *proxy* that makes routing
decisions on its own, the MCP bridge is the *dual*: it lets Claude decide when
to delegate a subtask to a local model.

Seven tools: `ollama_summarize`, `ollama_translate`, `ollama_extract`,
`ollama_format`, `ollama_rewrite`, `ollama_proofread`, `ollama_generate`.
Each points at the right model (`gemma4:e4b` for fast transformation,
`gpt-oss:20b` for reasoning and structured extraction).

Usage logging writes JSONL to `~/.claude/logs/ollama-bridge.log`; the review
script at [`tools/ollama-bridge-review.py`](tools/ollama-bridge-review.py)
aggregates it into calls-per-tool, p50/p95 latency, and a rough "avoided cost
vs Sonnet" estimate.

Install and wiring instructions in [`mcp-bridge/README.md`](mcp-bridge/README.md).


```
┌──────────────┐     ┌─────────────────┐     ┌──────────────────────┐
│  Your Tools  │────▶│  Smart Router   │────▶│  Ollama (free/local) │
│  Claude Code │     │  localhost:8100  │     │  Kimi (cloud cheap)  │
│  Scripts     │     │                 │     │  Claude Haiku/Sonnet │
│  Agents      │     │  Classifies     │     │  Claude Opus         │
└──────────────┘     │  Routes         │     └──────────────────────┘
                     │  Tracks cost    │
                     └─────────────────┘
```

## The Problem

You're paying Claude Opus prices for tasks that a local 7B model handles fine. Translation, reformatting, simple Q&A, first drafts — none of these need a $75/million-token model. But switching models manually is tedious, so everything goes to the expensive one.

## The Solution

One OpenAI-compatible endpoint. Drop it in as your `base_url`. The router:

1. **Classifies** each prompt into one of 14 task categories
2. **Selects** the cheapest capable model from your registered backends
3. **Falls back** up the chain if the selected model is unavailable
4. **Tracks** every request: category, model used, tokens, cost, latency
5. **Shows savings** vs. the hypothetical "send everything to Sonnet" baseline

## Routing Table

| Task Category | Default Route | Why |
|---|---|---|
| Formatting, extraction, simple Q&A | Ollama local (free) | Commodity work |
| Translation, summaries, first drafts | Ollama local (Kimi fallback) | Good enough quality, free first |
| Simple code | Ollama gpt-oss / Haiku | Local reasons decently at 20B |
| Complex code, polished writing, analysis | Claude Haiku / Sonnet | Quality matters |
| Strategy, board-level reasoning | Claude Opus | Worth the cost |
| Vision (image analysis) | Claude Haiku+ | Requires multimodal |

Every route has a fallback chain. If your preferred model is down, the next one in line picks it up automatically.

## Quick Start

### Prerequisites

- Python 3.11+
- [Ollama](https://ollama.ai) installed with at least one model pulled
- Anthropic API key (for Claude routing)

### Install

```bash
git clone https://github.com/YOUR_USERNAME/smart-router.git
cd smart-router
pip install -r requirements.txt
```

### Configure

Set your API key:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

(Optional) If using Kimi/OpenClaw, set `OPENAI_API_KEY` as well.

### Run

```bash
python smart_router.py
```

The router starts on port 8100. Open the dashboard at `http://localhost:8100/dashboard`.

### Use

Point any tool that speaks OpenAI-compatible API at the router:

```python
import openai

client = openai.OpenAI(
    base_url="http://localhost:8100/v1",
    api_key="not-needed",  # router handles auth per-backend
)

response = client.chat.completions.create(
    model="auto",  # ignored — router decides
    messages=[{"role": "user", "content": "Translate this to French: Hello world"}],
)

# Response includes routing metadata in _routing field
print(response.choices[0].message.content)
```

Or use the CLI:

```bash
# Test classification without executing
python cli.py classify "design a microservice architecture"
#   Category:    code_complex
#   Confidence:  85%
#   Model:       Claude Sonnet 4.6
#   Tier:        cloud_mid

# Send a request
python cli.py ask "what is ROCE"

# Force a specific model when you know better
python cli.py ask "rewrite my board presentation" --force-model claude-opus

# Check your savings
python cli.py savings
#   Actual cost:          $0.012400
#   If all Sonnet:        $0.089200
#   Saved:                $0.076800 (86.1%)
```

## API Reference

### `POST /v1/chat/completions`

OpenAI-compatible chat endpoint with automatic routing.

**Extra fields** (beyond OpenAI spec):

| Field | Type | Description |
|---|---|---|
| `force_model` | string \| null | Override model selection (e.g., `"claude-opus"`) |
| `force_category` | string \| null | Override task classification (e.g., `"strategy"`) |
| `require_vision` | bool | Only route to models with vision capability |
| `require_tools` | bool | Only route to models with tool/function calling |

**Response** includes an `_routing` object:

```json
{
  "_routing": {
    "task_category": "translation",
    "confidence": 0.85,
    "model_name": "Kimi K2.5 (Cloud)",
    "model_tier": "cloud_cheap",
    "cost_usd": 0.000003,
    "forced": false
  }
}
```

### `POST /v1/classify`

Dry-run classification. Returns routing decision without executing.

```bash
curl -X POST http://localhost:8100/v1/classify \
  -H "Content-Type: application/json" \
  -d '{"prompt": "summarize this quarterly report"}'
```

### `GET /v1/models`

List all registered models, their tiers, costs, and capabilities.

### `GET /v1/metrics?last_n=50`

Recent routing metrics with aggregations by tier and category.

### `GET /v1/metrics/savings`

Cost comparison: actual spend vs. hypothetical all-Sonnet baseline.

### `POST /v1/models/{model_key}/toggle`

Enable or disable a model at runtime.

### `GET /dashboard`

Live metrics dashboard (HTML). Auto-refreshes every 10 seconds.

## Task Categories

The classifier recognizes 14 categories:

| Category | Examples |
|---|---|
| `formatting` | "reformat this JSON", "prettify this code" |
| `translation` | "translate to French", "traduire en anglais" |
| `extraction` | "extract all emails from this text" |
| `summarization` | "summarize this article", "give me key points" |
| `simple_qa` | "what is EBITDA", "who founded Apple" |
| `code_simple` | "write a regex for email validation" |
| `code_complex` | "design a database schema for e-commerce" |
| `writing_draft` | "brainstorm ideas for a blog post" |
| `writing_final` | "polish this executive summary" |
| `analysis` | "compare AWS vs Azure for this workload" |
| `strategy` | "develop a 3-year transformation roadmap" |
| `research` | "deep dive into Islamic finance regulations" |
| `conversation` | General chat, discussion |
| `vision` | "describe this image", "OCR this screenshot" |

Classification uses regex pattern matching plus heuristics (prompt length, code indicators). Confidence scores indicate how certain the classifier is. Low-confidence prompts default to `conversation`.

## Model Configuration

Models are defined in `DEFAULT_MODELS` in `smart_router.py`. Each model specifies:

```python
ModelConfig(
    name="Display Name",
    tier=ModelTier.LOCAL_FAST,         # Determines cost priority
    endpoint="http://localhost:11434/api/chat",  # API endpoint
    model_id="qwen2.5:7b",            # Model identifier for the API
    cost_per_1k_input=0.0,            # USD per 1K input tokens
    cost_per_1k_output=0.0,           # USD per 1K output tokens
    max_context=32768,                 # Maximum context window
    supports_tools=False,              # Function/tool calling
    supports_vision=False,             # Image input
    active=True,                       # Can be toggled at runtime
)
```

### Adding Your Own Models

Add entries to `DEFAULT_MODELS` and update `CATEGORY_ROUTING` to include them in the preference chains. The router supports three adapter types:

- **Ollama** — detected by `localhost:11434` in the endpoint
- **Anthropic** — detected by `anthropic.com` in the endpoint
- **OpenAI-compatible** — everything else (Kimi, OpenRouter, local vLLM, etc.)

## macOS Auto-Start

A LaunchAgent plist is included for persistent background operation:

```bash
chmod +x install.sh
./install.sh
```

This installs the router as `net.globalapex.smart-router`, auto-starting at login and restarting on crash.

To stop: `launchctl bootout gui/$(id -u)/net.globalapex.smart-router`

To start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/net.globalapex.smart-router.plist`

## Metrics Storage

All routing decisions are logged to `~/.smart-router/metrics.jsonl` as newline-delimited JSON. Each record contains:

```json
{
  "timestamp": "2026-04-07T10:30:00+00:00",
  "task_category": "translation",
  "confidence": 0.85,
  "model_selected": "Kimi K2.5 (Cloud)",
  "model_tier": "cloud_cheap",
  "input_tokens": 150,
  "output_tokens": 200,
  "cost_usd": 0.000550,
  "duration_ms": 1200,
  "prompt_hash": "a1b2c3d4e5f6",
  "forced": false
}
```

Prompts are never stored — only a SHA-256 hash prefix for deduplication analysis.

## Architecture

```
smart_router.py          # Main application (FastAPI)
├── Model Registry       # ModelConfig definitions + tiers
├── Task Classifier      # Regex + heuristic scoring
├── Model Selector       # Tier-based preference chains
├── Adapters             # Ollama, Anthropic, OpenAI-compat
├── Metrics Logger       # JSONL append-only log
├── Dashboard            # Embedded HTML/JS dashboard
└── API Routes           # OpenAI-compat + management endpoints

cli.py                   # Command-line interface
install.sh               # macOS deployment script
net.globalapex.smart-router.plist  # LaunchAgent for auto-start
```

## Limitations

- Classification is regex-based, not LLM-powered. Works well for clear-cut tasks, less so for ambiguous prompts. Override with `force_category` when needed.
- No streaming support yet. All responses are buffered.
- Single-process. Fine for personal use, not designed for team-scale deployment.
- No authentication on the proxy itself. Bind to `127.0.0.1` if security matters.

## Contributing

PRs welcome. Priority areas:

1. **Better classification** — ML-based classifier using embeddings
2. **Streaming support** — SSE passthrough for all adapters
3. **More adapters** — Google Gemini, Groq, Together AI, local vLLM
4. **Cost alerts** — Notification when daily/weekly spend crosses a threshold
5. **Prompt caching** — Deduplicate identical prompts within a time window

## License

MIT. See [LICENSE](LICENSE).

---

Built by [Dr. Mubashir](https://globalapex.net) — because paying premium prices for commodity tasks is a governance failure, not a technical one.
