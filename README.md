# pax-setup

My Pax setup, shared between my Linux desktop and my MacBook.

## What's here

- `plugins/`: drop-in Pax plugins. `subagent` is the only delegation tool; `autonomous_loop` continues a stopped autonomous loop (`/loop [status|on|off]`, settings in `/plugins configure autonomous_loop`).
- `skills/`: personal skills.
- `agents/`: the `reviewer` role the pre-push review gate runs.
- `tests/`: unittest tests for the plugins.
- `AGENTS.md`: global instructions. Pax reads them from `~/.agents/AGENTS.md`.
- `run-instructions.md`: text of the `run.instructions` setting.
- `setup.sh`: copies the files into place without Pax.
- `apply_config.py`: writes the settings, models, and coder plugin into `config.db`.
- `SETUP.md`: prompt for Pax to run the setup itself.

## Setup on a new machine

Pax must be installed and started once, so it creates its config folder.

1. Clone this repo and start Pax in the repo folder.

2. Ask Pax to apply the setup: paste the contents of `SETUP.md` into the prompt. Pax copies the files and runs `apply_config.py`. It then tells you the manual steps.

Or run the copying and config steps by hand:

```bash
./setup.sh
interp="$(sed -n '1s/^#!//p' "$(command -v pax)")"
"$interp" apply_config.py
```

3. Manual steps, in a new Pax session:
   - Restart Pax so the new settings apply.
   - Run `/login` to sign in to `openai-codex`.
   - Set `DEEPSEEK_API_KEY` in your shell environment, or add it with `/keys`.

## Tests

Run the plugin tests from the repo root with Pax's interpreter:

```bash
interp="$(sed -n '1s/^#!//p' "$(command -v pax)")"
"$interp" -m unittest discover -s tests
```

## Not in this repo

Local Pax state stays out on purpose: `config.db`, credentials, sessions, input history, logs.
