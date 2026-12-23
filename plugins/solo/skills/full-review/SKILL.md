---
name: full-review
description: Review the whole repository (or the paths given), keep docs/attack-surface.md up to date, and turn the problems found into backlog items (todo) after the user approves the list
allowed-tools: Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)
---

Before anything else, run `deskil --version` and `deskil solo --version`, and stop if either fails. Then check that `.solo/config.toml` exists; if it does not, tell the user to run the `init` skill first and stop. If a command is missing, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` (or `uv tool upgrade deskil` when it is already installed).

Run this skill as a step-by-step flow.

1. Run `deskil flow start <base directory>/flow.toml`, where `<base directory>` is the path after `Base directory for this skill:`. If the user named paths to review, add `--arg paths="<the paths, separated by spaces>"`.
2. Follow the instructions in the output. When the work is done, run the `next` command shown at the end of the output.
3. Repeat until the output ends with `Flow complete.`
