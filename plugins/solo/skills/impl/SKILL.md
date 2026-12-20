---
name: impl
description: Implement a ready backlog item on a new branch, verify its acceptance criteria, and open a pull request (never merges)
allowed-tools: Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)
---

Before anything else, run `deskil --version` and `deskil solo --version`, and stop if either fails. Then check that `.solo/config.toml` exists; if it does not, tell the user to run the `init` skill first and stop. If a command is missing, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` (or `uv tool upgrade deskil` when it is already installed).

Run this skill as a step-by-step flow.

1. Run `deskil flow start <base directory>/flow.toml`, where `<base directory>` is the path after `Base directory for this skill:`.
2. Follow the instructions in the output. When the work is done, run the `next` command shown at the end of the output.
3. Repeat until the output ends with `Flow complete.`

Note: if the item changes a flow definition or a script, the change does not affect the running run: it takes effect from the next run. If you change the definition of this running `impl` flow itself, the engine detects the change and refuses `deskil flow next`; from then on add `--force` to `next` (only in this case).
