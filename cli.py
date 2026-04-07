#!/usr/bin/env python3
"""
Smart Router CLI — Test classification, send requests, view metrics.

Usage:
  python cli.py classify "translate this to French"
  python cli.py ask "summarize this document" --force-model claude-opus
  python cli.py models
  python cli.py metrics
  python cli.py savings
  python cli.py toggle ollama-qwen
"""

import sys
import json
import argparse
import httpx

BASE = "http://localhost:8100"


def classify(prompt: str):
    r = httpx.post(f"{BASE}/v1/classify", json={"prompt": prompt}, timeout=10)
    data = r.json()
    print(f"\n  Category:    {data['category']}")
    print(f"  Confidence:  {data['confidence']:.0%}")
    print(f"  Model:       {data['selected_model']}")
    print(f"  Tier:        {data['model_tier']}")
    print(f"  Chain:       {' → '.join(data['candidate_chain'])}\n")


def ask(prompt: str, force_model=None, force_category=None, temperature=0.7, max_tokens=4096):
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if force_model:
        payload["force_model"] = force_model
    if force_category:
        payload["force_category"] = force_category

    r = httpx.post(f"{BASE}/v1/chat/completions", json=payload, timeout=120)
    data = r.json()

    routing = data.get("_routing", {})
    print(f"\n  [Routed] {routing.get('task_category')} → {routing.get('model_name')} "
          f"({routing.get('model_tier')}) | conf={routing.get('confidence', 0):.0%} "
          f"| cost=${routing.get('cost_usd', 0):.6f}")
    print(f"  {'─' * 60}")
    print(f"  {data['choices'][0]['message']['content'][:2000]}")
    if len(data['choices'][0]['message']['content']) > 2000:
        print(f"  ... [truncated, {len(data['choices'][0]['message']['content'])} chars total]")
    print()


def models():
    r = httpx.get(f"{BASE}/v1/models", timeout=10)
    data = r.json()
    print(f"\n  {'Model':<30} {'Tier':<16} {'Active':<8} {'In $/1k':<10} {'Out $/1k':<10} {'Context':<10}")
    print(f"  {'─' * 84}")
    for m in data["models"]:
        status = "✓" if m["active"] else "✗"
        print(f"  {m['name']:<30} {m['tier']:<16} {status:<8} "
              f"${m['cost_input_1k']:<9.4f} ${m['cost_output_1k']:<9.4f} {m['max_context']:>8,}")
    print()


def metrics():
    r = httpx.get(f"{BASE}/v1/metrics?last_n=200", timeout=10)
    data = r.json()
    print(f"\n  Total requests: {data['total_requests']}")
    print(f"  Total cost:     ${data['total_cost_usd']:.6f}")
    print(f"\n  By tier:")
    for tier, count in sorted(data.get("requests_by_tier", {}).items(), key=lambda x: -x[1]):
        print(f"    {tier:<20} {count}")
    print(f"\n  By category:")
    for cat, count in sorted(data.get("requests_by_category", {}).items(), key=lambda x: -x[1]):
        print(f"    {cat:<20} {count}")
    print()


def savings():
    r = httpx.get(f"{BASE}/v1/metrics/savings", timeout=10)
    data = r.json()
    print(f"\n  Actual cost:          ${data['actual_cost_usd']:.6f}")
    print(f"  If all Sonnet:        ${data['hypothetical_sonnet_cost_usd']:.6f}")
    print(f"  Saved:                ${data['saved_usd']:.6f} ({data['savings_pct']}%)")
    print(f"  Total requests:       {data['total_requests']}")
    print()


def toggle(model_key: str):
    r = httpx.post(f"{BASE}/v1/models/{model_key}/toggle", timeout=10)
    data = r.json()
    status = "enabled" if data["active"] else "disabled"
    print(f"\n  {model_key}: {status}\n")


def main():
    parser = argparse.ArgumentParser(description="Smart Router CLI")
    sub = parser.add_subparsers(dest="command")

    p_classify = sub.add_parser("classify", help="Classify a prompt")
    p_classify.add_argument("prompt", help="Prompt text to classify")

    p_ask = sub.add_parser("ask", help="Send a prompt through the router")
    p_ask.add_argument("prompt", help="Prompt text")
    p_ask.add_argument("--force-model", help="Force a specific model")
    p_ask.add_argument("--force-category", help="Force a task category")
    p_ask.add_argument("--temperature", type=float, default=0.7)
    p_ask.add_argument("--max-tokens", type=int, default=4096)

    sub.add_parser("models", help="List registered models")
    sub.add_parser("metrics", help="Show routing metrics")
    sub.add_parser("savings", help="Show cost savings vs all-Sonnet")

    p_toggle = sub.add_parser("toggle", help="Enable/disable a model")
    p_toggle.add_argument("model_key", help="Model key to toggle")

    args = parser.parse_args()

    if args.command == "classify":
        classify(args.prompt)
    elif args.command == "ask":
        ask(args.prompt, args.force_model, args.force_category, args.temperature, args.max_tokens)
    elif args.command == "models":
        models()
    elif args.command == "metrics":
        metrics()
    elif args.command == "savings":
        savings()
    elif args.command == "toggle":
        toggle(args.model_key)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
