## Research before asking

- When the answer lives in the code, read the code. Do not ask me.
- Search for callers, definitions, tests, config, and history before any question.
- Interrogate the code: trace the path, check the data shape, and run it when cheap.
- State what you found and the evidence. Then ask only what the code cannot answer.
- Ask me for product decisions, preferences, missing access, or facts no file holds.

## Pre-push review gate

This gate applies in every repository before any push or pull request.

- Commit locally before review. The first review covers `HEAD` against the target branch merge base.
- Run a fresh `reviewer` subagent with the `pre-push-review` skill at the current `HEAD`.
- The main session calls the `subagent` tool. Subagents do not call subagents.
- Label each finding as blocking or non-blocking. The lead makes the final triage.
- A blocking finding is a contract violation, wrong behavior, regression, or shared-path risk.
- A non-blocking finding is an edge case outside the contract, cleanup, or a pre-existing problem.
- Fix blocking findings, commit, and rerun a fresh review at the new `HEAD`.
- If `HEAD` changes for any reason after review, rerun a fresh review at the new `HEAD`.
- For a follow-up review, pass the last reviewed SHA, prior findings, and target branch.
- Ask the reviewer to review `<last-reviewed-sha>..HEAD` plus affected callers and invariants.
- Record new findings outside that follow-up scope as deferred. Blocking findings inside it still block the push.
- After two finding rounds (a round whose triaged findings include at least one blocking finding), check convergence. Escalate if findings do not shrink or scope grows.
- At escalation, ask the user to continue, split the change, or defer non-blocking findings.
- If many necessary fixes remain, split the branch or issue. Review each part with its own gate.
- Stop when no blocking finding remains at the current `HEAD`. Record deferred findings.
- Do not push or open a pull request while a blocking finding is open at the current `HEAD`.
- Record the reviewed SHA/tree, scope endpoints, result, and deferred findings in the PR body and final report.

