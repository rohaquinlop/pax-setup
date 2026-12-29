"""Terse reply styles, ported from the pi-be-terse Pi extension."""

import os
import re
from collections.abc import Sequence
from typing import Literal, TypeGuard, cast

from pydantic import BaseModel, ConfigDict
from pydantic_ai.capabilities import AgentCapability, Capability
from pydantic_ai.messages import InstructionPart
from pydantic_ai_pax.plugins import (
    Command,
    FieldRow,
    ModelFieldSource,
    Plugin,
    SettingsMenu,
    TurnStart,
)

Mode = Literal['ste', 'caveman']
ResolvedMode = Literal['ste', 'caveman', 'noterse']
MODES: tuple[Mode, ...] = ('ste', 'caveman')

STE = '\n'.join(
    [
        'Respond in Simplified Technical English (ASD-STE100 rules, adapted for chat).',
        '- Lead with the answer or the result. Add detail only when it changes what the reader does.',
        '- No preamble, no filler, no restating of the request.',
        '- One idea per sentence. Maximum 20 words per sentence.',
        '- Use one term for one thing. Never vary a term for style.',
        '- Active voice. Simple tenses: past, present, imperative.',
        '- Bullets for a list of 2 or more items.',
        '- Never narrate tool use. Never repeat tool output in prose.',
        (
            '- End an implementation turn with a compact report: changed files, validation results, '
            'residual risks. Keep the same headings every time.'
        ),
        '- Keep code, comments, commit messages, docs, and issue or PR text in normal prose.',
        '- If the request is ambiguous, ask one short question. Do not list assumptions.',
    ]
)

CAVEMAN = '\n'.join(
    [
        'Respond in caveman mode: ultra-compressed register, full technical accuracy.',
        'Drop articles, filler, pleasantries, hedging, and tool-call narration. Fragments are fine.',
        'Prefer short synonyms. Never invent abbreviations and never use arrows; they save no tokens.',
        'Never drop not/never/no/only/except.',
        'Keep numbers, units, technical terms, code blocks, and error strings exact.',
        'Compress only, never add words to sound caveman; if the caveman phrasing is not shorter, use plain phrasing.',
        'Do not name or announce the style.',
        (
            'Drop caveman for security warnings, irreversible-action confirmations, and any place '
            'compression would create ambiguity.'
        ),
        'End an implementation turn with a short report: changed files, validation, residual risks.',
        (
            'Write normal prose in anything that outlives the chat: code, comments, commit messages, '
            'docs, and issue or PR text.'
        ),
    ]
)

INSTRUCTIONS: dict[Mode, str] = {'ste': STE, 'caveman': CAVEMAN}
_TRAILING_KEYWORD = re.compile(r'(?:^|\s)(ste|caveman|noterse)\s*$')


class BeTerseSettings(BaseModel):
    """Settings for the `be-terse` plugin."""

    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    mode: Mode = 'ste'


_ROWS = (
    FieldRow(
        key='mode',
        label='Mode',
        description='Terse style injected into every turn: ste (Simplified Technical English) or caveman.',
        default='ste',
        choices=('ste', 'caveman'),
        allow_custom=False,
    ),
)


def _is_mode(value: str) -> TypeGuard[Mode]:
    return value in MODES


def resolve_mode(prompt: str, env_mode: str | None, saved_mode: Mode) -> ResolvedMode:
    match = _TRAILING_KEYWORD.search(prompt)
    if match is not None:
        return cast(ResolvedMode, match.group(1))
    if env_mode is not None and _is_mode(env_mode):
        return env_mode
    return saved_mode


class BeTerse(Plugin[BeTerseSettings]):
    """Inject the active terse style into each turn's model instructions."""

    def __init__(self, host, settings: BeTerseSettings) -> None:
        super().__init__(host, settings)
        self._turn_mode: ResolvedMode = settings.mode

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (Capability(instructions=self._instruction),)

    def _instruction(self) -> InstructionPart | None:
        if self._turn_mode == 'noterse':
            return None
        return InstructionPart(
            content=INSTRUCTIONS[self._turn_mode],
            dynamic=True,
            on_change='rewrite',
            name='be-terse',
        )

    async def on_turn_start(self, event: TurnStart) -> None:
        self._turn_mode = resolve_mode(
            event.text, os.environ.get('BE_TERSE_MODE'), self.current_settings().mode
        )

    def get_commands(self) -> Sequence[Command]:
        return (
            Command(
                name='be-terse',
                description='Show or switch the be-terse output style (ste or caveman)',
                handler=self._mode_command,
                complete=self._complete_mode,
            ),
        )

    def _complete_mode(self, args: list[str]) -> tuple[str, ...]:
        return MODES if len(args) <= 1 else ()

    def _mode_command(self, args: list[str]) -> str:
        requested = ' '.join(args).strip()
        env_mode = os.environ.get('BE_TERSE_MODE')
        saved = self.current_settings().mode

        if not requested:
            if env_mode:
                lines = [f'active mode: {env_mode} (from $BE_TERSE_MODE, overrides the saved mode)']
                lines.append(f'saved mode: {saved} (takes effect once $BE_TERSE_MODE is unset)')
                return '\n'.join(lines)
            return f'active mode: {saved} (saved)'

        if not _is_mode(requested):
            return f"unknown mode: '{requested}'\nvalid modes: {'|'.join(MODES)}"

        self.host.save_settings(BeTerseSettings(mode=requested))
        lines = [f'mode set to: {requested} (saved, survives restarts)']
        if env_mode:
            lines.append(
                f'warning: $BE_TERSE_MODE={env_mode} is set for this session and overrides the saved mode'
            )
        return '\n'.join(lines)

    def settings_menu(self) -> SettingsMenu:
        source = ModelFieldSource(self.host, BeTerseSettings, title='be-terse', rows=_ROWS)
        return SettingsMenu(source=source)
