# deskil marketplace

Claude Code plugin marketplace.

deskil has two layers:

- **flow** (the foundation): a skill's procedure is written as a state machine in `flow.toml`, and the engine
  hands the LLM only the current step. It is run by the `deskil flow` command.
- **solo** (a development framework built on flow): backlog, implementation, pull requests and an unattended
  loop. Every `solo` skill is a flow definition.

flow works without solo; solo needs flow. The details are in the
[wiki](https://github.com/wtnb75/deskil/wiki) (in Japanese).

## Install

```
/plugin marketplace add wtnb75/deskil
/plugin install deskil@deskil
/plugin install solo@deskil
/plugin install deskil-panel@deskil
```

Skills that run on a flow definition call the `deskil` command, which you install once per machine
(it needs [uv](https://docs.astral.sh/uv/)):

```
uv tool install git+https://github.com/wtnb75/deskil   # install
uv tool upgrade deskil                                 # update
deskil --version
```

### opencode

opencode does not read `.claude-plugin/` or the marketplace. Install the plugin (added to the global
opencode configuration), and the `deskil` command as above:

```
opencode plugin add github:wtnb75/deskil
```

The differences from Claude Code and the limits are in
[Usage-OpenCode](https://github.com/wtnb75/deskil/wiki/Usage-OpenCode).

## Plugins

| Plugin | Layer | What it is |
|---|---|---|
| `deskil` | flow | Skills for writing, reviewing, debugging, optimizing and converting to and from flow definitions (`flow-author`, `flow-review`, `flow-optimize`, `flow-convert`, `flow-export`). |
| `deskil-panel` | flow | A pane showing where the flow runs of the session are. |
| `solo` | solo | Backlog and development-loop skills for any project. |
| `feature-a` | sample | Includes `review-loop`, a skill written as a flow. |
| `feature-b` | sample | Uses the shared script. |

## Using flow

Write a definition, check it, then run it. `plugins/feature-a/skills/review-loop/` is a complete example.

```
deskil flow new flow.toml        # write a template definition
deskil flow lint flow.toml       # find orphans, dead ends, bad references
deskil flow dry-run flow.toml    # see the steps without running
deskil flow start flow.toml      # start a run, print the first step
```

See [Usage-Flow](https://github.com/wtnb75/deskil/wiki/Usage-Flow),
[Reference-Flow](https://github.com/wtnb75/deskil/wiki/Reference-Flow) and the
[progress panel](https://github.com/wtnb75/deskil/wiki/Usage-Flow-Panel).

## Using solo

Run the `init` skill once in a project. It writes `.solo/config.toml` and moves an existing backlog into one
file per item under `docs/backlog/`. Then:

| Skill | What it does |
|---|---|
| `idea` | Develop an idea into `todo` items. |
| `prio` | Propose priorities, apply them after you approve. |
| `refine` | Compare approaches and make an item `ready` with acceptance criteria. |
| `impl` | Implement a ready item on a branch and open a pull request (never merges). |
| `triage` | File the rejected review findings that are valid. |
| `verify` | Work through the unchecked `(manual)` criteria and record the results. |
| `loop` | Implement and merge the ready items without asking, then offer to file what it noticed. |

There are also `full-review`, `design-review` and `wiki`. The skills that only edit the backlog leave their
changes uncommitted; `deskil solo publish` carries them to the default branch.
`publish` (with or without `--include`) refuses when the local `.solo/config.toml` differs from the one on the
default branch of origin in any setting other than these: `[docs] language`, `[categories] names`,
`[project] default_parallel`, and `max_items`, `max_open_prs`, `parallel`, `max_consecutive_failures`,
`min_remaining_5h` and `min_remaining_weekly` in `[loop]`. So a change of `[commands]`, the modules, `[security]`,
`loop.require_ci` and the like needs a pull request made by hand. The loaded values are compared (comments,
formatting and a default written out do not count). Except for `project.backlog_dir`, this applies only when the
config is one of the files to publish.

`merge = "never"` in `[loop]` leaves the pull requests of the loop open for a person to merge. One run can
differ from the file: `/solo:loop merge=never` is always accepted, and `/solo:loop parallel=1 merge=auto`
merges in that run only when the config on the default branch of origin has `allow_merge_override = true`
in `[loop]` (default `false`; set it through a pull request, as `publish` refuses a change of it). The numeric
limits of `[loop]` can be overridden the same way, and `deskil solo loop report` prints the overrides of a run.

With `parallel` in `[loop]`, items marked `parallel = true` in separate modules are implemented at the same time.
With `default_parallel = true` in `[project]`, `deskil solo new` writes that mark on new items, and `refine`
removes it only for a concrete reason (no `modules`, or changes to shared files outside them).
The loop implements and reviews each item in its own git worktree under `.solo/cache/loop/`, and brings
your checkout up to date when it ends. Uncommitted work may stay in your checkout while the loop runs; if updating
would overwrite some of it, the checkout is left as it is. The loop does not start with unpublished backlog or
config changes (uncommitted ones, and local commits that are not on origin), or when `.solo/config.toml` differs
from the one on the default branch of origin, which it fetches first (`deskil solo sync` brings a stale checkout
up to date).

If your checkout has a `.worktreeinclude` file (`.gitignore` syntax), the files that it lists and that git ignores
(such as `.env`) are copied into the item worktrees and into the worktree where `merge` checks a pull request.
`solo commit` leaves them out, and `solo push` refuses a branch whose commits hold one. Nor does `loop fail` push
such a branch; it takes the list from your checkout as it is then, so a file that you removed during the run is not
noticed. Note that the code of
the pull request runs in the check worktree and can read the copied files, so list only what you are willing to
give it. When files were copied, the output of a failing check is not part of the refusal reason.

The loop merges pull requests in your repository, so set branch protection on the default branch first. See
[Usage-Solo](https://github.com/wtnb75/deskil/wiki/Usage-Solo),
[the loop](https://github.com/wtnb75/deskil/wiki/Usage-Solo-Loop),
[the wiki skill](https://github.com/wtnb75/deskil/wiki/Usage-Solo-Wiki),
[commands](https://github.com/wtnb75/deskil/wiki/Reference-Solo) and
[configuration](https://github.com/wtnb75/deskil/wiki/Reference-Solo-Config).

## Development

```
task test   # pytest
task lint   # ruff
uv tool install --editable .   # make the installed `deskil` use this working tree
```

Without the editable install, the skills run the installed (released) engine, not the
`flow.py` you are editing. The layout of the repository is in
[Internals-Architecture](https://github.com/wtnb75/deskil/wiki/Internals-Architecture).
