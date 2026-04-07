#!/bin/bash
# Smart Router — Mac Installation
# Run: chmod +x install.sh && ./install.sh

set -euo pipefail

ROUTER_DIR="$HOME/smart-router"
LAUNCH_AGENTS="$HOME/Library/LaunchAgents"
PLIST_NAME="net.globalapex.smart-router"
CONFIG_DIR="$HOME/.smart-router"

echo "═══════════════════════════════════════════"
echo "  Smart Router — Installation"
echo "═══════════════════════════════════════════"

# 1. Create directories
mkdir -p "$CONFIG_DIR/logs"
echo "✓ Config directory: $CONFIG_DIR"

# 2. Install Python deps
echo "Installing Python dependencies..."
pip3 install --break-system-packages -q fastapi uvicorn httpx pydantic 2>/dev/null || \
pip3 install -q fastapi uvicorn httpx pydantic
echo "✓ Dependencies installed"

# 3. Check Ollama
if command -v ollama &>/dev/null; then
    echo "✓ Ollama found"
    # Check if models exist
    for model in "qwen2.5:7b" "gpt-oss:20b"; do
        if ollama list 2>/dev/null | grep -q "$model"; then
            echo "  ✓ $model available"
        else
            echo "  ⚠ $model not found — pull with: ollama pull $model"
        fi
    done
else
    echo "⚠ Ollama not found — local models won't work"
fi

# 4. Check API key
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
    echo ""
    echo "⚠ ANTHROPIC_API_KEY not set."
    echo "  Add to ~/.zshrc:  export ANTHROPIC_API_KEY='sk-ant-...'"
    echo "  Or edit the plist file before loading."
fi

# 5. Install LaunchAgent
mkdir -p "$LAUNCH_AGENTS"
if [ -f "$ROUTER_DIR/$PLIST_NAME.plist" ]; then
    # Stop if running
    launchctl bootout "gui/$(id -u)/$PLIST_NAME" 2>/dev/null || true
    
    # Update API key in plist if available
    if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
        sed -i '' "s|YOUR_KEY_HERE|$ANTHROPIC_API_KEY|g" "$ROUTER_DIR/$PLIST_NAME.plist"
    fi
    
    cp "$ROUTER_DIR/$PLIST_NAME.plist" "$LAUNCH_AGENTS/"
    launchctl bootstrap "gui/$(id -u)" "$LAUNCH_AGENTS/$PLIST_NAME.plist"
    echo "✓ LaunchAgent installed and started"
else
    echo "⚠ Plist not found at $ROUTER_DIR/$PLIST_NAME.plist"
fi

echo ""
echo "═══════════════════════════════════════════"
echo "  Done. Smart Router running on port 8100"
echo ""
echo "  Dashboard:  http://localhost:8100/dashboard"
echo "  API:        http://localhost:8100/v1/chat/completions"
echo ""
echo "  CLI usage:"
echo "    python3 cli.py classify 'translate this to urdu'"
echo "    python3 cli.py ask 'what is ROCE'"
echo "    python3 cli.py ask 'design a microservice' --force-model claude-sonnet"
echo "    python3 cli.py models"
echo "    python3 cli.py metrics"
echo "    python3 cli.py savings"
echo "═══════════════════════════════════════════"
