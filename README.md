# deskil marketplace

Claude Code plugin marketplace.

## Install

```
/plugin marketplace add wtnb75/deskil
/plugin install deskil@deskil
/plugin install solo@deskil
/plugin install deskil-panel@deskil
```

### opencode

opencode does not read `.claude-plugin/` or the marketplace. Install the plugin (added to the global
opencode configuration):

```
opencode plugin add github:wtnb75/deskil
```

The plugin registers the `deskil` and `solo` skills (except `flow-optimize`, which is not supported in
opencode; solo skill IDs get a `solo-` prefix such as `solo-idea` and `solo-loop`) and the agents of the
[solo loop](#solo-loop-in-opencode). Install [the `deskil` command](#the-deskil-command) separately as well:

```
uv tool install git+https://github.com/wtnb75/deskil
```

As an alternative, point opencode at the skill directories of a clone of this repository. Add this to
`opencode.json` (use the absolute path of your clone):

```json
{
  "skills": [
    "/path/to/deskil/plugins/deskil/skills",
    "/path/to/deskil/plugins/solo/skills"
  ]
}
```

Differences from Claude Code:

- Solo skill IDs get a `solo-` prefix when registered by the plugin (`solo-idea`, `solo-loop`), so they
  do not collide with other skills; `deskil` skills keep their IDs (`flow-author`), and the front matter
  `name` stays the display name. The `skills` alternative above registers the directory names without the
  prefix (`idea`), and of two skills with the same ID only one is kept.
- `allowed-tools` in `SKILL.md` is ignored: what a skill may run is decided by your opencode permissions
  (the default `build` agent allows everything).
- Agent definitions for `delegate` states are read from `.opencode/agents/`, not from `.claude/agents/`
  or a plugin's `agents/` (the plugin above registers the two workers of the solo loop itself).
- `init` is also a built-in opencode command (guided `AGENTS.md` setup), and skills are not listed among
  the commands of the server API. To run the `solo` skill, write `@solo-init` in your message (or ask for
  it in words, "use the init skill") instead of `/init`.
- `flow-optimize` is not supported.

### Review skills in opencode

The review steps of `solo` use the skills `code-review` and `security-review` when they exist; otherwise the
model reviews by itself. opencode may not have them. A third-party collection,
[opencode-power-pack](https://github.com/waybarrios/opencode-power-pack), provides both. According to its
project, there are two ways to install it (neither has been tested with `solo`):

- Everything, as a plugin:

  ```
  opencode plugin add "opencode-power-pack@git+https://github.com/waybarrios/opencode-power-pack.git#v0.6.0"
  ```

- Selected skills, copied to `~/.agents/skills`:

  ```
  npx @waybarrios/opencode-power-pack@0.6.0 install code-review security-review
  ```

It is third-party code, and the default `build` agent of opencode allows almost everything. Both commands are
pinned to release 0.6.0 (tag `v0.6.0`): read the contents of that release before you install it.

### solo loop in opencode

The loop needs the plugin (the `skills` setting alone does not register its agents). Select the
`solo-loop` agent, then ask for the `loop` skill. `solo-loop` and the workers `solo:impl-worker` and
`solo:wiki-worker` deny `gh *` and `git *push*` in the shell tool; `deskil solo` runs git and gh itself
and is not affected. Limits:

- The rules match command strings, so they are not a complete barrier. `git *push*` also matches other git
  commands that contain `push`, such as `git stash push`.
- Permission rules in your own or the project's opencode configuration come after the plugin's rules, and
  the later rule wins: if they allow the shell (for example `"bash": "allow"`), the denial is undone. Check
  your configuration before you run the loop.
- The `tools` list of the worker definitions is ignored: apart from the rules above, the workers may use
  every tool your permissions allow.
- Run the loop from another agent, such as `build`, and the session that merges is not restricted.
- The independent review runs in the built-in `general` agent, which does not get these rules.
- The limits on the usage windows and on the cost work in opencode when `CLAUDE_CODE_SESSION_ID` is not set
  and `OPENCODE_SESSION_ID` is set: the cost is read from `opencode.db` (under `$XDG_DATA_HOME`, else
  `~/.local/share`) and the usage from `opencode api get /api/experimental/usage/limits --param location=<repo root>`.
  The usage API is experimental and only reports limits for a Go plan: on another plan, without sign-in or
  when the command fails, the loop warns and ignores the usage limit. A cost of 0 (a free model or no
  pricing) or a database that cannot be read also warns and ignores the cost limit. The loop stops on the
  other conditions (number of items, consecutive failures, open pull requests) as usual.

### Progress panel in opencode

The same plugin adds a TUI part for the flow runs of the current session and its child sessions
(`context.data.session.family`). It shows them in the sidebar (`sidebar.content`), with each run's current
state and status. `/deskil-panel` opens the same list in a wider `session.panel` panel. A loop run is a
flow run, so it appears in the same list; the loop's own run record is not shown separately.

- The server part registers the `deskil.progress` RPC. It runs `deskil flow progress --session <id> --json`
  for each session ID and merges the results, deduplicated by `run_id`.
- Rendering uses OpenTUI, so the package lists `@opentui/core`, `@opentui/solid` and `solid-js` as peer
  dependencies. The TUI part is `tui/index.tsx`, written as Solid JSX; it calls the RPC with the session's
  location and colors the text with the active theme, so added runs and state changes appear without a
  restart.
- Saving and showing the usage limits is separate (B-197).

## The `deskil` command

Skills that run on a flow definition call the `deskil` command, which you install once per machine
(it needs [uv](https://docs.astral.sh/uv/)):

```
uv tool install git+https://github.com/wtnb75/deskil   # install
uv tool upgrade deskil                                 # update
deskil --version
```

Skills check `deskil --version` first and tell you to install it when it is missing.

Earlier versions had you copy (or symlink) `flow.py` into every skill and call it by its path. That is no
longer needed. If you did, migrate a skill like this:

1. Install `deskil` as above.
2. Delete the copied `flow.py` and the task that synchronises it.
3. In `SKILL.md`, replace each call of the copy (for example `uv run <path>/flow.py start flow.toml`) with
   `deskil flow start flow.toml`, and set `allowed-tools: Bash(deskil --version), Bash(deskil flow:*)`.
4. Put the install check (see any skill of the `deskil` plugin) first in the body.

## Layout

```
.claude-plugin/marketplace.json   marketplace catalog
shared/scripts/                   scripts shared by plugins (single source of truth)
shared/flow/flow.py               the flow engine
shared/flow/deskil.py             the `deskil` entry point (`deskil flow ...` runs the engine)
shared/flow/*.py                  the other modules of the command (`deskil solo ...` and its helpers)
pyproject.toml                    packages every module in shared/flow/ (`py-modules`) as the `deskil` command,
                                  with the solo flow definitions of plugins/solo
shared/backlog/backlog.py         the backlog tool
plugins/<name>/
  .claude-plugin/plugin.json
  skills/                         skills
  scripts/<file> -> ../../../shared/scripts/<file>   relative symlink
```

## Plugins

| Plugin | What it is |
|---|---|
| `deskil` | Skills for writing, reviewing, debugging, optimizing and converting to and from flow definitions (`flow-author`, `flow-review`, `flow-optimize`, `flow-convert`, `flow-export`). |
| `solo` | Backlog and development-loop skills for any project (see [Solo development](#solo-development)). Skills: `init`, `idea`, `prio`, `refine`, `impl`, `triage`, `full-review`, `design-review`, `loop`, `wiki`. |
| `deskil-panel` | A pane showing where the flow runs of the session are (see [Progress panel](#progress-panel)). |
| `feature-a` | Sample plugin. Includes `review-loop`, a skill written as a flow. |
| `feature-b` | Sample plugin that uses the shared script. |

## Progress panel

The `deskil-panel` plugin keeps a pane beside a Claude Code conversation: every state of the running
flow, where the run is, what it has passed, loop counts, the next steps, and whether a step is waiting
for approval.

```
/plugin install deskil-panel@deskil
```

It needs deskil 1.1 or newer and a Claude Code with function hooks (tested with 2.1.337).

- The pane opens when a run of the session is first seen, and refreshes after each Bash call of
  `deskil flow start` or `deskil flow next`. It shows only this session's runs under the default
  state directory of the session's working directory.
- `/deskil-panel` opens it. Close it with its close mark, or `ctrl+x tab` to reach the pane and then
  `ctrl+x x`; once closed by hand it stays closed for the session until you run `/deskil-panel`.
- In a narrow terminal a pane that opens by itself may not be drawn; `/deskil-panel` shows it.
- Beside the conversation it asks for 40 columns; a width you set by hand wins and is kept.

## Flow engine

Skills are often written as long, numbered procedures. The flow engine
(`shared/flow/flow.py`, run as `deskil flow ...`) runs them as a
state machine instead: the procedure lives in a `flow.toml`, and the engine
prints only the current step, its notes, and the results the LLM can report.
The engine needs Python 3.11+ and no third-party packages; its helper modules
sit next to `flow.py`. Run directly, it keeps the runs in `.flow/runs`; `deskil`
chooses the solo state directory.

```
deskil flow lint <flow.toml> [--format text|json|github]  # find orphans, dead ends, bad references
deskil flow dry-run <flow.toml> [--results a,b,c] [--brief]  # see the steps without running
deskil flow test <flow.toml> <scenarios.toml>      # check [[scenario]] name/choices/expect against the flow
deskil flow graph <flow.toml>                      # print the transitions as a Mermaid flowchart
deskil flow rename <flow.toml> <old> <new> [--allow-end]  # rename a state in this file; any `end = true` state needs --allow-end (the tool cannot tell a part from a root, and includers' `exits` keys are not updated)
deskil flow new <flow.toml>                        # write a template definition (never overwrites)
deskil flow fmt <flow.toml> [--check]              # sort keys, normalise layout, keep comments
deskil flow runs                                   # list runs (id, status, updated, definition)
deskil flow gc --older-than DAYS --done            # delete old and/or ended runs (filters are ANDed)
deskil flow gc --corrupt                           # delete unreadable run files (e.g. left by a killed start)
deskil flow stats RUN_ID --json                    # per-state visits and on_exceed entries of a run
deskil flow usage RUN_ID... [--save] [--json]      # per-state token usage of one or more runs (a table, or JSON)
deskil flow graph <flow.toml> --usage RUN_ID...    # the same Mermaid flowchart, with mean tokens and visits per state
deskil flow graph <flow.toml> --run RUN_ID         # the same Mermaid flowchart, with the current and visited states of a run coloured
deskil flow timeline RUN_ID... [-o FILE] [--open] [--json]  # a self-contained HTML timeline of one or more runs (default flow-timeline.html; `-o -` prints the HTML; --json prints the view data)
deskil flow export <flow.toml> [--lang en|ja]      # print the plain-skill text (dropped items to stderr)
deskil flow start <flow.toml> [--ref main]         # start a run, print the first step
deskil flow next <run-id> [--result <label>]       # report a result, print the next step
deskil flow status <run-id> [--show]               # where is this run? (also lists the notes); `--show` prints the current step again as `next` showed it (prompt, notes, choices, next command; `Flow complete.` for an ended run; needs the definition unchanged since the run advanced)
deskil flow note <run-id> "<text>"                 # append a timestamped mark to a running run (e.g. "calling code-review")
deskil flow stalls [RUN_ID...] [--json]            # count runs whose last note has no `next` after it, per state and skill
deskil flow progress --session ID --json           # the states and position of a session's runs, read-only
```

A definition may name the oldest engine it needs with `engine = ">=1.4"` (only `>=`, at the top level of the
root definition). An older `deskil` stops with a message to run `uv tool upgrade deskil`; without `engine` a
definition runs on any version.

A state may carry `run = ["cmd", "arg"]`; flow then runs it and shows the exit code and
output. Commands run only if the definition is identical to its copy at `--ref`
(default `main`); otherwise they are shown but not executed. This includes a plugin
installed from a marketplace: its directory is not a git repository, so the commands of
its flows are only shown, and the prompt tells the assistant to run them itself.
In a `run` argument, `${DEF_DIR}` is replaced by the directory of the definition file
(for example `"${DEF_DIR}/../../scripts/x.py"`); no other variable is expanded.

Run state is stored in `.flow/runs/` of the git root (of the working directory outside a repository)
(override with `--state-dir` or `FLOW_STATE_DIR`). In a repository with `.solo/config.toml`, the default is the solo
state directory instead (`$SOLO_STATE_DIR`, `[loop] state_dir`, or `<git common dir>/solo`). `next` locks the run (`flock` on `<run id>.lock`)
and fails at once if another process holds it; this works on macOS and Linux only (no locking on Windows). See
`plugins/feature-a/skills/review-loop/` for a complete example, and
`docs/superpowers/specs/2026-11-22-flow-engine-design.md` for the design (in Japanese).

Token usage per state comes from the Claude Code session log, found through `CLAUDE_CODE_SESSION_ID`
(recorded in the run at `start`); a run made outside Claude Code has no usage. When a run ends, the engine
saves the result to `<state-dir>/<run_id>/usage.json`. Use `usage --save` to write it for a run that is
still going or that ended before this feature existed. Claude Code may delete old session logs, so the saved
file is what survives; `usage` and `graph --usage` fall back to it when the log is gone. `gc` removes
`usage.json` together with the run.

`timeline` draws each visit to a state as a column on a time axis. The width of a bar is the time spent, and
its height is tokens per minute, so the area is the number of tokens. Hatched columns are time spent waiting
for a person (a gate). A dashed box is a step that used subagents: the step's own session is at the bottom
and each subagent is stacked on top while it ran. Tokens that cannot be known are shown as unknown. The page
is a single self-contained file (no network access needed), so it also opens offline. `usage.json` now holds
a `timeline` (per visit, with per-subagent usage), so the page can still be built after the session log is gone.
`timeline --json` prints the view data to stdout and ignores `-o`, and the per-run data of `usage --json`
now includes the `timeline` too.
A wait for a person inside a step (not a gate) is shown apart from the work: a question (`AskUserQuestion`) or a
plan approval (`ExitPlanMode`) is paired with its result in the session log, and the time between them is drawn
as a hatched column right after the step's bar. The bar's height then counts only the work time, the "waiting"
share of the run includes the column, and the tooltip and the table name the waiting time. The column is placed
after the work, not where the wait happened, and a step with subagents is not split (its tooltip only reports
the wait). A question that is still open in a running run counts up to now. Only questions asked in the run's own
session are covered, not those asked inside a subagent. A permission prompt for an ordinary tool leaves no mark in the log, so it cannot be told from a slow
command and stays in the bar. `usage.json` keeps the result as `wait_sec` per visit; one saved before this has
none and shows no wait.
The tooltip of a visit and of each subagent also lists the tools it called, as tool names with call counts
(for example `Bash 3 · Read 1`), most used first. Only names are recorded, never the command or file a call
used, so nothing from a prompt or a file reaches the page. A `usage.json` saved before this has no tool names
and shows none.
The limitations below (B-070 subagent-driven or concurrent runs, B-071 runs continued from another session)
apply to the timeline as well.

The driver of a run is the log (the session or one of its subagents) whose tool calls and results contain the
run id; its turns count as the main usage, and only the subagents it launched count as `sub_total`.

Limitations: usage is read from the session that started the run (and its subagents). Two runs active in
one session still count each other's subagent tokens. When no subagent is named in the driver's log, subagents
that started while the driver was working on the run are counted. A run continued from another session is
not counted after the switch, and `next` prints a warning.

## Backlog workflow

This repository keeps its backlog in `docs/backlog/`, one file per item (`docs/backlog/B-NNN.md`: TOML front matter
between `+++` lines, then markdown; acceptance criteria under `## Acceptance`). Each item has a state, a priority
`P1`-`P3` and optional dependencies. The `solo` skills drive it (see [Solo development](#solo-development)):

```
idea     develop an idea into todo items
prio     propose priorities, apply them after you approve
refine   compare approaches, record the decision (todo -> ready, or dropped)
impl     implement a ready item on a branch, review the change, open a pull request (never merges)
triage   review the rejected review findings and file the valid ones as items
loop     implement and merge the ready items one after another without asking
```

The skills call the `deskil solo` command so that ids, formats and moves are exact:

```
deskil solo list [--status ready]        # ordered by state, priority, id; marks blocked items
deskil solo show <ID>
deskil solo next-id                      # print the next free item id
deskil solo lint                         # check the items and the config
deskil solo schema                       # print the JSON Schema of .solo/config.toml
deskil solo set <ID> <key> <value>       # one front matter key
deskil solo archive                      # move done and dropped items to docs/backlog/archive/
deskil solo publish                      # carry backlog changes to the default branch through a merged PR
```

Run `deskil solo --help` for the other subcommands.

## Solo development

`solo` is the backlog workflow: it does not assume this repository's tools,
language or layout. Run the `init` skill once in a project. It writes `.solo/config.toml` (how to build,
test and lint; an optional container) and migrates an existing backlog into one file per item under
`docs/backlog/` (TOML front matter between `+++` lines, then markdown; acceptance criteria under
`## Acceptance`).

Editor support: `deskil solo schema` prints the JSON Schema of `.solo/config.toml`, so that Taplo (Even Better TOML in VS
Code) completes keys and warns about unknown keys, wrong types and out-of-range values. In your project, write it next to the
config, with the `deskil` version you use, and name it on the first line of `.solo/config.toml`:

```
deskil solo schema > .solo/config.schema.json
```

```toml
#:schema config.schema.json
```

Run the command again after updating `deskil`. The schema covers the structure only; `deskil solo lint` checks the rest.
(This repository commits the output as `shared/flow/solo.schema.json`, which `.taplo.toml` assigns to its config.)

Sensitive paths: `[security] sensitive_paths = ["shared/flow/", "plugins/*/hooks/", "plugins/*/skills/", "plugins/*/agents/"]` in `.solo/config.toml` lists globs (relative
to the project root; a trailing `/` means a directory) of the places where a change needs a security review. An unset key is an
empty list. Skills and agents are entry points of execution (a flow's `run` commands execute on the owner's machine, and
`SKILL.md`, prompts and agent files set the AI's instructions and permissions), so list them: otherwise a change of only
their `.md` files counts as a documentation change and gets no security review. A glob that matches no tracked file (`git ls-files`; untracked files do not count) is reported by
`deskil solo lint` as a warning and by `deskil solo security-signals` as a line starting with `note:` before the final
`run:`/`skip:` line, so that a typo does not silently disable it. A `note:` is only a warning: it never changes the verdict
or stops anything. The attack surface of this repository is described in `docs/attack-surface.md`.

Warning patterns: the security signals look at the added lines of a change with patterns chosen by the file extension. Built-in
languages: Python (`.py`, `.pyi`), TypeScript/JavaScript (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.mts`, `.cts`), Go (`.go`)
and Rust (`.rs`). Words that are risky in any language (`chmod`, `symlink`, `credential`, URLs, ...) apply to every file, also to
one with an unknown extension. A project adds patterns (it cannot replace the built-in ones) in `.solo/config.toml`:

```toml
[security.patterns.go]          # a built-in language: its extensions are known
strong = ['\bunsafe\.Pointer\b'] # regexes: always a signal
weak = ['\bos\.Chdir\b']         # regexes: a signal in loop mode, or together with another one

[security.patterns.java]        # a language that is not built in needs its extensions
extensions = [".java"]
strong = ['getRuntime\(\)\.exec']
```

`javascript` is an alias of `typescript`. `deskil solo lint` reports an invalid regex or a malformed table as an error.

Modules: a repository with several directories (modules) can say which module an item belongs to, with its own test / lint
commands and sensitive paths. Declare each module in `.solo/config.toml`, then list the modules of an item in its front
matter (one line, like every key):

```toml
[modules.api]
path = "services/api"                  # relative to the project root (no `..`)
test = "go test ./..."                 # optional; a string or { run = "...", image = "..." }
lint = "golangci-lint run"             # optional
sensitive_paths = ["auth/"]            # optional; globs relative to `path`

[modules.web]
path = "web"
test = "pnpm test"
```

```toml
modules = ["api", "web"]               # in the front matter of docs/backlog/B-NNN.md
```

- `modules` takes only names declared as `[modules.<name>]`; `deskil solo lint` reports any other name, and a value that is
  not an array of names. An item may belong to several modules. Items without `modules` and a config without `[modules]`
  work as before, with the top-level `[commands]` and `[security]`. There is still one `backlog_dir`, one order of
  priorities and `depends`, and the limits of the loop count the whole repository.
- `list`, `browse`, `board`, `stats` and `loop next` take `--module <name>`; an item of several modules shows up under each
  of them. `board --module` still reads the `depends` of an item from all items.
- `list --avoid-open-modules` hides the items that belong to a module of an item with an open implementation pull request
  (all modules of such an item count; items without modules are never hidden, and an open pull request whose item has no modules
  hides nothing). `loop next` always applies the same rule, and the `impl` flow picks with
  `list --origin --status ready --unblocked --avoid-open-modules`. When that leaves no candidate, nothing is picked: `loop next`
  stops (`no-ready`) and `impl` offers no item, until the open pull requests are merged.
- `list --origin` and `show --origin <ID>` run `git fetch origin` and read the items of origin's default branch, so a stale
  checkout does not offer an item that was already merged. Uncommitted backlog changes (also new items) are laid over them,
  except over an item that is `done` or `dropped` on origin; changes that are only committed locally are not read. The
  checkout is not changed. `list --origin` hides the items with an open implementation pull request, and `show --origin`
  prints the URL of that pull request. When `fetch` or `gh` fails, both stop with an error instead of showing local items.
  The `impl` flow uses them to pick and to plan.
- `deskil solo run <test|lint> [--item ID]` runs, for each module of the item that declares the command, that command in
  the `path` of the module (in the container with `-w /work/<path>` when an image is set). A module that does not declare it,
  and an item without modules, use the top-level `[commands]` once, in the project root. It stops at the first failure.
  Without `--item` it takes the item of the checked-out `solo/<ID>[-N]` branch; `build` is always the top-level one.
- `deskil solo security-signals [--item ID]` counts the `sensitive_paths` of the modules of the item (relative to the
  module's `path`) together with `[security] sensitive_paths`. Without `--item` it uses the checked-out item branch.

Categories: an item can have one category (security, performance, feature, ...) for filtering and counting. Write it in the
front matter (one key, one value) and, if the default list does not fit, declare the allowed names in `.solo/config.toml`:

```toml
[categories]
names = ["security", "performance", "feature", "bugfix", "refactor", "docs"]   # the default list
```

```toml
category = "security"                  # in the front matter of docs/backlog/B-NNN.md
```

- `category` takes only a name of `[categories] names` (without the table: the default list above); `deskil solo lint`
  reports any other value. An item without `category` is "uncategorized": it is not an error, and existing items need no change.
- `list`, `browse`, `board` and `stats` take `--category <name>`. `stats` adds a table with one row per category
  (and an `uncategorized` row) as soon as one item has a category, so the rows add up to the number of items.
- `deskil solo new --category <name>` and `deskil solo set <ID> category <name>` check the name too. `set <ID> category ""` removes the category.
  The `idea`, `full-review`, `design-review` and `triage` skills give each new item a category.
- `deskil solo loop start --category <name>` records the category in the run, and `loop next` then picks only the ready
  items of that category (every other condition is unchanged). A name that is not declared is refused by `loop start`.
  Without `--category` the loop picks from all items, as before.

Skill overrides: a project can add to or change one state of a solo skill without copying the plugin, with
`[skills.<skill>.<state>]` in `.solo/config.toml`. What it does not override follows the plugin when it is updated.

```toml
[skills.impl.review]
prompt_append = "Also check the migration scripts."   # added to the end of the plugin's prompt
max_visits = 3                                        # change the plugin's limit (1 to 100)

[skills.impl.plan]
prompt = "..."                                        # replace the whole prompt
prompt_base_sha256 = "<SHA-256 of the plugin's prompt you replaced>"
```

- Keys: `prompt_append`, `prompt`, `prompt_base_sha256` and `max_visits`; nothing else. `prompt` and `prompt_append` cannot be
  set together, and `prompt` needs `prompt_base_sha256` (the SHA-256 of the plugin's prompt text, UTF-8, without the final newline).
  When the plugin's prompt changes and the value no longer matches, `deskil solo lint` reports an error (with the new value)
  and starting a flow prints a warning; the replaced prompt is still used.
- Not overridable: a state with `run` or `delegate` takes no `prompt` or `prompt_append`; `max_visits` only changes a limit the
  state already has (it cannot be removed or added, and `on_exceed` stays); the `[security]` checks cannot be changed from here;
  states that come from an `include` cannot be overridden.
- `deskil solo lint` reports unknown skills, states and keys and out-of-range values. `deskil flow lint` and `dry-run` check the
  definition with the overrides applied. Unknown skills, unknown states and a stale `prompt_base_sha256` are checked against
  the solo plugin's definitions: `$CLAUDE_PLUGIN_ROOT`, the project's `plugins/solo`, the checkout `deskil` runs from or the
  Claude plugin cache, and, when none of these has it, the copy bundled with `deskil` (its version can differ from the plugin
  your agent runs, for example in opencode). Overrides that cannot be used stop the flow with an error. The flow engine (`flow.py`)
  does not know about solo: `deskil.py` applies the overrides when it reads a solo skill's definition.

Skills (each runs as a flow; install `solo@deskil` and start with `init`):

| Skill | What it does |
|---|---|
| `init` | Write `.solo/config.toml` and migrate an existing backlog. |
| `idea` | Develop an idea or a problem found on a real device into `todo` items (P2). |
| `prio` | Propose priorities (and merges or drops), apply them after you approve. |
| `refine` | Fast-forward the checkout (`deskil solo sync`), then compare approaches for the todo items of origin's default branch and make them `ready` with `## Acceptance` criteria (or drop or defer them). Items with an open implementation pull request are left out; for a named one it asks whether to close the pull request. |
| `impl` | Implement a ready item on `solo/<ID>`, check its criteria, open a pull request. It never merges. |
| `triage` | Turn the findings rejected during `impl` (`rejected/<ID>.md`) into new items. |
| `full-review` | Review the whole repository (or given paths) area by area (code, CI and build files, skills and flows, docs, config), then cross-check the areas for mismatches between guidance and implementation and for duplicated procedures, keep `docs/attack-surface.md` up to date, report what was and was not read, and turn the problems found into `todo` items after you approve the list (at most 15 per run). |
| `design-review` | Find design problems that a code review passes: write a throwaway design document (`.solo/cache/design-review.md`) from the source, have a reviewer that reads only that document look for contradictions, unnatural flow and complexity against the principles, verify the findings against the source and the decisions of the items, and turn them into `todo` items after you approve the list (at most 15 per run). |
| `loop` | Implement and merge ready items one after another without asking anyone (see [The loop](#the-loop)). |
| `wiki` | Keep the README short and put the detailed documentation in the project's GitHub wiki (see [The wiki](#the-wiki)). |

`init`, `idea`, `prio`, `refine`, `triage`, `full-review` and `design-review` leave their changes uncommitted in the working tree. Run
`deskil solo publish` to carry them to the default branch (it merges the pull request and deletes its work branch).

The main approval steps are gates: `deskil flow next` refuses to leave them without
`--approval "<your answer>"`, and the answer is kept in the run history. They are `confirm` of `prio`, `triage` and
`full-review`, `confirm` (and `confirm_principles`) of `design-review`, `options` of `refine`, the config, result and cleanup confirmations of `init`, and the first-run proposal and the
publish step of `wiki` (`deskil:flow-convert` has them too). A `loop` run of the wiki skill passes the fixed text
`loop.update_wiki=true`, the setting that agreed to publishing. The questions of `impl` in interactive mode are not gates,
because the same steps run unattended in `loop` mode.

The `deskil solo` command (update `deskil` first; `deskil solo --version` succeeds when it is new enough):

```
deskil solo next-id                  # next free id; also looks at origin branches
deskil solo new --title T [--priority P2] [--depends B-1,B-2] [--category C]  # create <ID>.md (todo) with the next id, never overwriting a file, and print the id; the body is a template in docs.language, written afterwards with Edit
deskil solo list [--status S] [--priority P] [--module M] [--category C] [--unblocked] [--avoid-open-modules] [--depends-on ID] [--all] [--archived] [--quiet] [--origin]   # --avoid-open-modules hides the items of the modules that the items of open impl pull requests belong to (items without modules are kept)
deskil solo show <ID> [--origin]
deskil solo browse [--status S] [--module M] [--category C]      # pick a title with fzf, read the item with treemd (else less, else plain) and return to the picker when the viewer closes; todo / ready by default; without fzf it prints `list` and exits non-zero
deskil solo board [--out PATH] [--archived] [--module M] [--category C]       # write one static HTML page (default .solo/cache/board.html): a lane per status, a card per item; click a card to read it; blocked items show the blocking ids; done / dropped are collapsed; items in archive/ are left out unless `--archived` is given
deskil solo stats [--archived] [--quiet] [--module M] [--category C]   # counts per status and priority; items in archive/ are not counted unless `--archived` is given
deskil solo set <ID> <key> <value>   # one front matter key; done / dropped also write `closed`
deskil solo depend <ID> add|remove <DEP>   # add or remove one dependency; checked like lint (missing item, itself, cycle); `set <ID> depends B-100,B-101` replaces all (comma separated, not an array)
deskil solo check <ID> <number>      # mark an acceptance criterion
deskil solo archive [--older-than DAYS]   # move done / dropped items to <backlog_dir>/archive/ (still read by show, next-id, depends, lint; list and board read it only with `--archived`, so `list --all` no longer shows archived items (breaking change: use `list --all --archived`); `set <ID> status todo` moves one back)
deskil solo pending                  # unchecked (manual) criteria of done items; `list` and `stats` end with a count when there are any (`--quiet` hides it); after trying one on a device, mark it with `check <ID> <n>`
deskil solo lint                     # items and config; exit 1 on problems
deskil solo schema                   # print the JSON Schema (draft-07) of .solo/config.toml
deskil solo doctor                   # check gh (2.50 or newer), git (2.23 or newer) and the OS; exit 1 when a tool is missing or too old, silent on success (init runs it first)
deskil solo run <build|test|lint> [--item ID]   # run the command from the config (in its container, if set); test / lint use the modules of the item
deskil solo publish [--include PATH]... [--title TEXT]   # backlog changes -> pull request -> merge
deskil solo status                   # changed files: `backlog ...` lines and `other ...` lines, or `clean`
deskil solo sync                     # fast-forward the checkout to origin's default branch; if that is not possible, change nothing and exit 1
deskil solo branch <ID>              # cut solo/<ID> (or solo/<ID>-N) from origin's default branch
deskil solo commit --message-file F [--follow-up]  # everything on the item branch as one commit (--follow-up: one more commit on top, keeps the history)
deskil solo pr <ID> --title-file F --body-file F   # push the item branch and open its pull request (never merges)
deskil solo security-signals [--mode loop]   # signals for impl's security review; the last line is run or skip
deskil solo review-signals [--run ID]   # does the loop run an independent review? the last line is run or skip
deskil solo diff                     # the whole change of the checked-out branch against origin's default branch (untracked files too; ignored files and the backlog not)
deskil solo push                     # push the checked-out solo/<ID> branch (checks the name, never forces)
deskil solo prs <ID> [--close N]     # the open implementation pull requests of an item; close one of them
deskil solo adopt-run <RUN_ID>       # move a flow run started before .solo/config.toml existed (solo:init) into the solo state directory
deskil solo rejected remove <ID>...  # remove processed rejected/<ID>.md files (only those)
deskil solo merge <ID> [--run ID] [--check-only]   # merge an implementation PR if every condition holds (--check-only: check, do not merge)
deskil solo loop start [--category C] [key=value ...] | next | fail <ID> --reason T | report   # the loop's run record and decisions
deskil solo loop mode [--run ID]    # print `merge` or `handoff` (from [loop] merge, fixed at loop start)
deskil solo loop finish              # leave the item branch: detach at origin's default branch (clean tree only)
deskil solo statusline [-- <cmd>]    # save the usage limit from the status line input
deskil solo areas build [PATH...] | next | done | skip --reason R | check | report   # full-review's review areas (.solo/cache/full-review-areas.toml); build also empties full-review-notes.md
deskil solo wiki sync | changed | pages | adopt <Page> | commit --message-file F | diff | push | enabled   # the project's wiki
```

`publish` does not switch your branch or touch other uncommitted work: it builds the change in a temporary
worktree of `origin/<default branch>` under `.solo/cache/`, pushes `solo/backlog-<time>`, opens a pull request
and merges it with `loop.merge_method` (`squash` by default), then deletes the work branch. On success it prints
`merged: <url>`; if the merge fails it prints an error with the pull request URL, never `merged`. It carries only the backlog directory,
`.solo/config.toml` (the config is always carried on purpose; the loop's merge check leaves it to the owner only for pull requests made by others) and `docs/attack-surface.md` (the memo that `full-review` writes); name other files with `--include`.
`--include` refuses `.github/workflows/`, `.github/actions/` and `.claude/`, and any path that contains them, such as `.` or `.github`: change those with a pull request made by hand. These protected paths are matched case-insensitively (`.Claude/` counts as `.claude/`), by the same rule in `--include`, in the refusal of `deskil solo merge` (which also covers `.solo/config.toml`) and in the security check, where a change of `.solo/config.toml` or `.claude/` is always a sensitive path. It then undoes the published changes in your tree and
fast-forwards it to `origin/<default branch>`, on any branch whose commits are all on `origin/<default branch>`
(a worktree's own branch, a branch after its merge, a detached HEAD). A branch with commits that are not there
keeps the diff, and `publish` says why. Exit codes: 0 done, 1 failure (the pull request is kept when
the merge is refused), 3 conflict (another branch changed the same file or id first; nothing is left behind,
so take a new id with `next-id` and run it again).

### The loop

`/solo:loop` takes the ready items one by one, in priority order. For each one it starts the `impl` flow in loop
mode in a subagent (a separate run per item, so the conversation does not grow), then runs `deskil solo merge`.
Nobody is asked anything. The loop stops, and reports what it merged and what failed, when:

- no ready item can be implemented (an item with an open `solo/<ID>` pull request, or one already tried in this run, is skipped);
- `loop.max_items` items were processed (at most 100);
- the deadline given to `loop start` (`max_minutes=N` or `until=HH:MM`) has passed;
- `loop.max_open_prs` implementation pull requests are open (earlier leftovers count);
- `loop.max_consecutive_failures` items failed in a row;
- the usage limit is low: less than `loop.min_remaining_5h` or `loop.min_remaining_weekly` percent is left, or `gh` or `git` fails;
- `loop.max_cost_usd` (a number of US dollars, unset by default: no limit) is reached: the estimated session cost has grown by that much since `loop start`.

`loop.max_cost_usd` is checked only by `loop next`, before an item starts (never in the middle of an implementation, so no pull request is left hanging).
The cost is the estimate that Claude Code keeps for the session (`cost.usd` of `session.measure`, priced at list prices), saved by the `solo` mod
next to the usage limit. It is an estimate and not a bill: inside a subscription's allowance nothing is charged, but the estimate still grows.
`loop start` records the session's total at that moment, and the limit is compared with the difference (the session total also holds the work done
before the loop). In Claude Code, the saved cost is used only when its `session_id` equals `CLAUDE_CODE_SESSION_ID` of the loop's session.
Without a saved cost (no mod, or a session without a cost ledger), with one older than 30 minutes, with one of another session, or with
no `CLAUDE_CODE_SESSION_ID` or no saved `session_id` (a file written before the mod update), the loop warns and runs on its other conditions.
The file is shared: when two sessions run the mod at once, the one that wrote last owns it, so the cost limit can switch on and off
between checks (it never reads another session's cost).
In opencode (nobody sets `CLAUDE_CODE_SESSION_ID` and the shell sets `OPENCODE_SESSION_ID`) the loop reads the cost from `opencode.db`
and the usage limit from `/api/experimental/usage/limits` instead (see [solo loop in opencode](#solo-loop-in-opencode)).

An `impl` run on its own (not under the loop) always has an independent review by a subagent that did not write the change:
it comes after the security review and before the acceptance check, gets only the diff and the acceptance criteria, and runs
once per run. In `loop` mode `impl` skips it, and the loop's own conditional review below takes its place.

Between the implementation and the merge, the loop can run an independent review by a subagent that did not write the change
(the author's own review in `impl` stays). It runs when `deskil solo security-signals` says `run` for the change, or when the change
has at least `loop.review_min_lines` changed lines (default 200; backlog files are not counted; `review_min_lines` can also be given
to `loop start`); any other change goes straight to the merge. The reviewer gets only the diff and the item's acceptance
criteria, and looks at correctness, safety, missing tests, compatibility, reach and whether each acceptance condition is met. The
implementation worker then adopts or rejects each finding: it fixes the adopted ones in a new commit on the pull request branch, and writes
the rejected ones in `rejected/<ID>.md`.

`deskil solo merge` checks every condition itself and merges only if all hold: every acceptance condition except `(manual)`
ones is marked, build, test and lint pass on the pull request's branch (the commands come from your config, not the branch's;
test and lint use the modules of the item like `deskil solo run`, read from the item on the default branch, so a pull request
cannot change them; an item that is not there counts as having none),
the pull request has no conflicts, and CI passes. `loop.require_ci` decides how CI is handled: `auto` (default), `always` or `never`.
When the pull request has required checks (branch protection), only those are waited for (`gh pr checks --required`), so a failing
optional check does not refuse the merge. Without required checks, `auto` waits for all checks when a workflow of the default branch
runs on `pull_request`, `always` waits for all checks anyway, and `never` does not wait at all (not even for required checks).
The wait is `loop.ci_appear_timeout` seconds (default 120) for the first check to appear, `loop.ci_timeout` seconds (default 1800) to finish.
CI that reports only through the status API is not read yet.
Each local build / test / lint command of the merge may run `loop.local_check_timeout` seconds (default 1800); a command that runs over
is killed with its children and the merge is refused. With several modules there is one test and one lint command per module, so the total time can be several times this limit. Only the end of its output is kept. The `git` and `gh` calls of the loop and merge
code have no terminal input and a limit of `loop.git_timeout` seconds (default 120; `push`, `fetch`, `clone`, `pull` and `ls-remote` get five times that).
A pull request that changes `.github/workflows/` or `.github/actions/` is refused unless `loop.allow_workflow_changes = true`.
A command from your config is often only an entry point (`task test`, `make lint`, `npm test`) whose real content is a file of
the repository, so a pull request could weaken its checks by editing that file. List such files in `[security] protected_paths`, for
example `protected_paths = ["Taskfile.yml", "pyproject.toml"]`: `merge` refuses a pull request that changes a listed path, and a
person reviews and merges it (`loop` records the item as failed with that reason). The entries are path prefixes from the
repository root, written without `./` and matched case-insensitively. Unlike `sensitive_paths`, they are not globs: an entry
with `*` is a config error. The default is an empty list, and the list is read from the
config of the default branch. This does not make the checks tamper-proof: a pull request can still weaken them through its own test
code (`tests/`, `conftest.py`), the pytest settings, or any file you did not list, such as a script that a listed file calls.
The merge is pinned to the commit that was checked. People and review bots are not waited for, and the marks on the acceptance
conditions are self-reported by the AI: only build, test, lint and CI are verified mechanically. With branch protection that
requires reviews the merge fails and the item is recorded as failed.

`deskil solo merge <ID> --check-only` runs the same checks, including the wait for CI, but never merges: on success it prints
`checked: <url>`, and a refusal is printed and recorded exactly as without the option (in the run given with `--run`, else the
latest one). With `--run ID`, a success is also recorded in that run: the ID and URL are added to `handed_over` (not to
`merged`), the item counts as processed (once, however often it is checked) and the count of failures in a row goes back to 0.
Without `--run`, a success changes no run record, so you can use it to check a pull request by hand. The check is refused when
the branch changed while it ran; a push after the check is not noticed, so look at the pull request again before you merge it.

`[loop] merge = "auto"` (default) merges as described above. With `merge = "never"` the loop does everything up to and including
the independent review, then runs `deskil solo merge <ID> --check-only --run <ID>` instead of merging, and goes on to the next item with the
pull request left open: a person reviews and merges it. The mode is fixed when `loop start` runs (`deskil solo loop mode` prints `merge` or
`handoff`), so a config change does not affect a running loop. `loop report` lists the handed-over pull requests with their URLs, and
`max_items` counts them. Because the loop never merges, you can require reviews with branch protection; a refused check is recorded as a failure as usual.
Items that depend on a handed-over item stay blocked until it is merged, and `max_open_prs` limits how many pull requests wait for a person.

A failed item becomes a draft pull request (if it has changes) with the reason as a comment, is left untouched (still `ready`, so the parked
pull request does not conflict with the default branch; its open pull request keeps `loop` from picking it again). A person
reviews and merges that pull request, or closes it and sets the item to `todo` or `dropped`. `loop start` refuses to begin when
the working tree has uncommitted changes. `loop start max_items=3 min_remaining_5h=10` overrides the numeric `[loop]` values
(`max_items`, `max_open_prs`, `max_consecutive_failures`, `min_remaining_5h`, `min_remaining_weekly`, `ci_appear_timeout`,
`ci_timeout`, `local_check_timeout`, `git_timeout`, `review_min_lines`) for that run only; they are kept in the run record, used by `loop next` and `merge`, and shown by `loop report`.
Other keys are rejected.
`loop start max_minutes=60` (1 to 10080 minutes from the start) and `loop start until=17:00` (local time, `HH:MM`; a time that
has already passed or is now means tomorrow) limit the wall-clock time of the run; with both, the earlier one wins. They are
arguments only, not `[loop]` keys. `loop start` prints the deadline with its date. From that time on `loop next` returns
`stop deadline: ...`; the item in progress is still finished (CI, merge and the wiki update), so the run can end later.
In `/solo:loop` you can also say it in words ("stop after an hour", "stop at 17:00").
The run record is kept outside the worktree (`$SOLO_STATE_DIR`, `[loop] state_dir`, or
`<git common dir>/solo/`). At its end the loop runs `deskil solo loop finish`: with a clean tree on an item branch (`solo/<ID>`),
it detaches at `origin/<default branch>` (this also works in a worktree, where another checkout holds the default branch), so that
the next `publish` starts from the current state. The merged item branches are kept.

The usage limit is saved by the `solo` plugin's mod at every `session.measure` (no setup; it needs Claude Code with mods). Where the mod is not loaded, it comes from the status line input instead: set the status line command to `deskil solo statusline -- <your current command>`
(it saves `rate_limits` and passes the input and output through). Without it the loop warns and ignores the limit.
The flows do their git and gh work through `deskil solo` (which checks the arguments itself), so the permissions that `init` lists
are only `deskil solo:*`, `deskil flow:*`, your build, test and lint commands and `Agent`: no rule for `git` or `gh`, and none
for `gh pr merge`. Allow-rules are not a security boundary, so set branch protection on the default branch (no direct pushes, no force
pushes; do not require reviews). The loop merges pull requests in your repository.

### The wiki

The `wiki` skill keeps the README as the entrance (the concept, how to install, a short way to use it) and writes the detailed
documentation to the project's GitHub wiki: `Home`, `Usage-*`, `Reference-*`, `Internals-*` and `_Sidebar`. The wiki is a separate git
repository (`<origin>.wiki.git`, or `[wiki] remote = "..."`), cloned into `.solo/cache/wiki/` by `deskil solo wiki sync`.

- A wiki exists only after its first page was created in the web UI (the repository's Wiki tab, "Create the first page"): the skill
  stops with that instruction when there is none. Wikis of private repositories need a GitHub Pro, Team or Enterprise plan.
- The pages that solo manages start with `<!-- solo:managed -->`. A page without it was written by a person and is never changed or
  deleted. The first page that the web UI creates (`Home`) is such a page: the skill asks before it takes it over (`deskil solo wiki adopt`).
- Link pages with `[text](wiki:Page-Name)`; `deskil solo wiki commit` turns that into the real address and refuses a link to a page that
  does not exist, a page name outside the list above, a symlink, and text that looks like a token or a private key.
- The commit records the source commit the pages describe (`.solo-baseline` in the wiki); the next run changes only the pages that the
  files changed since then affect.
- Pages are public as soon as they are pushed (in a public repository). A manual run shows the diff and asks before it pushes; with
  `[loop] update_wiki = true` the loop updates the wiki when it ends and pushes without asking (never for the first run: that needs a person).
  `impl` never touches the wiki.

## Development

```
task test   # pytest
task lint   # ruff
uv tool install --editable .   # make the installed `deskil` use this working tree
```

Without the editable install, the skills run the installed (released) engine, not the
`flow.py` you are editing.

## Notes

- Shared scripts (`backlog.py`, `common.sh`) are bundled into each plugin through **relative symlinks**
  (plugins are copied to a cache on install and cannot reference files outside their own directory).
- Symlinks require `core.symlinks` support: macOS / Linux only (Windows is not supported).
- Links must be relative and point inside this repository.
- Keep the executable bit on `shared/scripts/*`.

## Local test

```
/plugin marketplace add ./
/plugin install feature-a@deskil
```

Then check that `~/.claude/plugins/cache/` contains a real file (not a dangling link) for `scripts/common.sh`.
