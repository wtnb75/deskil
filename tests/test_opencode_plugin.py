import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    assert lines and lines[0] == "---"
    end = lines.index("---", 1)
    return dict(line.split(": ", 1) for line in lines[1:end] if ": " in line)


def run_plugin():
    script = r"""
import plugin from './server/index.mjs';
const added = [];
const agents = {};
const rpcs = [];
const ctx = {
  rpc: {
    register(definition, handlers) {
      rpcs.push({ id: definition.id, methods: Object.keys(handlers), definition });
      return { dispose() {} };
    }
  },
  agent: {
    transform(fn) {
      const draft = {
        update(id, mutate) {
          agents[id] ??= { permissions: [] };
          mutate(agents[id]);
        }
      };
      fn(draft);
    }
  },
  skill: {
    transform(fn) {
      const draft = { add(item) { added.push(item); } };
      fn(draft);
    }
  }
};
await plugin.setup(ctx);
console.log(JSON.stringify({ skills: added, agents, rpcs }));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def run_node(script: str, env: dict[str, str] | None = None) -> dict:
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return json.loads(proc.stdout)


def expected_skill_files():
    files = []
    for base in ("plugins/deskil/skills", "plugins/solo/skills"):
        for skill_dir in sorted((ROOT / base).iterdir()):
            if not skill_dir.is_dir():
                continue
            name = skill_dir.name
            if name == "flow-optimize":
                continue
            files.append(skill_dir / "SKILL.md")
    return files


def test_package_exports_server():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert pkg["type"] == "module"
    # The server entry is exported as ./server.
    exports = pkg.get("exports", {})
    assert exports.get("./server") == "./server/index.mjs"
    # Also expose as main/module-friendly default entry.
    assert pkg.get("main") in {"./server/index.mjs", "server/index.mjs"}


def expected_skill_id(skill_md: Path) -> str:
    name = skill_md.parent.name
    rel = skill_md.relative_to(ROOT).as_posix()
    return f"solo-{name}" if rel.startswith("plugins/solo/skills/") else name


def test_plugin_registers_expected_skills():
    added = run_plugin()["skills"]
    by_id = {item["id"]: item for item in added}

    expected = expected_skill_files()
    assert len(added) == len(expected)
    assert set(by_id) == {expected_skill_id(p) for p in expected}
    assert "flow-optimize" not in by_id
    assert "solo-loop" in by_id

    for skill_md in expected:
        item = by_id[expected_skill_id(skill_md)]
        fm = frontmatter(skill_md.read_text(encoding="utf-8"))
        assert item["name"] == fm["name"]
        assert item["description"] == fm["description"]
        assert Path(item["path"]) == skill_md.resolve()
        assert Path(item["path"]).is_file()
        # content should be the SKILL.md body/content as registered
        assert fm["name"] in item["content"]


def test_only_solo_skills_get_the_solo_prefix():
    by_id = {item["id"]: item for item in run_plugin()["skills"]}
    for skill_md in expected_skill_files():
        name = skill_md.parent.name
        rel = skill_md.relative_to(ROOT).as_posix()
        if rel.startswith("plugins/solo/skills/"):
            assert f"solo-{name}" in by_id
            assert by_id[f"solo-{name}"]["name"] == name
        else:
            assert name in by_id
            assert f"solo-{name}" not in by_id


WORKERS = {
    "solo:impl-worker": "impl-worker",
    "solo:fix-worker": "fix-worker",
    "solo:wiki-worker": "wiki-worker",
}


def denied(agent) -> set[tuple[str, str]]:
    return {
        (rule["action"], rule["resource"])
        for rule in agent["permissions"]
        if rule["effect"] == "deny"
    }


def test_plugin_registers_only_the_loop_agents():
    agents = run_plugin()["agents"]
    assert set(agents) == {"solo-loop", *WORKERS}
    assert agents["solo-loop"]["mode"] == "primary"
    for agent_id, stem in WORKERS.items():
        text = (ROOT / "plugins/solo/agents" / f"{stem}.md").read_text(encoding="utf-8")
        head, body = text.split("\n---\n", 1)
        assert agents[agent_id]["mode"] == "subagent"
        assert agents[agent_id]["system"] == body.strip()
        fm = frontmatter(head + "\n---\n")
        assert agents[agent_id]["description"] == fm["description"]


def test_loop_agents_deny_gh_and_git_push():
    agents = run_plugin()["agents"]
    shell = {("shell", "gh *"), ("shell", "git *push*")}
    ask = {("question", "*"), ("subagent", "*")}
    assert denied(agents["solo-loop"]) == shell
    # Only the loop itself merges and drives its record: a worker must not.
    merge = {
        ("shell", f"deskil solo {where}{command}*")
        for where in ("", "-C* ")
        for command in ("merge", "publish", "review-signals")
    }
    # with -C the loop's subcommands are spelled out: `--mode loop` must stay allowed
    merge.add(("shell", "deskil solo loop*"))
    merge |= {
        ("shell", f"deskil solo -C* loop {command}*")
        for command in [
            "start",
            "next",
            "fail",
            "note",
            "report",
            "mode",
            "finish",
            "worktree",
            "review-state",
        ]
    }
    for agent_id in WORKERS:
        assert denied(agents[agent_id]) == shell | ask | merge


def test_package_ships_the_agent_definitions():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert "plugins/solo/agents" in pkg["files"]


def test_package_exports_tui_and_rpc():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    exports = pkg["exports"]
    assert exports["./server"] == "./server/index.mjs"
    assert exports["./tui"] == "./tui/index.tsx"
    assert exports["./rpc"] == "./rpc/index.mjs"
    assert (ROOT / exports["./tui"]).is_file()
    assert (ROOT / exports["./rpc"]).is_file()
    assert {"tui", "rpc"} <= set(pkg["files"])
    peers = pkg["peerDependencies"]
    assert {"@opentui/core", "@opentui/solid", "solid-js"} <= set(peers)


def _fake_deskil(tmp_path: Path) -> Path:
    bindir = tmp_path / "fake-deskil-bin"
    bindir.mkdir()
    script = bindir / "deskil"
    script.write_text(
        f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_DESKIL_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\\n")
session = args[args.index("--session") + 1] if "--session" in args else None
if session == "ses-fail":
    sys.stderr.write("boom\\n")
    sys.exit(1)
run1 = {{"run_id": "r1", "name": "impl", "current": "plan", "status": "running"}}
run2 = {{"run_id": "r2", "name": "idea", "current": "work", "status": "ended"}}
runs = {{"ses-parent": [run1], "ses-child": [run1, run2]}}.get(session, [])
print(json.dumps({{"schema": 1, "runs": runs}}))
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return bindir


def test_server_registers_progress_rpc_and_merges_sessions(tmp_path):
    bindir = _fake_deskil(tmp_path)
    log = tmp_path / "calls.jsonl"
    script = r"""
import plugin from './server/index.mjs';
const regs = [];
const ctx = {
  location: { directory: process.env.FAKE_PLUGIN_CWD },
  rpc: {
    register(definition, handlers) {
      regs.push({ definition, handlers });
      return { dispose() {} };
    },
  },
  agent: { transform(fn) { fn({ update() {} }); } },
  skill: { transform(fn) { fn({ add() {} }); } },
};
await plugin.setup(ctx);
const reg = regs.find((r) => r.definition.id === 'deskil.progress');
if (!reg) throw new Error('deskil.progress was not registered');
const input = reg.definition.methods.progress.input;
const result = await reg.handlers.progress(
  { sessionIDs: ['ses-parent', 'ses-child', 'bad/id'] },
  { signal: undefined },
);
let failed = null;
try {
  await reg.handlers.progress({ sessionIDs: ['ses-fail'] }, {});
} catch (error) {
  failed = error instanceof Error ? error.message : String(error);
}
console.log(JSON.stringify({
  ids: regs.map((r) => r.definition.id),
  methods: Object.keys(reg.handlers),
  inputRequired: input.required,
  result,
  failed,
}));
"""
    got = run_node(
        script,
        env={
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_DESKIL_LOG": str(log),
            "FAKE_PLUGIN_CWD": str(tmp_path),
        },
    )
    assert got["ids"] == ["deskil.progress"]
    assert got["methods"] == ["progress"]
    assert got["inputRequired"] == ["sessionIDs"]
    assert got["result"] == {
        "schema": 1,
        "runs": [
            {"run_id": "r1", "name": "impl", "current": "plan", "status": "running"},
            {"run_id": "r2", "name": "idea", "current": "work", "status": "ended"},
        ],
    }
    assert "ses-fail" in got["failed"]
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls == [
        ["flow", "progress", "--session", "ses-parent", "--json"],
        ["flow", "progress", "--session", "ses-child", "--json"],
        ["flow", "progress", "--session", "ses-fail", "--json"],
    ]


def test_opencode_package_exposes_tui_tsx():
    package = json.loads((ROOT / "package.json").read_text())
    assert package["exports"]["./tui"] == "./tui/index.tsx"
    assert "tui" in package["files"]
    assert "shared/panel" in package["files"]
    assert (ROOT / "tui" / "index.tsx").is_file()


def test_tui_registers_sidebar_panel_and_slash_command(tmp_path):
    package_dir = tmp_path / "node_modules" / "@opentui" / "solid"
    package_dir.mkdir(parents=True)
    (package_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "@opentui/solid",
                "type": "module",
                "exports": {
                    "./jsx-runtime": "./jsx-runtime.js",
                    "./jsx-dev-runtime": "./jsx-dev-runtime.js",
                },
            }
        )
    )
    (package_dir / "jsx-runtime.js").write_text(
        "export const jsx = (type, props) => ({ type, props });\n"
        "export const jsxs = jsx;\n"
        "export const Fragment = 'Fragment';\n"
    )
    (package_dir / "jsx-dev-runtime.js").write_text(
        "export const jsxDEV = (type, props) => ({ type, props });\n"
        "export const Fragment = 'Fragment';\n"
    )
    built = tmp_path / "tui.mjs"
    built_result = subprocess.run(
        [
            "bun",
            "build",
            str(ROOT / "tui" / "index.tsx"),
            "--outfile",
            str(built),
            "--external",
            "@opentui/solid/jsx-runtime",
            "--external",
            "@opentui/solid/jsx-dev-runtime",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert built_result.returncode == 0, built_result.stderr

    script = r"""
import plugin from './tui.mjs';

const sidebarSlots = [];
const panelSlots = [];
const layers = [];
const opened = [];
const calls = [];
const theme = {
  text: {
    base: '#base',
    muted: '#muted',
    accent: { base: '#accent' },
    feedback: {
      error: { base: '#error' },
      warning: { base: '#warning' },
      success: { base: '#success' },
    },
  },
};
const sessions = {
  'ses-parent': { location: { directory: '/workspace/project' } },
};
const families = { 'ses-parent': ['ses-child'] };
const ctx = {
  location: { directory: '/fallback/project' },
  app: { version: 'test', channel: 'test' },
  theme,
  client: {
    rpc(definition) {
      return {
        async progress(input, options) {
          calls.push({ id: definition.id, input, options: options ?? null });
          if (input.sessionIDs.includes('ses-fail')) throw new Error('progress failed');
          const states = [
            { id: 'plan', group: null, visits: 1, spent: 60, max_visits: null, gate: false, end: false, next: [] },
            {
              id: 'review',
              group: null,
              visits: 1,
              spent: null,
              max_visits: null,
              gate: true,
              end: false,
              next: [
                { label: 'pass', goto: 'done' },
                { label: 'fail', goto: 'plan' },
              ],
            },
            { id: 'done', group: null, visits: 0, spent: null, max_visits: null, gate: false, end: true, next: [] },
          ];
          const run = (run_id, name, status, current, runStates) => ({
            run_id,
            definition: `/x/${name}/flow.toml`,
            name,
            status,
            started_at: null,
            updated_at: '2026-12-24T00:00:00.000Z',
            current,
            current_since: null,
            definition_state: 'ok',
            states: runStates,
          });
          const all = [
            run('r1', 'impl', 'running', 'review', states),
            run('r2', 'idea', 'ended', 'plan', []),
            run('r3', 'wiki', 'running', 'check', [
              { id: 'check', group: null, visits: 0, spent: null, max_visits: null, gate: false, end: false, next: [] },
            ]),
          ];
          return { schema: 1, runs: input.sessionIDs.includes('ses-child') ? all : all.slice(0, 1) };
        },
      };
    },
  },
  data: {
    session: {
      get(id) { return sessions[id]; },
      family(id) { return families[id] ?? []; },
    },
  },
  ui: {
    slot(claim) {
      (claim.append === 'sidebar.content' ? sidebarSlots : panelSlots).push(claim);
      return () => {};
    },
    panel: { open(name) { opened.push(name); return true; } },
  },
  keymap: { layer(factory) { layers.push(factory()); } },
  storage: {
    memory(key, { initial }) {
      const state = { ...initial };
      return [state, (mutate) => { mutate(state); }];
    },
  },
};

function flatten(node) {
  if (node == null || node === false || node === true) return [];
  if (Array.isArray(node)) return node.flatMap(flatten);
  if (typeof node === 'function') return flatten(node());
  if (typeof node === 'string' || typeof node === 'number') return [{ text: String(node), fg: null }];
  if (node.type === 'box') return flatten(node.props.children);
  if (node.type === 'text') {
    const children = node.props.children;
    const value = typeof children === 'function' ? children() : children;
    return [{ text: flatten(value).map((part) => part.text).join(''), fg: node.props.fg }];
  }
  return [];
}

const cleanup = await plugin.setup(ctx);
const sidebar = sidebarSlots[0];
const panel = panelSlots[0];
if (!sidebar || !panel) throw new Error('slots were not registered');

const first = sidebar.render({ sessionID: 'ses-parent' });
const beforeRefresh = flatten(first);
await new Promise((resolve) => setTimeout(resolve, 20));
const afterRefresh = flatten(first);

const panelElement = panel.render({
  name: 'deskil.panel',
  sessionID: 'ses-parent',
  width: 80,
  bodyRows: 20,
  presentation: 'panel',
  focused: true,
});
const panelText = flatten(panelElement);
const other = panel.render({ name: 'other.panel', sessionID: 'ses-parent' });

const fallbackElement = sidebar.render({ sessionID: 'ses-other' });
await new Promise((resolve) => setTimeout(resolve, 20));
const fallbackText = flatten(fallbackElement);

const errorElement = sidebar.render({ sessionID: 'ses-fail' });
await new Promise((resolve) => setTimeout(resolve, 20));
const errorText = flatten(errorElement);
const errorPanelElement = panel.render({
  name: 'deskil.panel',
  sessionID: 'ses-fail',
  bodyRows: 20,
});
await new Promise((resolve) => setTimeout(resolve, 20));
const errorPanelText = flatten(errorPanelElement);

const cmd = layers.flatMap((layer) => layer.commands ?? []).find((c) => c.slash?.name === 'deskil-panel');
if (!cmd) throw new Error('slash command was not registered');
await cmd.run();
if (typeof cleanup === 'function') await cleanup();
console.log(JSON.stringify({
  sides: sidebarSlots.map((s) => s.append).concat(panelSlots.map((s) => s.append)),
  slash: cmd.slash.name,
  opened,
  calls,
  beforeRefresh,
  afterRefresh,
  panelText,
  fallbackText,
  errorText,
  errorPanelText,
  other: other ?? null,
}));
"""
    harness = tmp_path / "harness.mjs"
    harness.write_text(script)
    result = subprocess.run(
        ["bun", str(harness)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    got = json.loads(result.stdout)

    assert got["sides"] == ["sidebar.content", "session.panel"]
    assert got["slash"] == "deskil-panel"
    assert got["opened"] == ["deskil.panel"]
    assert got["other"] is None

    assert got["calls"] == [
        {
            "id": "deskil.progress",
            "input": {"sessionIDs": ["ses-parent", "ses-child"]},
            "options": {"location": {"directory": "/workspace/project"}},
        },
        {
            "id": "deskil.progress",
            "input": {"sessionIDs": ["ses-other"]},
            "options": {"location": {"directory": "/fallback/project"}},
        },
        {
            "id": "deskil.progress",
            "input": {"sessionIDs": ["ses-fail"]},
            "options": {"location": {"directory": "/fallback/project"}},
        },
    ]

    assert got["beforeRefresh"] == [
        {"text": "No flow runs in this session.", "fg": "#muted"},
    ]
    assert got["afterRefresh"] == [
        {"text": "impl  running", "fg": "#base"},
        {"text": "✓ plan  1m", "fg": "#success"},
        {"text": "▶ review  waiting for approval", "fg": "#warning"},
        {"text": "    pass → done", "fg": "#base"},
        {"text": "    fail → plan", "fg": "#base"},
        {"text": "  done", "fg": "#base"},
        {"text": "also running: wiki — check", "fg": "#base"},
    ]
    assert got["afterRefresh"] == got["panelText"]
    assert got["panelText"] == [
        {"text": "impl  running", "fg": "#base"},
        {"text": "✓ plan  1m", "fg": "#success"},
        {"text": "▶ review  waiting for approval", "fg": "#warning"},
        {"text": "    pass → done", "fg": "#base"},
        {"text": "    fail → plan", "fg": "#base"},
        {"text": "  done", "fg": "#base"},
        {"text": "also running: wiki — check", "fg": "#base"},
    ]
    assert got["fallbackText"][2] == {
        "text": "▶ review  waiting for approval",
        "fg": "#warning",
    }
    assert got["errorText"] == [
        {"text": "progress failed", "fg": "#muted"},
    ]
    assert got["errorText"] == got["errorPanelText"]


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        (
            "deskil solo -C '/w/.solo/cache/loop/r/B-1' security-signals --mode loop",
            True,
        ),
        ("deskil solo security-signals --mode loop", True),
        ("deskil solo -C '/w/.solo/cache/loop/r/B-1' run test", True),
        ("deskil solo -C '/w' loop next --run r", False),
        ("deskil solo loop fail B-1", False),
        ("deskil solo review-signals", False),
        ("deskil solo review-signals --run r", False),
        ("deskil solo -C '/w' review-signals", False),
        ("deskil solo -C '/w' review-signals --run r", False),
    ],
)
@pytest.mark.parametrize("agent_id", WORKERS)
def test_the_worker_rules_match_the_loop_commands_only(agent_id, command, allowed):
    assert shell_denies(agent_id, command) is not allowed


@pytest.mark.parametrize(
    "command",
    ["deskil solo review-signals --run r", "deskil solo -C '/w' review-signals"],
)
def test_the_loop_agent_may_run_review_signals(command):
    assert not shell_denies("solo-loop", command)


def shell_denies(agent_id: str, command: str) -> bool:
    return any(
        fnmatch.fnmatchcase(command, resource)
        for action, resource in denied(run_plugin()["agents"][agent_id])
        if action == "shell"
    )
