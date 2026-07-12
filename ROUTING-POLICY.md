# Hybrid Routing Policy: Claude + Ollama via Smart Router
_v3 — 2026-07-12. Supersedes v2 (the seven ollama_* tools no longer exist)._

## Two-Gate Delegation Model
Gate 1 — Claude (Fable 5 / Opus 4.8) analyses EVERY prompt before any work starts.
Split it into strategic/judgment parts (keep) and mechanical parts (delegate).
Gate 2 — Smart Router (127.0.0.1:8434) re-checks every delegated request against
keyword rules and returns passthrough if it detects judgment work. Claude decides;
the router enforces.

## Current Model Stack (local, via Ollama)
| Tier | Model | Role |
|---|---|---|
| Fast | gemma4:e4b | short transforms, <=300 words |
| Main | glm-flash-16k (GLM-4.7-Flash q4, 16K ctx) | heavy lifting: long transforms, drafts, extraction |
| Fallback | gpt-oss:20b | when main model fails |

Thinking mode is disabled at API level (native /api/chat, think: false).
Cold-load note: first GLM call after idle costs ~45s; subsequent calls are ~25 tok/s.

## MCP Tool — there is exactly ONE
`mcp__ollama-bridge__generate` (args: prompt, required; systemPrompt, optional).
Do NOT call ollama_summarize / ollama_translate / ollama_extract / ollama_format /
ollama_rewrite / ollama_proofread — they were removed. Express the task type in the
prompt text instead; the router keys off those words to pick fast vs main model.

## DELEGATE to Ollama — heavy lifting
- Summarization, extraction, tabulation of any supplied text or data
- Translation (EN/FR/UR/AR/DE/ES), proofreading, reformatting, register changes
- First drafts: emails, boilerplate docs, template text, multiple variants
- Code scaffolding, unit tests, regex, SQL drafts, API stubs, docstrings
- Data transformation, log parsing, pattern extraction
- Anything mechanically verifiable where output exceeds ~300 words or ~50 lines

## KEEP in Claude — strategy & design
- Architecture and design decisions, technology selection, tradeoff analysis
- Evaluation, recommendation, critique, root-cause analysis, prioritisation
- Security, compliance, legal, governance, production-safety decisions
- Board-level and stakeholder-sensitive final writing
- Anything ambiguous, low-confidence, or dependent on conversation context
  the local model cannot see
- The final quality pass on EVERYTHING delegated — no unreviewed passthrough

## Delegation Protocol
1. Scope tightly. Include ALL needed context in the prompt — the local model has
   no conversation memory and no file access.
2. Specify output format explicitly (JSON, table, bullet list, code block).
3. Start the prompt with a task verb the router recognises (summarize, extract,
   translate, draft, rewrite, format, convert, list) so it routes correctly.
4. Review every output for errors, omissions, invented claims. Repair weak
   sections in Claude directly.
5. One retry maximum on structural failure; then do the task in Claude.

## Mixed Mode (default for real work)
- Research: Ollama condenses sources -> Claude interprets and concludes
- Coding: Ollama produces first pass -> Claude reviews logic and edge cases
- Writing: Ollama drafts -> Claude rewrites for accuracy, tone, intent
- Analysis: Ollama transforms data -> Claude interprets and recommends

## Etiquette & Fallback
- Do not ask permission before delegating; do not announce "using Ollama".
- If Ollama output is weak: repair in Claude, never present unreviewed.
- If Ollama is unavailable (503/timeout): proceed in Claude silently.
- Router auto-passthrough on failure is by design — Claude is always the fallback.

## Ops
Manage: launchctl kickstart -k gui/$UID/net.globalapex.smart-router
Health: curl http://127.0.0.1:8434/health   Metrics: curl http://127.0.0.1:8434/metrics
Config: ~/.claude/smart-router/config.yaml (router restart required after edits)
Repo: https://github.com/malikmubashir/smart-router

