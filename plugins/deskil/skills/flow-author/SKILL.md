---
name: flow-author
description: Create or edit a flow definition (flow.toml) from a step-by-step procedure, then check it with lint and dry-run
allowed-tools: Bash(deskil --version), Bash(deskil flow:*)
---

Before anything else, run `deskil --version`. If the command is not found, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` and stop.

Turn a procedure into a flow definition, or edit an existing one. Run the
commands below as written, replacing each `<...>` placeholder.

Before writing anything, read the writing guide:
`<base directory>/writing.md`, where `<base directory>` is the path after `Base directory for this skill:`.

## 1. Understand the procedure

Read the existing skill (or the user's description). List the steps, every
decision ("if X go to ..."), every loop (and its limit), and the notes that
apply to the whole procedure.

## 2. Write `flow.toml` next to the skill

For a new definition, start from the template:
`deskil flow new <flow.toml>` (it never overwrites a file), then replace its states. An example with the common keys:

```toml
schema = 1
start = "run_tests"

[notes]
always = ["Notes shown at every step"]
[notes.common]
careful = "Notes shown only at steps that list them"

[states.run_tests]
prompt = "What to do at this step"          # or { file = "prompts/run_tests.md" }
notes = ["careful"]

[[states.run_tests.choices]]                # a decision: one block per outcome
label = "pass"                              # what the LLM reports
when = "All tests passed"                   # the criterion for choosing it
goto = "report"

[states.fix]
prompt = { file = "prompts/fix.md" }
goto = "run_tests"                          # no decision: just continue
max_visits = 2                              # loop limit ...
on_exceed = "report_fail"                   # ... and where to go when it is hit

[states.report]
prompt = "Report the result."
end = true                                  # the flow stops here
```

Rules:

- State ids match `[A-Za-z_][A-Za-z0-9_]*`. Use names, not numbers like `1.1`.
- Labels match `[A-Za-z0-9_]+`. Every choice needs a `when`.
- Each state has exactly one of `goto`, `[[choices]]`, or `end = true`.
- Put long text in a file: `prompt = { file = "prompts/step.md" }`. The path is relative to the definition and stays inside its directory.

Other keys. Before using one, read its section in
`<base directory>/reference.md`:

- `delegate`: a subagent does the state.
- `gate`: the state needs the user's approval.
- `run`: a fixed command runs when the state is entered.
- `include`: a procedure shared between definitions.

## 3. Check it

1. `deskil flow fmt <flow.toml>`: normalise the layout. Run it after every edit, before lint.
2. `deskil flow lint <flow.toml>`: fix every error. Read every warning and decide if it is intended.
3. `deskil flow dry-run <flow.toml>`: read every state as the LLM will see it.
4. `deskil flow dry-run <flow.toml> --results <label>,<label>,...`: walk the paths that matter, including each loop limit. Add `--brief` to print only the path (`a --again--> w`) instead of every step's text.

## 4. Rename states with the tool

Never rename a state by hand. Use `deskil flow rename <flow.toml> <old> <new>`.
If it refuses to rename an end state of a part, read "rename" in the reference.

## 5. Wire up the skill

Before writing `<path>`, read "wire up" in the reference.

The skill's `SKILL.md` only needs a fixed loop: run
`deskil flow start <path>`, follow the
output, run the `next` command it prints, and repeat until it prints
`Flow complete.` Keep the purpose and context there too, but do not repeat the steps. Add `allowed-tools: Bash(deskil --version), Bash(deskil flow:*)`, and put this sentence first in
the body: "Before anything else, run `deskil --version`. If the command is not found, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` and stop."
