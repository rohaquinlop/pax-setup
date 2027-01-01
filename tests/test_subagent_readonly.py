"""Tests for the readonly_bash command allowlist and the reviewer role."""

import unittest
from pathlib import Path

from plugin_loader import load_plugin_module

MODULE = load_plugin_module('subagent')
REVIEWER_PATH = Path(__file__).resolve().parent.parent / 'agents' / 'reviewer.md'


class ReadonlyCommandTest(unittest.TestCase):
    def test_git_status(self) -> None:
        executable, args = MODULE.build_invocation(['git', 'status'])
        self.assertEqual(executable, 'git')
        self.assertIn('status', args)

    def test_git_directory_option_selects_the_repository(self) -> None:
        executable, args = MODULE.build_invocation(['git', '-C', '/repo', 'status'])
        self.assertEqual(executable, 'git')
        self.assertEqual(args.index('-C') + 1, args.index('/repo'))
        self.assertIn('status', args)

    def test_git_directory_option_needs_a_path(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', '-C'])

    def test_git_directory_option_needs_a_subcommand(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', '-C', '/repo'])

    def test_other_git_options_before_the_subcommand_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', '--git-dir', '/x', 'status'])

    def test_forbidden_option_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', 'diff', '--output=/tmp/x'])

    def test_forbidden_option_after_the_directory_option_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', '-C', '/repo', 'diff', '--output=/tmp/x'])

    def test_unknown_command_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['rm', '-rf', '/'])

    def test_reviewer_role_is_read_only(self) -> None:
        definition = MODULE.parse_agent_markdown(
            REVIEWER_PATH.read_text(encoding='utf-8'), REVIEWER_PATH, 'user'
        )
        self.assertIsNotNone(definition)
        self.assertTrue(definition.readonly)
        self.assertEqual(set(definition.tools), set(MODULE.READONLY_TOOL_ALLOWLIST))

    def test_readonly_role_cannot_keep_write_or_shell_tools(self) -> None:
        definition = MODULE.AgentDefinition(
            name='wide',
            description='',
            tools=('read', 'write', 'bash', 'readonly_bash'),
            model=None,
            thinking=None,
            readonly=True,
            timeout_seconds=60.0,
            max_turns=1,
            system_prompt='',
            source='user',
            file_path=REVIEWER_PATH,
        )
        fs_tools, include_readonly_bash = MODULE._readonly_tools(definition)
        self.assertEqual(fs_tools, ('read_file',))
        self.assertTrue(include_readonly_bash)
