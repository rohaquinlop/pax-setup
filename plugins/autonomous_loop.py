"""Continue an autonomous-delivery loop when the model ends its turn with issues open."""

import asyncio
import json
from collections.abc import Sequence
from contextlib import suppress

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai_pax.plugins import (
    Command,
    FieldRow,
    ModelFieldSource,
    Plugin,
    SettingsMenu,
    TurnEnd,
    TurnStart,
)

SKILL_COMMAND = '/autonomous-delivery'
"""The command line the user types to run the skill; a turn's text is that line, not the rendered skill."""

SKILL_HEADER = '# Skill: autonomous-delivery'
"""The header of the rendered skill, for a grant pasted as text."""

CONTINUATION_PREFIX = 'Autonomous loop: '
"""The start of the guard's own prompt, so it never re-arms the guard."""

SKILL_PATH = '~/.pi/agent/skills/autonomous-delivery/SKILL.md'
"""Where the skill lives, for a continuation whose context has been compacted."""

ISSUE_TIMEOUT = 20.0
"""Seconds the `gh issue list` query may take before the guard gives up for this turn."""


class LoopSettings(BaseModel):
    """Settings for the `autonomous_loop` plugin."""

    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    label: str = 'autonomous'
    """The loop label the skill uses; the guard continues while a labeled issue is open."""
    max_continuations: int = Field(default=2, ge=1, le=2)
    """Stopped-loop continuations per grant: the skill's round cap minus the grant round itself."""


_ROWS = (
    FieldRow(
        key='label',
        label='Loop label',
        description='Issue label the skill uses; the guard continues while one of those issues is open.',
        default='autonomous',
    ),
    FieldRow(
        key='max_continuations',
        label='Max continuations',
        description='How many times one autonomy grant may re-prompt the agent; bounded by the skill round cap.',
        default='2',
    ),
)


class AutonomousLoop(Plugin[LoopSettings]):
    """Re-prompt the agent when a granted loop ends while labeled issues are open.

    Turn text alone does not hold a loop: a run ends as soon as the model answers
    without a tool call, so a model that stops early leaves the loop dead until the
    user types again. This guard sends the next round itself.
    """

    def __init__(self, host, settings: LoopSettings) -> None:
        super().__init__(host, settings)
        self._armed = False
        self._remaining = 0

    async def on_turn_start(self, event: TurnStart) -> None:
        line = event.text.lstrip()
        if event.cancelled or event.automated or line.startswith(CONTINUATION_PREFIX):
            return
        words = line.split(maxsplit=1)
        if (words and words[0] == SKILL_COMMAND) or line.startswith(SKILL_HEADER):
            self._armed = True
            self._remaining = self.current_settings().max_continuations

    async def on_turn_end(self, event: TurnEnd) -> None:
        if not self._armed:
            return
        if event.outcome != 'completed' or self._remaining <= 0:
            self._armed = False
            return
        issues = await self._open_issues()
        if issues is None:
            self._armed = False
            self.host.warn('autonomous loop guard: `gh issue list` failed, so the loop stopped.')
            return
        if not issues:
            self._armed = False
            return
        self._remaining -= 1
        try:
            self.host.send_input(self._continuation(issues))
        except RuntimeError as error:
            self._armed = False
            self.host.warn(f'autonomous loop guard: cannot send the next round ({error}).')

    def get_commands(self) -> Sequence[Command]:
        return (
            Command(
                name='loop',
                description='Show, arm, or stop the autonomous-delivery loop guard',
                handler=self._loop_command,
                complete=self._complete_loop,
            ),
        )

    def _complete_loop(self, args: list[str]) -> tuple[str, ...]:
        return ('status', 'on', 'off') if len(args) <= 1 else ()

    def settings_menu(self) -> SettingsMenu:
        source = ModelFieldSource(self.host, LoopSettings, title='autonomous loop', rows=_ROWS)
        return SettingsMenu(source=source)

    def _loop_command(self, args: list[str]) -> str:
        requested = ' '.join(args).strip()
        settings = self.current_settings()
        if requested == 'on':
            self._armed = True
            self._remaining = settings.max_continuations
        elif requested == 'off':
            self._armed = False
        elif requested not in ('', 'status'):
            return 'usage: /loop [status|on|off]'
        if not self._armed:
            return f'loop guard: off (label {settings.label})'
        return f'loop guard: armed, {self._remaining} continuation(s) left (label {settings.label})'

    def _continuation(self, issues: list[int]) -> str:
        numbers = ', '.join(f'#{number}' for number in issues)
        settings = self.current_settings()
        used = settings.max_continuations - self._remaining
        return (
            f'{CONTINUATION_PREFIX}continuation {used} of {settings.max_continuations}: '
            f'{len(issues)} open issue(s) with the `{settings.label}` label: {numbers}. '
            'Run the next round of the autonomous-delivery loop, starting from Phase 1. '
            'Context or token budget is not a stop condition: compaction handles a full context. '
            'Stop only for a stop condition in the skill or the round cap, and name it in the report. '
            'The user can run `/loop off` to stop this guard. '
            f'If the skill text is no longer in your context, read {SKILL_PATH}.'
        )

    async def _open_issues(self) -> list[int] | None:
        """The open loop issues, or `None` when the query itself failed."""
        label = self.current_settings().label
        try:
            process = await asyncio.create_subprocess_exec(
                'gh',
                'issue',
                'list',
                '--label',
                label,
                '--state',
                'open',
                '--json',
                'number',
                '--limit',
                '50',
                cwd=self.host.directory,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            return None
        try:
            out, _ = await asyncio.wait_for(process.communicate(), ISSUE_TIMEOUT)
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            return None
        if process.returncode != 0:
            return None
        try:
            return [row['number'] for row in json.loads(out or b'[]')]
        except (ValueError, KeyError, TypeError):
            return None
