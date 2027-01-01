# Pax setup prompt

Paste this prompt into Pax started in this repository. It applies the settings and copies the files. Only sign-in and keys stay manual.

---

Set up Pax on this machine from this repository. Do the steps below with your shell and filesystem tools. Then report what is done and what stays manual.

1. Copy the files into place. Use `${XDG_CONFIG_HOME:-$HOME/.config}` for the Pax config folder:
   - `plugins/*.py` to `$PAX_DIR/plugins/`
   - `AGENTS.md` to `~/.agents/AGENTS.md`
   - `skills/*` to `~/.pi/agent/skills/`
   - `agents/*.md` to `~/.pi/agent/agents/`

2. Run `apply_config.py` with the Python interpreter Pax itself runs on:

   ```bash
   interp="$(sed -n '1s/^#!//p' "$(command -v pax)")"
   "$interp" apply_config.py
   ```

3. Verify with `"$interp" -c "from pydantic_ai_pax.config.settings_store import SettingsStore; s = SettingsStore(); print(s.load().model, s.load().permissions, s.models(), s.model_settings('deepseek:deepseek-flash'))"`.

4. Tell me to do these steps manually in a new Pax session:
   - Run `/login` to sign in to `openai-codex`.
   - Set `DEEPSEEK_API_KEY` in my shell environment, or add it with `/keys`.
   - Restart Pax so the new settings apply.
