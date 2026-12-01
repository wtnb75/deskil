---
name: flow-optimize
description: Read the token usage of finished flow runs and the flow definition, then propose improvements (split a state, replace it with run, revisit loop limits); proposals only, no edits
allowed-tools: Bash(deskil --version), Bash(deskil flow:*)
---

Before anything else, run `deskil --version`. If the command is not found, tell the user to run `uv tool install git+https://github.com/wtnb75/deskil` and stop.

Find where a flow spends its tokens and propose changes to its definition.
Do not edit the definition: hand the accepted proposals to `flow-author`.
Every command below is run exactly as written.

## 1. Collect the data

1. Ask which definition (`flow.toml`) to look at and which finished runs to use.
   List the runs with `deskil flow runs`. Prefer several runs of the same definition:
   one run shows one path, and a single outlier can look like a trend.
2. Run `deskil flow usage <run_id>... --json`. The per-run data gives, for each state, the visits and the
   tokens (`input`, `cache_create`, `cache_read`, `output`), `turns`, `tool_calls` and
   `sub_total` (tokens spent by subagents). The aggregate over several runs gives, for each state,
   the mean visits, the mean, min and max of the total tokens, and the mean output tokens;
   read the per-run data when you need the other columns.
3. If a run has no usage (it was made outside Claude Code, or its log is gone and it was never saved),
   say so, leave it out, and continue with the others. Never invent numbers.
4. Run `deskil flow graph <flow.toml> --usage <run_id>...` to see the same data on the transition graph.
5. Run `deskil flow lint <flow.toml>` and read the definition itself, so that each proposal fits its transitions.

## 2. Find the costly spots

Rank the states by total tokens (include `sub_total`) and look at these, in order:

| signal | what to check |
|---|---|
| one state holds a large share of all tokens | does it do several jobs? is its prompt long, or does it read a lot of files? |
| many `tool_calls` for work that has one fixed command | can a `run` state do it without the LLM? |
| a loop with a high visit count | does `max_visits` match what the runs needed? does `on_exceed` send the run somewhere sensible? |
| a high `cache_create` next to a low `cache_read` | the prompt prefix changes between visits; is something volatile placed early? |
| large `sub_total` | is the delegated work needed, and does the subagent prompt limit what it reads? |
| a state with almost no tokens | is it dead weight that can be merged into its neighbour? |

Report a spot only when the numbers support it. If only one run is available, mark every proposal as low confidence.

## 3. Write the proposals

Give a table, ordered by expected saving. For each row:

- the state and its numbers (share of the total, visits, tokens);
- the problem, in one sentence;
- the change: split the state, replace it with `run`, change `max_visits` or `on_exceed`, shorten or reorder the prompt, or merge states;
- the expected effect and the risk (what could break, which `when` or `choices` would change);
- the confidence, from the number of runs behind it.

Do not propose a change that the numbers do not point at, and do not widen the scope to a redesign.

## 4. Hand over

Ask the user which proposals to accept. Pass the accepted ones to `flow-author`, which edits the
definition and checks it with `deskil flow lint` and `deskil flow dry-run`.
After the change, run the flow again and compare the new `deskil flow usage` with the old one.
