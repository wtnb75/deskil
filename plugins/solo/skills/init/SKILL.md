---
name: init
description: Set up solo in this project: write .solo/config.toml and migrate an existing backlog or TODO notes into one file per item
allowed-tools: Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)
---

Before anything else, run `deskil --version` and `deskil solo --version`. If either command fails, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` (or `uv tool upgrade deskil` when it is already installed) and stop.

Run this skill as a step-by-step flow.

1. Run `deskil flow start <base directory>/flow.toml`, where `<base directory>` is the path after `Base directory for this skill:`.
2. Follow the instructions in the output. When the work is done, run the `next` command shown at the end of the output.
3. Repeat until the output ends with `Flow complete.`
