---
name: flow-convert
description: Convert an existing skill into a skill driven by a deskil flow definition, with a correspondence table for the user to confirm
allowed-tools: Bash(deskil --version), Bash(deskil flow:*)
---

Before anything else, run `deskil --version`. If the command is not found, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` and stop.

Convert an existing skill (`SKILL.md`) into a skill that runs on a deskil flow
definition. Writing the definition itself follows `flow-author`.

Before writing anything, read these files:

In these paths, `<base directory>` is the path after `Base directory for this skill:`.

- `<base directory>/../flow-author/SKILL.md`: how to write a definition.
- `<base directory>/../flow-author/reference.md`: the other keys, and "wire up".
- `<base directory>/../flow-author/writing.md`: the writing guide.

Run this skill as a step-by-step flow.

1. Run `deskil flow start <base directory>/flow.toml`, where `<base directory>` is the path after `Base directory for this skill:`.
2. Follow the instructions in the output. When the work is done, run the `next` command shown at the end of the output.
3. Repeat until the output ends with `Flow complete.`
