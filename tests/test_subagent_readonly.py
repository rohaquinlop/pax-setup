"""Tests for the readonly_bash command allowlist of the subagent plugin."""

import importlib.util
import sys
import unittest
from pathlib import Path

PLUGIN_PATH = Path(__file__).resolve().parent.parent / 'plugins' / 'subagent.py'


def _load_module():
    spec = importlib.util.spec_from_file_location('subagent', PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules['subagent'] = module
    spec.loader.exec_module(module)
    return module


MODULE = _load_module()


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

    def test_other_git_options_before_the_subcommand_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', '--git-dir', '/x', 'status'])

    def test_forbidden_option_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['git', 'diff', '--output=/tmp/x'])

    def test_unknown_command_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MODULE.build_invocation(['rm', '-rf', '/'])
