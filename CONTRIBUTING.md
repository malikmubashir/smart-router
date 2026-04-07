# Contributing to Smart Router

Thanks for your interest. Here's how to contribute effectively.

## Development Setup

```bash
git clone https://github.com/YOUR_USERNAME/smart-router.git
cd smart-router
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

## Running Tests

```bash
pytest tests/ -v
```

## Code Style

- Python 3.11+ with type hints everywhere
- No classes where a function will do
- No abstraction without a second use case
- Comments explain *why*, not *what*

## Pull Request Process

1. Fork and create a feature branch
2. Write tests for new functionality
3. Ensure all existing tests pass
4. Update README if you add user-facing features
5. One PR per concern — don't bundle unrelated changes

## Priority Areas

These are the most impactful contributions right now:

### ML-Based Classifier
Replace or augment the regex classifier with an embedding-based approach. Use a small local model (sentence-transformers) to classify prompts against labeled examples. Must remain fast (<50ms per classification).

### Streaming Support
Add SSE passthrough for all three adapters (Ollama, Anthropic, OpenAI-compat). The current buffered approach adds latency on long responses.

### Additional Adapters
- Google Gemini API
- Groq Cloud
- Together AI
- Local vLLM / TGI endpoints

Each adapter should follow the existing pattern: async function, returns `{content, model, input_tokens, output_tokens, duration_ms}`.

### Cost Alerts
Configurable thresholds (daily, weekly, monthly) with notification hooks (stdout, webhook, email).

### Prompt Caching
Deduplicate identical or near-identical prompts within a configurable time window. Hash-based for exact matches, optional embedding similarity for fuzzy matches.

## What Not to Submit

- UI redesigns of the dashboard (it's intentionally minimal)
- Framework migrations (FastAPI stays)
- "Improvements" that add dependencies without clear value
- AI-generated PRs with no testing

## Questions?

Open an issue. Keep it specific.
