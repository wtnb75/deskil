# flow.toml reference

## delegate

`delegate = "<agent name>"` hands a state to a subagent.

- The rendered step tells the caller to give the whole step text to that agent. The agent runs the `next` command itself, once, and returns its output without acting on it; only the caller continues from it.
- In opencode, where a subagent has its own session, the engine refuses a second `next` from a subagent that already reported a delegated state (`--force` overrides). Claude Code subagents share the caller's session, so there only the step text says this.
- The agent's model and tools are defined in the plugin's `agents/`, not in the flow.
- An end state cannot have `delegate`.

## gate

`gate = true` makes a state need the user's approval.

- The rendered step tells the caller to ask the user (for example with `AskUserQuestion` or `question`) and to stop if rejected.
- Leaving the state needs `deskil flow next --approval "<the user's answer>"`. The answer and time are recorded in the run's history. The engine cannot check that the answer is real: it is a record, not enforcement.
- An end state cannot have `gate`. `gate` cannot be combined with `delegate`.
- To branch on the answer, give the gate state `choices` (for example `approve` and `reject`, each with its own `goto`). The rendered `next` command then takes both `--result <label>` and `--approval`. A rejection needs no special syntax: route the `reject` choice to a fix-up or end state.

## run

`run = ["cmd", "arg", ...]` runs a fixed command when the state is entered and shows the exit code and output to the LLM. The LLM still decides the branch.

- It is an argument list, never passed through a shell. For a pipe, write `["sh", "-c", "..."]`.
- Options, valid only with `run`:
  - `timeout`: seconds, default 300. On expiry the exit code is shown as `timeout`.
  - `cwd`: relative to the definition. Default: where `start` ran.
  - `output_lines`: last N lines of stdout and of stderr, default 100. The full text is saved in the run directory.
- In an argument, `${DEF_DIR}` becomes the absolute path of the definition's directory, for example `["uv", "run", "${DEF_DIR}/../../scripts/x.py"]`. No other `${...}` is expanded (lint warns), and `cwd` does not expand it.
- An end state cannot have `run`.
- A command runs only if the root definition, every part and every `{ file }` text are identical to their copies at the git ref given to `start --ref` (default `main`). Otherwise it is shown as "not executed". `dry-run` never runs commands.

## include

`include = "parts/x.toml"` with `exits = { <end state id of the part> = "<state id here>" }` replaces a state by the states of another definition (a part). Use it to write a shared procedure once.

- An include state takes only `include` and `exits`. `exits` must name every end state of the part.
- After loading, the part's states are named `<include state>__<state>`.
- The part has its own `notes`, which apply only to its states. Its `{ file }`, `cwd` and `${DEF_DIR}` paths are relative to the part's directory.
- The path must stay inside the definition's directory and cannot contain `..`. To share a part between skills, put a symlink there; it must not point outside the repository.
- Includes may nest but not loop.

## run id

`{{run.id}}` in a prompt, a note or a choice's `when` becomes the id of the flow run. Use it to pass the id to another command, so that the LLM does not have to remember it. It is not expanded in the `run` argument list. `dry-run` shows `dry-run`, and `export` leaves it as written, tells the reader of the skill to choose a new id for each run, and lists it as dropped information.

## rename

`deskil flow rename <flow.toml> <old> <new>` updates every reference in that file and refuses a rename that would break the definition. It does not touch other files.

An end state of a part is named by the `exits` keys of every include state that uses it, so renaming one is refused. If you must, rename the `exits` keys in each includer by hand, then run the command with `--allow-end`.

## wire up

In the generated `SKILL.md`, name `flow.toml` relative to the skill's own directory, in a plugin or not. Never write an absolute path, a path relative to the current directory, or a variable (not every agent expands one). Copy this sentence:

> Run `deskil flow start <base directory>/flow.toml`, where `<base directory>` is the path after `Base directory for this skill:`.
