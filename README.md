# pax-setup

My Pax setup, shared between my Linux desktop and my MacBook.

## What's here

- `plugins/`: drop-in Pax plugins.
- `skills/`: personal skills.
- `AGENTS.md`: global instructions. Pax reads them from `~/.agents/AGENTS.md`.
- `run-instructions.md`: text of the `run.instructions` setting.

## Setup on a new machine

Pax must be installed and started once, so it creates its config folder.

1. Clone this repo.

2. Copy the files:

```bash
mkdir -p ~/.config/pydantic-ai-pax/plugins ~/.agents ~/.pi/agent/skills
cp plugins/*.py ~/.config/pydantic-ai-pax/plugins/
cp AGENTS.md ~/.agents/AGENTS.md
cp -r skills/* ~/.pi/agent/skills/
```

3. Start Pax and set these inside it:

```text
/set repo_context.global_file_paths '["~/.agents/AGENTS.md"]'
/set run.permissions full
```

4. Run `/system-prompt`, select **Your instructions**, and paste the contents of `run-instructions.md`.

5. Run `/plugins configure coder`. Set `skill_folders` to include `~/.pi/agent/skills` and `~/.agents/skills`. Turn on unrestricted filesystem and sub-agents.

6. Add the saved models in `/model`:

- `openai-codex:gpt-6-astra`
- `deepseek:deepseek-flash`, with setting `{"api_key": "DEEPSEEK_API_KEY"}`

7. Sign in with `/login`. Add saved keys with `/keys`.

## Not in this repo

Local Pax state stays out on purpose: `config.db`, credentials, sessions, input history, logs.
