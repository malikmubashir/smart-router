# Changelog

All notable changes to Smart Router Proxy are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [2.3.0] - 2026-07-12

### Added
- Concept-based routing (v4). When no keyword fast-path matches, the router
  asks the local model to classify the request as STRATEGIC or MECHANICAL
  (sentence/concept level, not word matching). STRATEGIC -> passthrough to
  Claude; MECHANICAL -> local execution. Classifier runs on the same tier
  model that would execute the task, so no model-swap thrash on unified memory.
- `classifier:` config block (enabled, timeout).

### Changed
- ROUTING-POLICY.md: CEO delegation model. The frontier model (Fable 5 /
  Opus 4.8) analyses, delegates by default, and reviews; it executes personally
  only judgment-level subtasks or after a failed delegation. Keyword lists are
  now fast-paths only; semantic classification is the general case.
- `classify()` is now async.

## [2.2.0] - 2026-07-12

### Added
- `ROUTING-POLICY.md`: two-gate delegation policy. Gate 1: the frontier model
  (Claude Fable 5 / Opus 4.8) analyses every prompt and splits strategic/design
  work (kept) from mechanical heavy lifting (delegated). Gate 2: the router
  enforces via expanded keyword rules.
- `deploy/`: snapshot of the live deployment (router.py + config.yaml) as
  actually running, distinct from the generic library at repo root.
- Routing rules v3: claude_only list extended with strategy/design/governance
  terms (strategy, roadmap, architecture, system design, business case, board,
  compliance, security review, ...); ollama list extended with code heavy
  lifting (boilerplate, scaffold, unit test, regex, sql draft, api stub, ...).

### Changed
- Main local model: gpt-oss:20b -> glm-flash-16k (GLM-4.7-Flash q4_K_M, num_ctx
  pinned to 16K for 24GB Apple Silicon). gpt-oss:20b demoted to fallback;
  dead cloud fallback (kimi-k2.5:cloud) removed.
- `call_ollama` now uses Ollama's native `/api/chat` with `think: false` and
  adapts the response to OpenAI shape. Fixes runner crashes on Ollama 0.31.x
  caused by runaway thinking chains, and removes thinking-token waste.
- Ollama timeout 120s -> 240s to absorb cold model loads.

### Removed
- The seven task-specific ollama_* MCP tools referenced in 2.1.0 docs are not
  part of the live deployment; the single `generate` tool is canonical.

## [2.1.0] - 2026-04-22

### Added
- **MCP companion bridge** at `mcp-bridge/`. Node.js MCP server exposing seven task-specific local-Ollama tools to Claude Code and other MCP clients:
  - `ollama_summarize` (gpt-oss:20b) for meeting notes, transcripts, long docs
  - `ollama_translate` (gemma4:e4b) for EN/FR/UR/AR/DE/ES/IT
  - `ollama_extract` (gpt-oss:20b) for structured JSON extraction
  - `ollama_format` (gemma4:e4b) for markdown/table/bullets reformatting
  - `ollama_rewrite` (gemma4:e4b) for shortening, expanding, register changes
  - `ollama_proofread` (gemma4:e4b) for grammar and spelling (EN/FR)
  - `ollama_generate` for freeform fallback (fast or heavy tier)
- **JSONL usage logging** in the MCP bridge. Every tool call writes one line to `~/.claude/logs/ollama-bridge.log` with tool, model, duration, input/output char counts, status. Path override via `OLLAMA_BRIDGE_LOG`.
- **Review script** at `tools/ollama-bridge-review.py`. Aggregates the log into calls per tool, p50/p95 latency, input/output volume, and avoided-cost estimate vs Claude Sonnet baseline.
- Env overrides for the MCP bridge: `OLLAMA_URL`, `OLLAMA_FAST_MODEL`, `OLLAMA_HEAVY_MODEL`.

### Why a second artifact
The Smart Router (proxy at `smart_router.py`) decides routing itself and presents one OpenAI-compatible endpoint. The MCP bridge is the dual: Claude decides when to call each tool. Both approaches are legitimate, they solve different problems. The router is better when you don't want the orchestrating model to know about local inference. The MCP bridge is better when you trust the orchestrator to delegate precisely.

### Backward compatibility
- MCP bridge accepts the v1 tool name `generate` and routes to the fast model. No existing caller needs to change.
- Smart Router behavior unchanged from v2.0.0.

## [2.0.0] - 2026-04-22

### Changed
- **Local-first routing.** `CATEGORY_ROUTING` now prefers Ollama before Kimi for `TRANSLATION`, `SUMMARIZATION`, `SIMPLE_QA`, `CONVERSATION`, `WRITING_DRAFT`. Kimi is fallback, not primary.
- **Default Ollama lineup.** Replaced `qwen2.5:7b` (`ollama-qwen`) and `codellama:13b` (`ollama-codellama`) with `gemma4:e4b` (`ollama-gemma-small`, LOCAL_FAST) and `gemma4:31b` (`ollama-gemma-large`, LOCAL_HEAVY). `gpt-oss:20b` kept unchanged.
- **Version banner.** Startup log announces `Smart Router v2.0.0` and active policy. FastAPI app version bumped to `2.0.0`.
- **CODE_SIMPLE route.** Now routes to `ollama-gpt-oss` first, `ollama-gemma-large` second, Claude Haiku as last resort. CodeLlama is gone.

### Added
- **Startup warmup.** `@app.on_event("startup")` preloads `ollama-gemma-small` with a 4-token prompt so the first request doesn't pay cold-start latency. Disable with `SMART_ROUTER_WARMUP=0`.
- **Consultant keyword patterns.** Added triggers across categories:
  - `FORMATTING`: tabulate, bullet points, to table
  - `SUMMARIZATION`: minutes of, meeting notes, procès verbal, compte rendu, one-pager, readout, debrief, recap, tl;dr
  - `WRITING_DRAFT`: rewrite, rephrase, reword, proofread, shorten, expand, subject line, headline
  - `WRITING_FINAL`: board pack, steering committee, comité de pilotage, copil, KPI report, status report, monthly report, quarterly report

### Removed
- `ollama-qwen` (`qwen2.5:7b`) and `ollama-codellama` (`codellama:13b`) from `DEFAULT_MODELS`. Install them back manually if you need them — they're no longer part of the default stack.

### Migration notes
- If you pinned `force_model: "ollama-qwen"` or `"ollama-codellama"` anywhere, update those calls to `"ollama-gemma-small"` or `"ollama-gpt-oss"`.
- If you rely on Kimi handling summaries/translations first (for latency or quality reasons), flip the lists back in `CATEGORY_ROUTING`. The new default is "free-first, good enough for consultant-shaped transformation work."
- Warmup adds ~1s to boot. Use `SMART_ROUTER_WARMUP=0` in CI or tight restart loops.

## [1.0.0] - Initial release

- 14 task categories with pattern-based classifier.
- Tier-based routing: LOCAL_FAST, LOCAL_HEAVY, CLOUD_CHEAP, CLOUD_MID, CLOUD_PREMIUM.
- OpenAI-compatible `/v1/chat/completions` endpoint.
- Savings dashboard vs. "send everything to Sonnet" baseline.
- macOS LaunchAgent install via `install.sh`.
