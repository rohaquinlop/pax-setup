"""Apply the repo's Pax settings to this machine's ~/.config/pydantic-ai-pax/config.db."""

from pathlib import Path

from pydantic_ai_pax.config import PluginSettings
from pydantic_ai_pax.config.settings_store import SettingsStore

repo = Path(__file__).resolve().parent


def main() -> None:
    store = SettingsStore()
    store.set('model', 'deepseek:deepseek-flash')
    store.set('run.permissions', 'full')
    store.set('repo_context.global_file_paths', ['~/.agents/AGENTS.md'])
    store.set('run.instructions', (repo / 'run-instructions.md').read_text())
    store.add_model(name='openai-codex:gpt-6-astra')
    store.save_model_settings('deepseek:deepseek-flash', {'api_key': 'DEEPSEEK_API_KEY'})
    store.save_plugin(
        PluginSettings(
            id='coder',
            factory='pydantic_ai_pax.builtin_plugins.coder',
            enabled=True,
            settings={
                'unrestricted_filesystem': True,
                'repo_context': False,
                'sub_agents': True,
                'agent_folders': [],
                'skill_folders': [
                    '~/.pi/agent/skills',
                    '~/.agents/skills',
                    '.agents/skills',
                    '.claude/skills',
                ],
            },
        )
    )


if __name__ == '__main__':
    main()
