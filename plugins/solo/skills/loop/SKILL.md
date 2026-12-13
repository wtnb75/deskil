---
name: loop
description: Implement and merge the ready backlog items one after another without asking anyone, until a stop condition holds (nothing ready, item limit, open pull requests, repeated failures, low usage limit)
allowed-tools: Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)
---

Before anything else, run `deskil --version` and `deskil solo --version`, and stop if either fails. Then check that `.solo/config.toml` exists; if it does not, tell the user to run the `init` skill first and stop. If a command is missing, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` (or `uv tool upgrade deskil` when it is already installed).

This skill runs without anyone to answer: never ask the user anything while it runs. It merges pull requests, so it needs the permissions listed by the `init` skill (`deskil solo`, `deskil flow`, and the project's own build, test and lint commands), and it must not be given permission to run `gh pr merge`, to push to the default branch, or any git or gh wildcard.

In the steps, `<plugin root>` means `${CLAUDE_PLUGIN_ROOT}` (this plugin's directory). When a step is handed to a subagent, replace `<plugin root>` in its text with that real path first: the subagent cannot see this file. Hand the subagent the whole text of the step, including the run id in its header and the `next` command at its end, unedited except for that replacement. Do not pass a summary or your own rewording: the subagent then has no `next` command and cannot run it, so it cannot report the result.

Run this skill as a step-by-step flow.

1. Run `deskil flow start ${CLAUDE_PLUGIN_ROOT}/skills/loop/flow.toml`.
2. Follow the instructions in the output. When the work is done, run the `next` command shown at the end of the output.
3. Repeat until the output ends with `Flow complete.`
