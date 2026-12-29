#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
pax_dir="${XDG_CONFIG_HOME:-$HOME/.config}/pydantic-ai-pax"

mkdir -p "$pax_dir/plugins" "$HOME/.agents" "$HOME/.pi/agent/skills"
cp "$repo_dir"/plugins/*.py "$pax_dir/plugins/"
cp "$repo_dir/AGENTS.md" "$HOME/.agents/AGENTS.md"
cp -R "$repo_dir"/skills/. "$HOME/.pi/agent/skills/"

echo "Files copied. Next, inside Pax:"
echo "  /set repo_context.global_file_paths '[\"~/.agents/AGENTS.md\"]'"
echo "  /set run.permissions full"
echo "  /system-prompt  # paste run-instructions.md into Your instructions"
echo "  /plugins configure coder  # add ~/.pi/agent/skills and ~/.agents/skills; enable unrestricted filesystem and sub-agents"
echo "  /model  # add openai-codex:gpt-6-astra and deepseek:deepseek-flash"
echo "  /login and /keys  # sign in and add saved keys on this machine"
