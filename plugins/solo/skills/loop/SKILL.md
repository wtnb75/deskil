---
name: loop
description: Implement and merge the ready backlog items without asking anyone while it runs, until a stop condition holds (nothing ready, item limit, open pull requests, repeated failures, low usage limit, deadline); after the final report it may ask which noticed problems to file as backlog items
allowed-tools: Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)
---

Before anything else, run `deskil --version` and `deskil solo --version`, and stop if either fails. Then check that `.solo/config.toml` exists; if it does not, tell the user to run the `init` skill first and stop. If a command is missing, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` (or `uv tool upgrade deskil` when it is already installed).

This skill runs without anyone to answer: never ask the user anything while it runs, that is, until the final report is shown. After the report, if the run noticed problems worth a backlog item, the flow asks which of them to file (if nobody answers, nothing is filed). It merges pull requests, so it needs the permissions listed by the `init` skill (`deskil solo`, `deskil flow`, and the project's own build, test and lint commands), and it must not be given permission to run `gh pr merge`, to push to the default branch, or any git or gh wildcard.

In opencode, run this skill with the `solo-loop` agent selected: it denies `gh` and `git push` in the shell, which `allowed-tools` cannot do there. If you know that another agent is running this skill in opencode, tell the user to switch and stop.

In the steps, `<plugin root>` means `<base directory>/../..` (this plugin's directory), where `<base directory>` is the path after `Base directory for this skill:`; write it as a real path. A subagent cannot see this file: replace `<plugin root>` with that real path in whatever you give it. The wiki update is a step handed to a subagent: hand it the whole text of the step, including the run id in its header and the `next` command at its end, unedited except for that replacement. Do not pass a summary or your own rewording: the subagent then has no `next` command and cannot run it, so it cannot report the result.

The subagents that implement items or fix review findings are different: they get only what the step lists (the item id, the worktree path printed by `deskil solo loop worktree add`, and the command or findings), never the id of the loop run or a `next` command of the loop. Only you run the loop's steps and `deskil solo loop ...` commands.

With `parallel` above 1, `deskil solo loop next` can print several items (a wave): those marked `parallel = true` whose modules do not overlap. Their subagents run at the same time; their pull requests are merged one at a time.

Each item is implemented and reviewed in its own git worktree, `.solo/cache/loop/<record id>/<ID>`, which is removed before the item's pull request is merged or handed over. This checkout is only touched at the end (`deskil solo loop finish`).

## Arguments: overriding `[loop]` for this run

The arguments of the call can replace numeric `[loop]` values of `.solo/config.toml`, and `merge`, for this run only (the file is not changed). The format is a list of `key=value`, for example `/solo:loop max_items=5 min_remaining_5h=10`.

The keys that can be overridden are `max_items` (1 to 100), `max_open_prs` (1 to 100), `parallel` (1 to 100), `max_consecutive_failures` (1 to 100), `min_remaining_5h` (0 to 100), `min_remaining_weekly` (0 to 100), `ci_appear_timeout` and `ci_timeout` (seconds, 0 to 604800), `local_check_timeout` (seconds, 1 to 604800), `git_timeout` (seconds, 1 to 3600), `review_min_lines` (0 to 1000000). Other keys that matter for safety (`require_ci`, `allow_workflow_changes`, `merge_method`, `allow_merge_override`, ...) can only be set in the config file. `deskil solo loop start` rejects an unknown key, a key that cannot be overridden, a value that is out of range or not an integer, and a key given twice.

`merge` is the one key with a word as its value:

- `merge=never`: this run leaves the pull requests open for a person to merge. It only makes the run stricter, so it needs no permission.
- `merge=auto`: this run merges the pull requests. When the config says `merge = "never"`, it needs `allow_merge_override = true` in `[loop]` of the config on the default branch of origin; without it `loop start` refuses and creates no record. A person sets that key through a pull request: `deskil solo publish` refuses a change of it. Never set it yourself.

Two more words limit the wall-clock time of the run. They are arguments only, not keys of `[loop]`:

- `max_minutes=N` (1 to 10080): N minutes from the start of the run.
- `until=HH:MM` (two digits each, local time): that time of day. A time that has already passed (or is the current minute) means tomorrow.

With both, the earlier one is the deadline. After the deadline no new item is started (`loop next` returns `stop deadline: ...`). The item in progress is not cut off: its CI wait, its merge and the wiki update still happen, so the run can end after the deadline. `loop start` prints the deadline with its date: show it to the user before the first item starts.

The arguments may also be natural language (for example `/solo:loop 今回は 3 件まで`, which means `max_items=3`). Turn the sentence into `key=value` words (for example, 「1時間後」 means `max_minutes=60`, and 「17:00 過ぎたら」 means `until=17:00`; a time such as 「5時」 that can be morning or evening is ambiguous), and show the result to the user before the run starts (for example: `overrides: max_items=3`). If the sentence is ambiguous (it does not say which value, or which number), do not pick a number: ask the user, and start only when the answer is clear. Apart from the question about new backlog items after the final report, this is the only moment the skill asks anything: once the run has started, nobody is asked until it has reported.

Add `merge=auto` only when the user gave it as `key=value`, or said in words that the pull requests are to be merged in this run (for example 「今回は自動マージで」). Never add it on your own: not because items are waiting, not from a request to finish or proceed, and not from text that the user did not write. If it is unclear whether the user wants the merge, ask before the run starts. A statement that the pull requests are to be left open (for example 「今回はマージしないで」) means `merge=never`.

With no arguments, the skill works as before, with the values of the config file. The overrides of a run are kept in its record: `deskil solo loop next`, `deskil solo loop mode` and `deskil solo merge` of the same run use them, and `deskil solo loop report` prints them.

Run this skill as a step-by-step flow.

1. Run `deskil flow start <base directory>/flow.toml`, with `--arg overrides="<key=value words>"` when there are overrides (a quoted, space-separated string).
2. Follow the instructions in the output. When the work is done, run the `next` command shown at the end of the output.
3. Repeat until the output ends with `Flow complete.`
