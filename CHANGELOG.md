# Changelog

All notable changes to Smart Router Proxy are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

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
