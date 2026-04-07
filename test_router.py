"""
Tests for Smart Router — classifier, model selection, and API endpoints.
Run: pytest tests/ -v
"""

import pytest
from smart_router import (
    classify_task,
    select_model,
    compute_cost,
    TaskCategory,
    ModelTier,
    DEFAULT_MODELS,
    CATEGORY_ROUTING,
)


# ─── Classifier Tests ───────────────────────────────────────────────────────

class TestClassifier:

    def test_translation_french(self):
        cat, conf = classify_task("Translate this paragraph to French")
        assert cat == TaskCategory.TRANSLATION
        assert conf > 0.3

    def test_translation_urdu(self):
        cat, conf = classify_task("traduire ce texte en anglais")
        assert cat == TaskCategory.TRANSLATION

    def test_formatting(self):
        cat, conf = classify_task("reformat this JSON and indent properly")
        assert cat == TaskCategory.FORMATTING

    def test_summarization(self):
        cat, conf = classify_task("summarize the key points of this article")
        assert cat == TaskCategory.SUMMARIZATION

    def test_simple_qa(self):
        cat, conf = classify_task("what is EBITDA")
        assert cat == TaskCategory.SIMPLE_QA

    def test_code_simple(self):
        cat, conf = classify_task("write a function to validate email addresses")
        assert cat == TaskCategory.CODE_SIMPLE

    def test_code_complex_architecture(self):
        cat, conf = classify_task("architect a microservice system with event sourcing and CQRS pattern")
        assert cat == TaskCategory.CODE_COMPLEX

    def test_code_complex_with_codeblock(self):
        prompt = """Fix this race condition in my code:
```python
def process():
    import threading
    counter = 0
    def increment():
        nonlocal counter
        for _ in range(1000):
            counter += 1
```"""
        cat, conf = classify_task(prompt)
        assert cat in (TaskCategory.CODE_COMPLEX, TaskCategory.CODE_SIMPLE)

    def test_writing_draft(self):
        cat, conf = classify_task("brainstorm some ideas for a blog post about AI governance")
        assert cat == TaskCategory.WRITING_DRAFT

    def test_writing_final(self):
        cat, conf = classify_task("polish this executive summary for board presentation")
        assert cat == TaskCategory.WRITING_FINAL

    def test_strategy(self):
        cat, conf = classify_task("develop a 3-year digital transformation roadmap for the organization")
        assert cat == TaskCategory.STRATEGY

    def test_analysis(self):
        cat, conf = classify_task("compare and benchmark these two cloud providers on cost and performance")
        assert cat == TaskCategory.ANALYSIS

    def test_vision(self):
        cat, conf = classify_task("describe this image and extract any text from the screenshot")
        assert cat == TaskCategory.VISION

    def test_short_prompt_defaults_to_conversation(self):
        cat, conf = classify_task("hey")
        assert cat == TaskCategory.CONVERSATION

    def test_empty_prompt(self):
        cat, conf = classify_task("")
        assert cat == TaskCategory.CONVERSATION

    def test_confidence_is_bounded(self):
        for prompt in [
            "translate this",
            "summarize the report",
            "design a database schema for multi-tenant SaaS",
            "hello",
        ]:
            _, conf = classify_task(prompt)
            assert 0.0 <= conf <= 1.0


# ─── Model Selection Tests ──────────────────────────────────────────────────

class TestModelSelection:

    def test_formatting_routes_to_local(self):
        model = select_model(TaskCategory.FORMATTING)
        assert model.tier in (ModelTier.LOCAL_FAST, ModelTier.LOCAL_HEAVY)

    def test_strategy_routes_to_premium(self):
        model = select_model(TaskCategory.STRATEGY)
        assert model.tier == ModelTier.CLOUD_PREMIUM

    def test_vision_requires_vision_capable(self):
        model = select_model(TaskCategory.VISION, require_vision=True)
        assert model.supports_vision is True

    def test_force_model_override(self):
        model = select_model(TaskCategory.FORMATTING, force_model="claude-opus")
        assert model.model_id == "claude-opus-4-6"

    def test_force_model_invalid_falls_through(self):
        model = select_model(TaskCategory.FORMATTING, force_model="nonexistent-model")
        assert model is not None  # Should fall through to default

    def test_every_category_has_routing(self):
        for cat in TaskCategory:
            assert cat in CATEGORY_ROUTING, f"Missing routing for {cat}"

    def test_all_routing_targets_exist(self):
        for cat, models in CATEGORY_ROUTING.items():
            for model_key in models:
                assert model_key in DEFAULT_MODELS, f"Unknown model {model_key} in {cat} routing"


# ─── Cost Calculation Tests ──────────────────────────────────────────────────

class TestCostCalculation:

    def test_local_model_is_free(self):
        model = DEFAULT_MODELS["ollama-qwen"]
        cost = compute_cost(model, 1000, 1000)
        assert cost == 0.0

    def test_claude_opus_cost(self):
        model = DEFAULT_MODELS["claude-opus"]
        cost = compute_cost(model, 1000, 1000)
        expected = (1000 / 1000) * 0.015 + (1000 / 1000) * 0.075
        assert abs(cost - expected) < 0.0001

    def test_zero_tokens_zero_cost(self):
        model = DEFAULT_MODELS["claude-sonnet"]
        cost = compute_cost(model, 0, 0)
        assert cost == 0.0

    def test_cost_scales_linearly(self):
        model = DEFAULT_MODELS["claude-haiku"]
        cost_1k = compute_cost(model, 1000, 1000)
        cost_2k = compute_cost(model, 2000, 2000)
        assert abs(cost_2k - 2 * cost_1k) < 0.0001


# ─── Integration Sanity Checks ──────────────────────────────────────────────

class TestModelRegistry:

    def test_all_models_have_required_fields(self):
        for key, model in DEFAULT_MODELS.items():
            assert model.name, f"{key} missing name"
            assert model.endpoint, f"{key} missing endpoint"
            assert model.model_id, f"{key} missing model_id"
            assert model.max_context > 0, f"{key} invalid max_context"

    def test_tier_ordering_makes_sense(self):
        """Local models should be cheaper than cloud models."""
        for key, model in DEFAULT_MODELS.items():
            if model.tier in (ModelTier.LOCAL_FAST, ModelTier.LOCAL_HEAVY):
                assert model.cost_per_1k_input == 0.0, f"{key} local model should be free"

    def test_premium_is_most_expensive(self):
        opus = DEFAULT_MODELS["claude-opus"]
        for key, model in DEFAULT_MODELS.items():
            if key != "claude-opus":
                assert model.cost_per_1k_output <= opus.cost_per_1k_output, \
                    f"{key} should not be more expensive than Opus"
