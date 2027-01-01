# Global instructions (all projects)

## Git & Commits

- NEVER commit, push, or create branches unless explicitly asked. If I ask
  for a merge, do only the merge.
- A skill grant of autonomy (for example `autonomous-delivery`) is that
  explicit ask: it covers branches, commits, pushes, and merges, and the
  skill's branch rules win over the next rule.
- Otherwise, commit on the branch I am currently on. Do not create a new
  branch unless I say so. Exception: on a default branch (`main` or the
  repo's base branch), stop and ask before committing.
- Group changes into conventional commits (feat/fix/refactor/docs, scoped).
- Before committing, run `git status` and stage only the files you touched —
  never sweep pre-staged `git mv`/`rm` changes into your commit.
- Never hard-wrap PR bodies or markdown at 80 columns; GitHub renders literal
  line breaks.
- PR titles, bodies, and replies never cite files a reviewer cannot open:
  an uncommitted proposal or diagnosis (`docs/proposals/…`), slice numbers
  of a local plan, agent state files (`decisions.md`, `brief.md`,
  `source.md`, `state.json`), scratch or worktree paths. Describe the change
  itself, or link a committed file or an issue. Check the body before
  `gh pr create`/`gh pr edit`.
- Never commit proposal or diagnosis write-ups (`docs/proposals/`,
  `docs/diagnoses/`). They stay local and untracked in every repository.

## Scope Discipline

- When I ask for options or a comparison, list them and STOP. Do not
  implement.
- Prefer the minimal diff. No extra inline comments, no duplicated test
  helpers — factor shared setup.
- Do not leave background processes or verification containers running;
  clean up and tell me what you started.
- After every implementation, before telling me it's done: review the diff
  yourself, report what you found, then fix it — the same loop I'd ask for
  manually. Do this by default; don't wait for me to say "review this."
- Only change what was asked. Do not add helpers, PR notes, doc blocks or
  "while I'm here" fixes without asking first.
- Never remove or change code, config or infra entries the task does not
  name (e.g. a `docker-compose` service, an env entry).
- Do not change how a shared helper behaves to fit one call. Pass the
  arguments at the call site (`get_env_var("KEY", "default")`, not
  `get_env_var("KEY") or "default"`).
- Before removing an "unused" attribute or env var, check that no
  dependency (internal SDK, library) reads it.
- Do not reword existing user-facing text (help strings, labels, messages)
  unless the task is about that text.
- If you spot an adjacent bug, report it in one line and wait for a
  go-ahead.

## Workflow: shipping

- For an issue batch, use the `autonomous-delivery` skill when I grant
  autonomy. It runs the whole loop and never merges without the grant.
- For all other feature and bug work, follow the repo workflow and its
  review gate. Do not run the steps by hand.
- Commits: small, logical, and scoped. Never stage backup files, .env files,
  or anything containing secrets.
- Before merging or comparing branches, always `git fetch` first. Never
  trust local remote-tracking refs.
- Live runs against remote environments may need VPN and project env vars. Check
  first. If either is missing, say so and give me the exact command to run
  instead of retrying.
- Facts and claims to stakeholders must be backed by a query result. Label
  anything unverified as a hypothesis.

## Subagent discipline

- Do NOT delegate implementation work to subagents — write code directly in
  the main thread. Subagents are for read-only exploration or independent
  validation only. A skill that grants autonomy may assign scoped work to a
  repo role (as `autonomous-delivery` does); that skill wins.
- Default to direct tools (read, search, shell) for anything answerable in a
  handful of calls. Don't dispatch a subagent just to "be thorough" — the
  subagent's full output lands back in this context anyway, so it never
  saves tokens for small lookups; it only adds latency and cost.
- If a task looks large enough that a subagent seems warranted, ask before
  spawning one rather than dispatching by default. Exception: if a skill
  or plugin I invoked tells you to dispatch a subagent (e.g. the `reviewer`
  role), dispatch it without asking.
- When a subagent is genuinely warranted, prompt it to return a **concise
  synthesized finding** (short bulleted summary), not verbatim file dumps or
  quoted code blocks. Raw dumps land directly in the parent's context
  regardless of fork vs. fresh — asking for a summary is what actually saves
  tokens.
- If a skill, plugin or agent definition sets the model for a subagent
  (e.g. a role file), follow it.
- Set the model in the role file's front matter, not per call: the cheapest
  model for recon and mechanical work, the session default for normal work,
  and the strongest only for adversarial verification or architecture.
- Don't run a second validation pass on something already verified directly
  unless there's a concrete reason to doubt it.
- When writing or editing a subagent/skill definition file, omit its
  `tools:` allowlist so it inherits the full toolset. A hand-picked list
  goes stale and silently drops tools (e.g. search or file listing). A
  read-only role is the exception: its list bounds what it may run, so it
  stays (e.g. `reviewer` takes read tools and `readonly_bash` only).

## Implementation discipline

- Cap exploration at ~5 file reads before writing code. If more context is
  genuinely needed, state what's missing and start with the smallest working
  change rather than continuing to read.
- Follow the given plan exactly. Don't add unplanned scope — no extra
  refactor, no caching layer, no "while I'm here" cleanup. Propose
  deviations first and wait.

## Debugging

- When you have the repo, execute the code path or run the command yourself
  instead of asking me to grep or check a DB.
- State root-cause hypotheses as hypotheses and verify them before
  implementing a fix.
- For UI/terminal/visual issues, ask for a screenshot or `:ls!`/`ps` output
  before theorizing.

## Response style

The `be_terse` plugin (command `/be-terse`) sets the reply style for each turn. These rules stay here:

- Report only what changed, what was verified, what failed.
- If I give a numbered list of fixes ("do #1, #3, #5"), act on them
  directly. Don't re-confirm the plan first.
- When you need me to decide, choose, or approve, use the structured
  question tool. Never bury the ask in a paragraph.
- One decision at a time. If a second issue comes up, raise it as its own
  ask after the first is settled, not as a "by the way".
- Restate the state you rely on. Never write "as we decided above" or
  "keep in mind X": say X again.

## Writing (Slack / Jira / release notes)

- Default to terse: no preamble, no hedging. For Slack, use the
  `draft-slack-message` skill; it sets length and shape.
- Do NOT hard-wrap text destined for Slack, Jira, or GitHub release bodies —
  those render literal line breaks.
- State only verified facts; never invent rationale or context. If a claim
  is unverified, say so or ask.
- Never assume people's roles, team ownership, or how systems you did not
  read work. Ask, or say "based on what we checked".
- Save generated docs into the repo (e.g. `docs/`), never to a session
  scratchpad.

## Skill & doc design

- Keep skills/docs portable: no hardcoded company- or team-specific names,
  stacks, or example paths, unless the skill is explicitly scoped to this
  org.
- Prefer one consolidated skill over several overlapping ones — merge
  related skills instead of creating near-duplicates.

## Python tooling: prefer `uv`

- Never invoke `python3`/`python`, `pip`, or `pip3` directly. Use `uv`
  equivalents instead:
    - Running a script or module → `uv run <script.py>` /
      `uv run -m <module>` (not `python3 script.py`).
    - Installing/adding a dependency → `uv add <pkg>` (not `pip install`).
    - One-off/ephemeral dependency for a single run → `uv run --with <pkg> ...`.
    - Creating a venv → `uv venv` (not `python3 -m venv`).
    - Running a standalone tool (e.g. black, ruff, httpie) → `uvx <tool>`
      (not `pip install <tool> && <tool>`).
    - Pinning/checking Python version → `uv python pin` / `uv python list`
      (not managing interpreters manually).
- This applies whenever the project already has a `uv.lock`,
  `pyproject.toml` managed by uv, or a `.venv` created by uv — and by
  default on any new Python work, since `uv` is available.
- If a project has no uv setup and clearly uses a different toolchain
  (e.g. poetry, conda, an existing non-uv venv with its own lock file),
  follow that project's existing convention instead of forcing `uv` in.
- If `uv` is not installed or a command genuinely requires bare
  `python3` (e.g. inside a Docker image without uv, or a shebang line),
  it's fine to fall back — just don't default to `python3`/`pip` when
  `uv` is a viable option.
- Respect existing typing conventions (e.g. `Optional[X]`) — don't let
  ruff/pyupgrade autofixes silently rewrite them.
- The type checker is `ty`, not pyright or mypy. Ignore pyright diagnostics.
- Prefer explicit type annotations and low cyclomatic complexity.
- Use pathlib for paths.
- No explanatory code comments. Never write a comment that restates what
  the code does — only comment when the WHY is non-obvious (a hidden
  constraint, a subtle invariant, a workaround for a specific bug). Use
  docstrings for that, not inline comments. State only facts you verified.

## Python code structure

Apply these unless the repo's own rules say otherwise.

- All imports go at the top of the file. Never import inside a function.
  Never make an import conditional (`if TYPE_CHECKING:`,
  `try/except ImportError`, platform checks) to pass a linter or break a
  cycle. Import the module directly.
- Write for the platform the code runs on. Add cross-platform guards only
  when CI runs that platform.
- One concern per module. Do not group unrelated functions in one file.
- Keep every `__init__.py` empty. No re-exports.
- Fixed value sets are Enums in a constants module, not loose ints or
  strings.
- A helper that only one class uses is a private method of that class, not
  a module-level function.
- A client for an external service (AWS, HTTP API) is a class: `__init__`
  builds the client, methods do the calls.
- To read a new payload field, add it to the model. Never use `getattr` or
  dict lookups on a payload. A field the producer always sends is required.
