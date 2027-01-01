#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
pax_dir="${XDG_CONFIG_HOME:-$HOME/.config}/pydantic-ai-pax"

mkdir -p "$pax_dir/plugins" "$HOME/.agents" "$HOME/.pi/agent/skills" "$HOME/.pi/agent/agents"
cp "$repo_dir"/plugins/*.py "$pax_dir/plugins/"
cp "$repo_dir/AGENTS.md" "$HOME/.agents/AGENTS.md"
cp -R "$repo_dir"/skills/. "$HOME/.pi/agent/skills/"
cp "$repo_dir"/agents/*.md "$HOME/.pi/agent/agents/"

echo "Files copied. Next, run apply_config.py with Pax's Python interpreter:"
echo "  interp=\"\$(sed -n '1s/^#!//p' \"\$(command -v pax)\")\""
echo "  \"\$interp\" \"$repo_dir/apply_config.py\""
