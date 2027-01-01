"""Subagent roles and read-only git/rg inspection, ported from the Pi `subagent` extension."""

import asyncio
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio
from pydantic import BaseModel
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import AgentCapability, Capability
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits
from pydantic_ai_harness.coder import Coder
from pydantic_ai_harness.file_system import FileSystem
from pydantic_ai_harness.repo_context import RepoContext
from pydantic_ai_harness.shell import Shell
from pydantic_ai_pax.plugins import Plugin

Scope = Literal['user', 'project', 'both']
ThinkingLevel = Literal['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']

MAX_PARALLEL_TASKS = 8
MAX_CONCURRENCY = 4
PER_TASK_OUTPUT_CAP = 50 * 1024
DEFAULT_TIMEOUT_SECONDS = 30 * 60
DEFAULT_MAX_TURNS = 120
MAX_READONLY_OUTPUT_BYTES = 100 * 1024
READONLY_COMMAND_TIMEOUT_SECONDS = 15

THINKING_LEVELS: frozenset[str] = frozenset(
    {'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
)

GIT_SUBCOMMANDS = frozenset(
    {
        'cat-file',
        'describe',
        'diff',
        'for-each-ref',
        'grep',
        'log',
        'ls-files',
        'merge-base',
        'name-rev',
        'rev-parse',
        'show',
        'status',
    }
)

GIT_FORBIDDEN_OPTIONS = (
    re.compile(r'^--output(?:=|$)'),
    re.compile(r'^--ext-diff(?:=|$)'),
    re.compile(r'^--textconv(?:=|$)'),
    re.compile(r'^--filters(?:=|$)'),
    re.compile(r'^--open-files-in-pager(?:=|$)'),
    re.compile(r'^-o(?:=|$)'),
    re.compile(r'^-[^-]*O'),
)

RG_FORBIDDEN_OPTIONS = (
    re.compile(r'^--pre(?:=|$)'),
    re.compile(r'^--pre-glob(?:=|$)'),
    re.compile(r'^--search-zip(?:=|$)'),
    re.compile(r'^--hostname-bin(?:=|$)'),
    re.compile(r'^-[^-]*z'),
)

READONLY_TOOL_ALLOWLIST = ('read', 'grep', 'find', 'ls', 'readonly_bash')
FS_TOOL_MAP = {
    'read': 'read_file',
    'write': 'write_file',
    'edit': 'edit_file',
    'grep': 'grep',
    'find': 'list_files',
    'ls': 'list_directory',
}


@dataclass(frozen=True)
class AgentDefinition:
    name: str
    description: str
    tools: tuple[str, ...] | None
    model: str | None
    thinking: ThinkingLevel | None
    readonly: bool
    timeout_seconds: float
    max_turns: int
    system_prompt: str
    source: Literal['user', 'project']
    file_path: Path


@dataclass(frozen=True)
class ChildResult:
    status: Literal['completed', 'failed']
    output: str = ''
    error_message: str | None = None

    def display_output(self) -> str:
        return self.output or self.error_message or '(no output)'


class TaskItem(BaseModel):
    agent: str
    task: str


class ChainItem(BaseModel):
    agent: str
    task: str


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _parse_scalar(value: str) -> object:
    value = value.strip()
    if value.startswith('[') and value.endswith(']'):
        items = value[1:-1].split(',')
        return [_strip_quotes(item.strip()) for item in items if item.strip()]
    return _strip_quotes(value)


def _parse_frontmatter(lines: Sequence[str]) -> dict[str, object]:
    result: dict[str, object] = {}
    list_key: str | None = None
    for raw in lines:
        if not raw.strip():
            continue
        stripped = raw.lstrip()
        if list_key is not None and stripped.startswith('- '):
            item = _strip_quotes(stripped[2:].strip())
            current = result.get(list_key)
            if isinstance(current, list) and item:
                current.append(item)
            continue
        list_key = None
        if ':' not in raw:
            continue
        key, _, value = raw.partition(':')
        key = key.strip()
        value = value.strip()
        if value == '':
            result[key] = []
            list_key = key
        else:
            result[key] = _parse_scalar(value)
    return result


def _parse_tool_list(value: object) -> tuple[str, ...] | None:
    if isinstance(value, list):
        raw = [item for item in value if isinstance(item, str)]
    elif isinstance(value, str):
        raw = value.split(',')
    else:
        return None
    tools = tuple(item.strip() for item in raw if item.strip())
    return tools or None


def _parse_positive_float(value: object) -> float | None:
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def _parse_positive_int(value: object) -> int | None:
    if isinstance(value, str):
        try:
            parsed = int(value)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    if isinstance(value, int) and value > 0:
        return value
    return None


def _parse_bool(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ('true', 'yes'))


def _parse_thinking(value: object) -> ThinkingLevel | None:
    if isinstance(value, str) and value in THINKING_LEVELS:
        return value  # type: ignore[return-value]
    return None


def parse_agent_markdown(text: str, file_path: Path, source: Literal['user', 'project']) -> AgentDefinition | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return None
    closing: int | None = None
    for index in range(1, len(lines)):
        if lines[index].strip() == '---':
            closing = index
            break
    if closing is None:
        return None
    frontmatter = _parse_frontmatter(lines[1:closing])
    name = frontmatter.get('name')
    description = frontmatter.get('description')
    if not isinstance(name, str) or not isinstance(description, str):
        return None
    body = '\n'.join(lines[closing + 1 :]).strip()
    return AgentDefinition(
        name=name,
        description=description,
        tools=_parse_tool_list(frontmatter.get('tools')),
        model=frontmatter.get('model') if isinstance(frontmatter.get('model'), str) else None,
        thinking=_parse_thinking(frontmatter.get('thinking')),
        readonly=_parse_bool(frontmatter.get('readonly')),
        timeout_seconds=_parse_positive_float(frontmatter.get('timeoutSeconds')) or DEFAULT_TIMEOUT_SECONDS,
        max_turns=_parse_positive_int(frontmatter.get('maxTurns')) or DEFAULT_MAX_TURNS,
        system_prompt=body,
        source=source,
        file_path=file_path,
    )


def _user_agents_dir() -> Path:
    agent_dir = os.environ.get('PI_CODING_AGENT_DIR')
    return Path(agent_dir) / 'agents' if agent_dir else Path.home() / '.pi' / 'agent' / 'agents'


def _load_agents_from_dir(directory: Path, source: Literal['user', 'project']) -> list[AgentDefinition]:
    agents: list[AgentDefinition] = []
    try:
        if not directory.is_dir():
            return agents
        entries = sorted(directory.iterdir(), key=lambda path: path.name)
    except OSError:
        return agents
    for entry in entries:
        if not entry.name.endswith('.md'):
            continue
        if not entry.is_file() and not entry.is_symlink():
            continue
        try:
            text = entry.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        definition = parse_agent_markdown(text, entry, source)
        if definition is not None:
            agents.append(definition)
    return agents


def _find_nearest_project_agents_dir(cwd: Path) -> Path | None:
    current = cwd
    while True:
        candidate = current / '.agents' / 'agents'
        if candidate.is_dir():
            return candidate
        parent = current.parent
        if parent == current:
            return None
        current = parent


def discover_agents(cwd: Path, scope: Scope) -> tuple[list[AgentDefinition], Path | None]:
    project_dir = _find_nearest_project_agents_dir(cwd)
    user_agents = [] if scope == 'project' else _load_agents_from_dir(_user_agents_dir(), 'user')
    project_agents = (
        []
        if scope == 'user' or project_dir is None
        else _load_agents_from_dir(project_dir, 'project')
    )
    by_name: dict[str, AgentDefinition] = {}
    if scope in ('user', 'both'):
        for agent in user_agents:
            by_name[agent.name] = agent
    if scope in ('project', 'both'):
        for agent in project_agents:
            by_name[agent.name] = agent
    return list(by_name.values()), project_dir


def tokenize_command(command: str) -> list[str]:
    tokens: list[str] = []
    current = ''
    quote: str | None = None
    started = False
    index = 0
    while index < len(command):
        char = command[index]
        if char in '\n\r\x00':
            raise ValueError('Control characters are not allowed.')
        if quote:
            if char == quote:
                quote = None
                index += 1
                continue
            if quote == '"' and char == '\\':
                index += 1
                if index >= len(command):
                    raise ValueError('Unterminated escape.')
                next_char = command[index]
                if next_char in '"\\$`':
                    current += next_char
                else:
                    current += f'\\{next_char}'
                started = True
                index += 1
                continue
            current += char
            started = True
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            started = True
            index += 1
            continue
        if char == '\\':
            index += 1
            if index >= len(command):
                raise ValueError('Unterminated escape.')
            current += command[index]
            started = True
            index += 1
            continue
        if char.isspace():
            if started:
                tokens.append(current)
                current = ''
                started = False
            index += 1
            continue
        current += char
        started = True
        index += 1
    if quote:
        raise ValueError('Unterminated quote.')
    if started:
        tokens.append(current)
    if not tokens:
        raise ValueError('Empty command.')
    return tokens


def _validate_options(args: Sequence[str], patterns: Sequence[re.Pattern[str]]) -> None:
    after_double_dash = False
    for arg in args:
        if after_double_dash:
            continue
        if arg == '--':
            after_double_dash = True
            continue
        if arg.startswith('-') and any(pattern.search(arg) for pattern in patterns):
            raise ValueError(f'Option not allowed: {arg}')


def _build_git_invocation(tokens: Sequence[str]) -> list[str]:
    rest = list(tokens[1:])
    directory: list[str] = []
    while rest[:1] == ['-C']:
        if len(rest) < 2:
            raise ValueError('git -C needs a directory.')
        directory.extend(rest[:2])
        rest = rest[2:]
    subcommand = rest[0] if rest else None
    if not subcommand or subcommand.startswith('-'):
        raise ValueError('Git options before the subcommand are not allowed.')
    if subcommand not in GIT_SUBCOMMANDS:
        raise ValueError(f'Git subcommand not allowed: {subcommand}')
    rest = rest[1:]
    _validate_options(rest, GIT_FORBIDDEN_OPTIONS)
    args = ['-c', 'core.fsmonitor=false', '-c', 'core.pager=cat', *directory]
    if subcommand in ('diff', 'show', 'log'):
        args.extend([subcommand, '--no-ext-diff', '--no-textconv', *rest])
    else:
        args.extend([subcommand, *rest])
    return args


def _build_rg_invocation(tokens: Sequence[str]) -> list[str]:
    rest = list(tokens[1:])
    _validate_options(rest, RG_FORBIDDEN_OPTIONS)
    return ['--no-config', *rest]


def build_invocation(tokens: Sequence[str]) -> tuple[str, list[str]]:
    if tokens[0] == 'git':
        return 'git', _build_git_invocation(tokens)
    if tokens[0] == 'rg':
        return 'rg', _build_rg_invocation(tokens)
    raise ValueError(f'Command not allowed: {tokens[0]}')


def _truncate_output(output: str, cap: int = PER_TASK_OUTPUT_CAP) -> str:
    encoded = output.encode('utf-8')
    if len(encoded) <= cap:
        return output
    return encoded[:cap].decode('utf-8', errors='replace') + '\n\n[Output truncated]'


async def _run_readonly_command(ctx: RunContext[None], command: str) -> str:
    try:
        tokens = tokenize_command(command)
        executable, args = build_invocation(tokens)
    except ValueError as error:
        return f'Blocked: {error}'
    env = {'GIT_OPTIONAL_LOCKS': '0', 'GIT_PAGER': 'cat', 'PAGER': 'cat'}
    try:
        result = await ctx.workspace.run(
            [executable, *args], shell=False, timeout=READONLY_COMMAND_TIMEOUT_SECONDS, env=env
        )
    except Exception as error:
        return f'Blocked: {error}'
    text = (result.stdout + result.stderr).rstrip()
    encoded = text.encode('utf-8')
    if len(encoded) > MAX_READONLY_OUTPUT_BYTES:
        text = encoded[:MAX_READONLY_OUTPUT_BYTES].decode('utf-8', errors='replace') + '\n\n[Output truncated]'
    exit_note = '' if result.exit_code == 0 else f'\n[exit code {result.exit_code}]'
    return f'{text}{exit_note}'.strip() or '(no output)'


def _readonly_bash_capability() -> Capability[None]:
    capability = Capability[None](
        instructions='Use readonly_bash for read-only git and rg inspection commands. Do not pass shell variables or shell operators.'
    )

    @capability.tool
    async def readonly_bash(ctx: RunContext[None], command: str) -> str:
        """Run a read-only git or rg command without a shell. Allowed git subcommands: status, diff, log, show, rev-parse, merge-base, ls-files, grep, cat-file, describe, name-rev, for-each-ref. A leading `git -C <dir>` selects the repository. No shell operators or variables are expanded."""
        return await _run_readonly_command(ctx, command)

    return capability


def _readonly_tools(definition: AgentDefinition) -> tuple[tuple[str, ...], bool]:
    requested = list(definition.tools) if definition.tools else list(READONLY_TOOL_ALLOWLIST)
    filtered = [name for name in requested if name in READONLY_TOOL_ALLOWLIST]
    if not filtered:
        filtered = list(READONLY_TOOL_ALLOWLIST)
    fs_tools = tuple(dict.fromkeys(FS_TOOL_MAP[name] for name in filtered if name in FS_TOOL_MAP))
    return fs_tools, 'readonly_bash' in filtered


def _thinking_level(level: str) -> bool | str:
    return False if level == 'off' else level


class Subagent(Plugin):
    """Run named subagents discovered from Markdown role files, with an isolated context."""

    def __init__(self, host, settings) -> None:
        super().__init__(host, settings)
        self._initial_agents: list[AgentDefinition] = []

    async def prepare(self) -> None:
        try:
            directory = Path(self.host.directory)
            agents, _ = await anyio.to_thread.run_sync(discover_agents, directory, 'both')
            self._initial_agents = agents
        except Exception:
            self._initial_agents = []

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        if self._initial_agents:
            listing = '; '.join(
                f'{agent.name} ({agent.source}): {agent.description}' for agent in self._initial_agents[:20]
            )
        else:
            listing = 'none found'
        capability = Capability[None](
            instructions=(
                'Use the `subagent` tool to delegate a self-contained task to a specialized subagent. '
                f'Available roles: {listing}.'
            )
        )

        @capability.tool
        async def subagent(
            ctx: RunContext[None],
            agent: str | None = None,
            task: str | None = None,
            tasks: list[TaskItem] | None = None,
            chain: list[ChainItem] | None = None,
            agent_scope: Scope = 'both',
        ) -> str:
            """Delegate tasks to specialized subagents with isolated context. Modes: single (agent + task), parallel (tasks array), chain (sequential with {previous} placeholder)."""
            return await self._run_subagent_tool(
                ctx,
                agent=agent,
                task=task,
                tasks=tasks,
                chain=chain,
                agent_scope=agent_scope,
            )

        return (capability,)

    async def _run_subagent_tool(
        self,
        ctx: RunContext[None],
        *,
        agent: str | None,
        task: str | None,
        tasks: list[TaskItem] | None,
        chain: list[ChainItem] | None,
        agent_scope: Scope,
    ) -> str:
        has_chain = bool(chain)
        has_tasks = bool(tasks)
        has_single = bool(agent and task)
        mode_count = int(has_chain) + int(has_tasks) + int(has_single)
        cwd = Path(await ctx.workspace.working_dir())
        agents, _ = await anyio.to_thread.run_sync(discover_agents, cwd, agent_scope)
        by_name = {definition.name: definition for definition in agents}
        available = ', '.join(f'{item.name} ({item.source})' for item in agents) or 'none'

        if mode_count != 1:
            return f'Invalid parameters. Provide exactly one mode.\nAvailable agents: {available}'

        if has_chain:
            selected: list[tuple[ChainItem, AgentDefinition | None]] = [
                (item, by_name.get(item.agent)) for item in chain or ()
            ]
            definitions = [definition for _, definition in selected if definition is not None]
            approval_error = await self._approval_error(ctx, definitions)
            if approval_error is not None:
                return approval_error
            previous_output = ''
            for index, (step, definition) in enumerate(selected):
                if definition is None:
                    message = self._unknown_agent(step.agent, agents)
                    return f'Chain stopped at step {index + 1} ({step.agent}): {message}'
                task_with_context = step.task.replace('{previous}', previous_output)
                result = await self._run_definition(definition, task_with_context, ctx)
                if result.status != 'completed':
                    return _truncate_output(
                        f'Chain stopped at step {index + 1} ({step.agent}): {result.display_output()}'
                    )
                previous_output = result.output
            return _truncate_output(previous_output or '(no output)')

        if has_tasks:
            if len(tasks or ()) > MAX_PARALLEL_TASKS:
                return f'Too many parallel tasks ({len(tasks or ())}). Max is {MAX_PARALLEL_TASKS}.'
            selected_tasks = [(item, by_name.get(item.agent)) for item in tasks or ()]
            definitions = [definition for _, definition in selected_tasks if definition is not None]
            approval_error = await self._approval_error(ctx, definitions)
            if approval_error is not None:
                return approval_error
            semaphore = asyncio.Semaphore(MAX_CONCURRENCY)

            async def run_one(item: TaskItem, definition: AgentDefinition | None) -> ChildResult:
                async with semaphore:
                    if definition is None:
                        return ChildResult('failed', error_message=self._unknown_agent(item.agent, agents))
                    return await self._run_definition(definition, item.task, ctx)

            results = await asyncio.gather(
                *(run_one(item, definition) for item, definition in selected_tasks)
            )
            success_count = sum(1 for result in results if result.status == 'completed')
            summaries = []
            for (item, _), result in zip(selected_tasks, results, strict=True):
                output = _truncate_output(result.display_output())
                summaries.append(f'### [{item.agent}] {result.status}\n\n{output}')
            body = '\n\n---\n\n'.join(summaries)
            return f'Parallel: {success_count}/{len(results)} succeeded\n\n{body}'

        if agent and task:
            definition = by_name.get(agent)
            if definition is None:
                return self._unknown_agent(agent, agents)
            approval_error = await self._approval_error(ctx, [definition])
            if approval_error is not None:
                return approval_error
            result = await self._run_definition(definition, task, ctx)
            if result.status != 'completed':
                return _truncate_output(f'Agent {result.status}: {result.display_output()}')
            return _truncate_output(result.output or '(no output)')

        return f'Invalid parameters. Available agents: {available}'

    def _unknown_agent(self, name: str, agents: Sequence[AgentDefinition]) -> str:
        available = ', '.join(f'"{item.name}"' for item in agents) or 'none'
        return f'Unknown agent: "{name}". Available agents: {available}.'

    async def _approval_error(
        self, ctx: RunContext[None], definitions: Sequence[AgentDefinition]
    ) -> str | None:
        untrusted: list[AgentDefinition] = []
        for definition in definitions:
            if definition.source != 'project':
                continue
            try:
                authority = await ctx.workspace.authority_of(str(definition.file_path))
            except Exception:
                authority = 'none'
            if authority != 'operator':
                untrusted.append(definition)
        if not untrusted:
            return None
        sources = '\n'.join(f'- {definition.name}: {definition.file_path}' for definition in untrusted)
        return f'Canceled: project-local agents require interactive approval.\nSources:\n{sources}'

    def _build_agent(self, definition: AgentDefinition, model: object) -> Agent[None, str]:
        if definition.readonly:
            fs_tools, include_readonly_bash = _readonly_tools(definition)
            capabilities: list[AgentCapability[None]] = [
                RepoContext[None](walk_up='repo_root'),
            ]
            if fs_tools:
                capabilities.insert(
                    0,
                    FileSystem[None](
                        content_hashes=False,
                        max_read_chars=50000,
                        max_image_side=1024,
                        max_retries=5,
                        read_only=True,
                        tools=fs_tools,
                    ),
                )
            if include_readonly_bash:
                capabilities.append(_readonly_bash_capability())
            return Agent(
                model,  # type: ignore[arg-type]
                deps_type=type(None),
                output_type=str,
                instructions=definition.system_prompt or None,
                capabilities=capabilities,
            )

        if not definition.tools:
            return Agent(
                model,  # type: ignore[arg-type]
                deps_type=type(None),
                output_type=str,
                instructions=definition.system_prompt or None,
                capabilities=[
                    Coder(
                        sub_agents=False,
                        repo_context=True,
                        skills=True,
                    )
                ],
            )

        fs_tools: list[str] = []
        include_shell = False
        include_readonly_bash = False
        for name in definition.tools:
            if name in FS_TOOL_MAP:
                fs_tools.append(FS_TOOL_MAP[name])
            elif name in ('bash', 'shell'):
                include_shell = True
            elif name == 'readonly_bash':
                include_readonly_bash = True
        capabilities = [RepoContext[None](walk_up='repo_root')]
        if fs_tools:
            capabilities.insert(
                0,
                FileSystem[None](
                    content_hashes=False,
                    max_read_chars=50000,
                    max_image_side=1024,
                    max_retries=5,
                    tools=tuple(dict.fromkeys(fs_tools)),
                ),
            )
        if include_shell:
            capabilities.append(
                Shell(
                    denied_commands=[],
                    allow_interactive=True,
                    default_timeout=270,
                    tools=('shell',),
                )
            )
        if include_readonly_bash:
            capabilities.append(_readonly_bash_capability())
        return Agent(
            model,  # type: ignore[arg-type]
            deps_type=type(None),
            output_type=str,
            instructions=definition.system_prompt or 'Complete the assigned task using the available tools.',
            capabilities=capabilities,
        )

    async def _run_definition(
        self, definition: AgentDefinition, task: str, ctx: RunContext[None]
    ) -> ChildResult:
        try:
            async with asyncio.timeout(definition.timeout_seconds):
                model = await self.host.resolve_model(definition.model) if definition.model else ctx.model
                child = self._build_agent(definition, model)
                model_settings = (
                    ModelSettings(thinking=_thinking_level(definition.thinking))  # type: ignore[arg-type]
                    if definition.thinking
                    else None
                )
                result = await child.run(
                    task,
                    model_settings=model_settings,
                    usage_limits=UsageLimits(request_limit=definition.max_turns),
                    workspace=ctx.workspace,
                )
            return ChildResult('completed', output=str(result.output))
        except TimeoutError:
            return ChildResult(
                'failed',
                error_message=f'Subagent timed out after {round(definition.timeout_seconds)}s',
            )
        except UsageLimitExceeded:
            return ChildResult('failed', error_message=f'Subagent stopped after {definition.max_turns} turns')
        except asyncio.CancelledError:
            raise
        except Exception as error:
            return ChildResult('failed', error_message=str(error) or type(error).__name__)
