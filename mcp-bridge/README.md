# ollama-bridge (MCP companion)

An MCP server that lets Claude Code (and other MCP-capable clients) delegate
commodity text-transformation tasks to a local Ollama instance.

Where the main Smart Router (parent directory) is a *proxy* that sits in the
network path and makes routing decisions on its own, this MCP bridge is the
opposite: it exposes local Ollama models as *tools* that Claude itself decides
when to call. Tool selection stays with the orchestrating model.

## What it gives Claude Code

Seven task-specific tools, each pointed at the right local Ollama model:

| Tool              | Model         | Use for                                          |
|-------------------|---------------|--------------------------------------------------|
| `ollama_summarize`| gpt-oss:20b   | Meeting notes, transcripts, long docs            |
| `ollama_translate`| gemma4:e4b    | EN / FR / UR / AR / DE / ES / IT                 |
| `ollama_extract`  | gpt-oss:20b   | Structured JSON (action items, dates, amounts)   |
| `ollama_format`   | gemma4:e4b    | Markdown cleanup, bullets, tables                |
| `ollama_rewrite`  | gemma4:e4b    | Shorten, expand, change register                 |
| `ollama_proofread`| gemma4:e4b    | Grammar, spelling (EN / FR)                      |
| `ollama_generate` | fast or heavy | Freeform fallback                                |

## Requirements

- Node 18+
- Ollama running locally with `gemma4:e4b` and `gpt-oss:20b` pulled
- An MCP-compatible client (Claude Code, Claude Desktop)

## Install

```bash
cd mcp-bridge
npm install
```

## Wire into Claude Code

Edit `~/.claude.json` and add under `mcpServers`:

```json
"ollama-bridge": {
  "command": "/opt/homebrew/bin/node",
  "args": ["/absolute/path/to/smart-router/mcp-bridge/server.js"],
  "type": "stdio"
}
```

Restart Claude Code. Verify with `/mcp` — you should see `ollama-bridge`
connected and seven `mcp__ollama-bridge__ollama_*` tools.

## Tell Claude to use it

Tool descriptions do most of the work, but for reliable delegation add this
to your `~/.claude/CLAUDE.md`:

> When the user asks for summarization, translation, proofreading, reformatting,
> rewriting, or structured extraction from text, prefer the
> `mcp__ollama-bridge__ollama_*` tools first. Fall back to your own reasoning
> only if the local tool returns empty or clearly wrong output, or if the task
> requires judgment (analysis, strategy, complex code, final writing).

## Env overrides

| Variable             | Default                              | Purpose                         |
|----------------------|--------------------------------------|---------------------------------|
| `OLLAMA_URL`         | `http://127.0.0.1:11434/v1`          | Ollama OpenAI-compatible URL    |
| `OLLAMA_FAST_MODEL`  | `gemma4:e4b`                         | Model for fast transformation   |
| `OLLAMA_HEAVY_MODEL` | `gpt-oss:20b`                        | Model for summaries + extraction|
| `OLLAMA_BRIDGE_LOG`  | `~/.claude/logs/ollama-bridge.log`   | JSONL log file for usage review |

## Usage logging

Every tool call writes one JSON line to the log file with: `ts`, `tool`,
`model`, `duration_ms`, `input_chars`, `output_chars`, `status`.

A review script is included at the parent repo root:
`../tools/ollama-bridge-review.py --days 7`. It aggregates calls per tool,
per model, p50/p95 latency, and rough token-cost avoided if the same traffic
had gone to Claude Sonnet.

## Not a drop-in Claude replacement

This bridge does not let you "run Claude Code on Ollama." It lets Claude
delegate specific commodity subtasks. Orchestration, tool-use planning, and
judgment stay with Claude. That is the point.

## Backward compatibility

The v1 tool name `generate` still works — it routes to the fast model with
default temperature 0.7. Existing callers don't need to change.
