"""Tests for the autonomous_loop plugin.

Run from the repo root with Pax's interpreter:
    interp="$(sed -n '1s/^#!//p' "$(command -v pax)")"
    "$interp" -m unittest discover -s tests
"""

import unittest
from io import StringIO
from pathlib import Path

from pydantic import ValidationError
from pydantic_ai_pax.plugins import PluginHost, TurnEnd, TurnStart, load_plugin
from rich.console import Console

from plugin_loader import load_plugin_module

MODULE = load_plugin_module('autonomous_loop')


class AutonomousLoopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.sent: list[str] = []
        self.console = StringIO()
        host = PluginHost(
            name='autonomous_loop',
            console=Console(file=self.console),
            settings={},
            send_input=lambda text, images: self.sent.append(text),
            directory=Path.cwd,
        )
        self.loaded = load_plugin(MODULE.AutonomousLoop, host)
        self.plugin = self.loaded.plugin

    def _issues(self, issues: list[int] | None) -> None:
        async def fake() -> list[int] | None:
            return issues

        self.plugin._open_issues = fake

    async def test_arms_on_skill_command(self) -> None:
        await self.loaded.dispatch(TurnStart(text='/autonomous-delivery work on the open issues'))
        self.assertTrue(self.plugin._armed)
        self.assertEqual(self.plugin._remaining, 2)

    async def test_arms_on_rendered_header(self) -> None:
        await self.loaded.dispatch(TurnStart(text='# Skill: autonomous-delivery\n\n...'))
        self.assertTrue(self.plugin._armed)

    async def test_mention_does_not_arm(self) -> None:
        await self.loaded.dispatch(TurnStart(text='why did autonomous-delivery stop?'))
        self.assertFalse(self.plugin._armed)

    async def test_continuations_stop_at_the_cap(self) -> None:
        self._issues([314, 315])
        await self.loaded.dispatch(TurnStart(text='/autonomous-delivery work'))
        for _ in range(5):
            await self.loaded.dispatch(TurnEnd(text='report', outcome='completed'))
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(self.plugin._armed)
        self.assertTrue(self.sent[0].startswith('Autonomous loop: continuation 1 of 2'))
        self.assertTrue(self.sent[1].startswith('Autonomous loop: continuation 2 of 2'))

    async def test_own_continuation_does_not_rearm(self) -> None:
        self._issues([314])
        await self.loaded.dispatch(TurnStart(text='/autonomous-delivery work'))
        await self.loaded.dispatch(TurnEnd(text='report', outcome='completed'))
        remaining = self.plugin._remaining
        await self.loaded.dispatch(TurnStart(text=self.sent[0]))
        self.assertEqual(self.plugin._remaining, remaining)

    async def test_no_open_issue_disarms(self) -> None:
        self._issues([])
        await self.loaded.dispatch(TurnStart(text='/autonomous-delivery work'))
        await self.loaded.dispatch(TurnEnd(text='report', outcome='completed'))
        self.assertEqual(self.sent, [])
        self.assertFalse(self.plugin._armed)

    async def test_failed_turn_disarms(self) -> None:
        self._issues([314])
        await self.loaded.dispatch(TurnStart(text='/autonomous-delivery work'))
        await self.loaded.dispatch(TurnEnd(text='report', outcome='failed'))
        self.assertEqual(self.sent, [])
        self.assertFalse(self.plugin._armed)

    async def test_gh_failure_warns_and_disarms(self) -> None:
        self._issues(None)
        await self.loaded.dispatch(TurnStart(text='/autonomous-delivery work'))
        await self.loaded.dispatch(TurnEnd(text='report', outcome='completed'))
        self.assertEqual(self.sent, [])
        self.assertFalse(self.plugin._armed)
        self.assertIn('gh issue list', self.console.getvalue())

    async def test_loop_command_toggles(self) -> None:
        self.assertEqual(self.plugin._loop_command(['status']), 'loop guard: off (label autonomous)')
        self.plugin._loop_command(['on'])
        self.assertTrue(self.plugin._armed)
        self.plugin._loop_command(['off'])
        self.assertFalse(self.plugin._armed)

    def test_continuations_are_clamped_to_the_round_cap(self) -> None:
        with self.assertRaises(ValidationError):
            MODULE.LoopSettings(max_continuations=3)
        self.assertEqual(MODULE.LoopSettings().max_continuations, 2)
