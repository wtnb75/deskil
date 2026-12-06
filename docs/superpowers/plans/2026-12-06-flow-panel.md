# フロー進捗パネル Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude Code で deskil のフローを実行中、会話の横のパネルに全ステートの一覧と現在地を出す。

**Architecture:** エンジンに読み取り専用の `deskil flow progress` を足し、定義の解釈を閉じ込めて JSON を出す。新しいプラグイン `plugins/deskil-panel/` の mod がその JSON を取得して描く。表示の組み立ては純粋関数（`hooks/model.ts`）、取得と開閉はフック（`hooks/register.tsx`）に分ける。

**Tech Stack:** Python 3.11+（標準ライブラリのみ）、pytest、TypeScript/TSX（Claude Code の関数フック、確認した版は 2.1.337）。

**Spec:** `docs/superpowers/specs/2026-12-03-flow-panel-design.md`

## Global Constraints

- エンジンは Python 3.11 以上、標準ライブラリのみ。版は `1.0.0` → `1.1.0`。
- `progress` は読み取り専用。実行ファイル、ロック、ディレクトリを作らず、変更しない。定義の `run` コマンドを実行しない。
- `flow.toml` に表示専用のキーを足さない。割合（%）を出さない。
- パネルは Claude の実行を止めず、ツールの結果を変えない。
- `README.md`、コードのコメント、ログ、画面の文言は英語。
- mod は `plugins/deskil-panel/` に直接作る。`~/.claude/dev-mods/` には書かない（作業ディレクトリの外）。開発中の読み込みは `claude --plugin-dir plugins/deskil-panel`。
- mod の API は plugin-authoring スキルが書き出す型定義（`claude-code.d.ts`）を正とする。mod を書く前にこのスキルを読み込む。
- `plugin.json` に `version` を書かない（このリポジトリの流儀）。
- 検証コマンドは 1 回の Bash 呼び出しに 1 つ。

## Review Focus

1. `--session ""` で呼ぶ → `session_id` が空の古い実行にも一致しない（Task 1）。
2. 実行ファイルが UTF-8 でない、`history` の型がおかしい → その実行だけ飛ばし、ほかは出る（Task 1）。
3. ペインの行数が極端に少ない、ステートが多い → 現在地の行は必ず見える（Task 2）。
4. `changed` で現在のステートが定義から消えた → 落ちずに、現在地を先頭に出す（Task 2）。
5. `deskil` が返ってこない、出力が JSON でない → 1 行のエラーになり、元の Bash の結果は変わらない（Task 3）。

---

### Task 1: エンジンの `progress` サブコマンド

**Files:**
- Modify: `shared/flow/flow.py`（`_expand_level`、`State`、`load_definition`、`_scan_runs` 付近、`_build_parser`、`main`）
- Modify: `tests/test_deskil_cli.py`、`tests/test_packaging.py`、`tests/test_engine_version.py`（版）
- Create: `tests/test_progress.py`

**Interfaces:**
- Produces: `State.group: str | None = None`
- Produces: `progress_data(session_id: str, state_dir: Path) -> dict`
- Produces: CLI `deskil flow progress --session ID --json [--state-dir DIR]`（`--session` と `--json` は必須）
- Produces: JSON は設計書の `schema: 1` の形。`started_at` と `current_since` は、記録がなければ `null`

**決めたこと:**
- `group` は ID を `__` で分割して求めない（通常の ID にも `__` は使える）。`_expand_level` のルート階層（`is_sub` が偽）で、取り込んだステートに内部キー `_group` = include ステートの ID を付ける。入れ子の include も最上位の ID になる。
- `definition_state` は専用に判定する。`load_definition` が `FlowError` か `OSError` を出したら `missing`、ハッシュが違えば `changed`、同じなら `ok`。`_definition_mark` は読み込み失敗を「changed」にするので使わない。
- 一致の条件は、`session_id` が空でなく、`run.session_id` か `history[*].session_id` に等しいこと。
- `_scan_runs` を新しい順に使う。`run` が `None` のもの、および読み出しで `ValueError` / `TypeError` / `AttributeError` が出るものは飛ばす。非 UTF-8 の実行ファイルは現状 `load_run` から `UnicodeDecodeError` が漏れるので、`load_run` で「corrupt」の `FlowError` にする。
- `updated_at` はファイルの mtime を `started_at` と同じ書式（ローカル時刻、ミリ秒の ISO 8601）にする。
- `next`: choices は `{label, goto}` の列、`goto` だけなら `label: null` の 1 件、終端は `[]`。
- `usage` と `_save_usage_on_end` の経路は呼ばない。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_progress.py`（定義は `write_def` で書く。ルートは `a`（choices: `again`→`my__w`、`go`→`sub`）、`my__w`（`goto="a"`、`max_visits=2`、`on_exceed="e"`）、`sub`（`include="part.toml"`、`exits={done="g"}`）、`g`（`gate=true`、`goto="e"`）、`e`（終端）。`part.toml` は `p` → `inner`（`include="leaf.toml"`、`exits={ok="done"}`）、`done` 終端。`leaf.toml` は `q` → `ok` 終端）。

```python
def test_states_follow_definition_order_with_groups(flow, env, session):
    rid = start(flow, env)
    [run] = flow.progress_data("s1", env[1])["runs"]
    assert [(s["id"], s["group"]) for s in run["states"]] == [
        ("a", None), ("my__w", None), ("sub__p", "sub"),
        ("sub__inner__q", "sub"), ("g", None), ("e", None)]
    assert (run["run_id"], run["name"], run["status"], run["current"]) == (
        rid, env[0].parent.name, "running", "a")
    assert run["definition_state"] == "ok"

def test_state_fields(flow, env, session):
    # a.next == [{"label": "again", "goto": "my__w"}, {"label": "go", "goto": "sub__p"}]
    # my__w.next == [{"label": None, "goto": "a"}], max_visits == 2, visits == 0
    # g.gate is True; e.end is True and e.next == []

def test_matches_a_session_that_only_ran_next(flow, env, monkeypatch):
    # start under "s1", next under "s2": both ids list the run, "s3" lists nothing
    # current_since == history[-1]["at"]

def test_empty_session_matches_nothing(flow, env):
    start(flow, env)  # no CLAUDE_CODE_SESSION_ID: session_id == ""
    assert flow.progress_data("", env[1]) == {"schema": 1, "runs": []}

def test_missing_timestamps_are_null(flow, env, session):
    # set started_at to "" in the saved file: started_at is None and current_since is None

@pytest.mark.parametrize("edit,expected", [("prompt", "changed"), ("lint_error", "missing"), ("delete", "missing")])
def test_definition_state(flow, env, session, edit, expected):
    # changed: states come from the current definition; missing: states == []

def test_runs_are_newest_first(flow, env, session):
    # two runs, os.utime to fix the order; updated_at parses with datetime.fromisoformat

def test_corrupt_run_files_are_skipped(flow, env, session):
    # add files containing b"{", b"\xff\xfe", and a valid run whose history is [1]
    # only the good run is listed

def test_missing_state_dir_is_empty_and_not_created(flow, tmp_path):
    # runs == [] and the directory still does not exist

def test_progress_writes_nothing(flow, env, session, capsys):
    # snapshot {relative path: (bytes, mtime_ns)} of tmp_path before and after
    # flow.main(["progress", "--session", "s1", "--json", "--state-dir", str(env[1])]) == 0
    # stdout parses as JSON with schema 1

@pytest.mark.parametrize("argv", [["progress", "--json"], ["progress", "--session", "s1"]])
def test_cli_requires_session_and_json(flow, argv):
    with pytest.raises(SystemExit) as e:
        flow.main(argv)
    assert e.value.code == 2
```

コメントだけの本体は、コメントに書いた条件をそのまま assert にする。`session` は `monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")` するフィクスチャ。

- [ ] **Step 2: 失敗を確認する**

Run: `uv run --with pytest pytest tests/test_progress.py -q`
Expected: FAIL（`progress_data` がない）

- [ ] **Step 3: 上の「決めたこと」に従って実装する**

同じ変更で `__version__` を `1.1.0` にし、版を検査している 3 つのテストの `1.0.0` を `1.1.0` にする。

- [ ] **Step 4: 全テストを確認する**

Run: `task test`
Expected: すべて PASS

Run: `task lint`
Expected: エラーなし

- [ ] **Step 5: コミットする**（`shared/flow/flow.py`、`tests/test_progress.py`）: `deskil 1.1.0: add the read-only flow progress subcommand`

---

### Task 2: パネルの表示モデル

**Files:**
- Create: `plugins/deskil-panel/.claude-plugin/plugin.json`
- Create: `plugins/deskil-panel/types/index.d.ts`
- Create: `plugins/deskil-panel/hooks/model.ts`
- Create: `plugins/deskil-panel/tests/model.test.ts`

**Interfaces:**
- Consumes: Task 1 の JSON
- Produces（`types/index.d.ts`）:

```ts
export type NextStep = { label: string | null; goto: string }
export type StateInfo = { id: string; group: string | null; visits: number; max_visits: number | null; gate: boolean; end: boolean; next: NextStep[] }
export type RunInfo = { run_id: string; definition: string; name: string; status: 'running' | 'ended'; started_at: string | null; updated_at: string; current: string; current_since: string | null; definition_state: 'ok' | 'changed' | 'missing'; states: StateInfo[] }
export type Snapshot = { runs: RunInfo[]; error: string | null }
export type Row = { text: string; tone: 'header' | 'current' | 'gate' | 'done' | 'skipped' | 'plain' | 'note' }
// PluginState['deskil-panel']: snapshot: Shaped<Snapshot>, dismissedIn: string | null, now: number
```

- Produces（`hooks/model.ts`）:
  - `readProgress(exitCode: number, stdout: string, stderr: string): Snapshot`
  - `paneRows(snapshot: Snapshot, now: number, bodyRows: number): Row[]`
  - `formatElapsed(ms: number): string`
  - `shouldAutoOpen(snapshot: Snapshot, trigger: 'start' | 'flow', sessionId: string, dismissedIn: string | null, openedIn: string | null): boolean`（`trigger` は `flow` が `deskil flow start|next` の後、`start` がそれ以外の取得。実行が 1 件以上あるか、`flow` でエラーがあり、このセッションで閉じられても開かれてもいなければ真）
  - `dismissedAfterClose(kind: 'plugin' | 'person' | 'unload', sessionId: string, dismissedIn: string | null): string | null`
  - `CANNOT_RUN: string`

**画面の文言（このとおりにする）:**

| 要素 | 文言 |
|---|---|
| 見出し | `impl  running  12m`（`started_at` が `null` なら時間なし） |
| ステート行 | 印 + 空白 + ID。印は `▶` 現在地、`✓` 訪問あり、`·` 現在地より前で未訪問、それ以外は空白 |
| 回数 | 訪問 2 回以上で ` ×2`、そのとき `max_visits` があれば ` ×2/3`。1 回以下は `max_visits` があっても出さない |
| 現在地の時間 | 行末に `  3m` |
| 行き先 | `    pass → classify`、`label` が `null` なら `    → classify` |
| gate | 実行中の現在地が gate なら `tone: 'gate'`、行末に `  waiting for approval` |
| 折りたたみ | `▸ decide (collapsed)` |
| 他の終端 | `▸ other ends: 4`（1 件以上あるとき） |
| ほかの実行中 | `also running: prio — rank` |
| changed | `definition changed since the run started` |
| missing | `definition not found`（現在地の行と、この注記だけ） |
| 現在地が定義にない | 一覧の先頭に `▶ old_state (not in the definition)`。このとき `·` は付けない |
| 実行なし | `No flow runs in this session.` |
| 省略 | `… 5 more above`、`… 7 more below` |

- 対象の実行は、`runs` の中の最初の `running`。なければ先頭。
- 経過時間: `45s`、`12m`、`2h05m`。終了した実行は `now` の代わりに `updated_at` を使う。
- 終端は、定義順で最初のものと、訪問したもの（現在地を含む）を元の位置に残す。残りの件数は一覧の末尾に出す。
- 行数: 見出し、注記、`also running` は常に出し、残りの行数にステート一覧を収める。現在地の行は、`bodyRows` がどれだけ小さくても落とさない。
- `readProgress` のエラー文言: 終了コード非 0 で stderr に `invalid choice` と `progress` があれば `deskil is too old for this panel. Run: uv tool upgrade deskil`。その他の非 0 は `deskil flow progress failed: <stderr の最後の行>. Run: uv tool upgrade deskil`。JSON でない、`schema !== 1`、`runs` が配列でないときは `Cannot read deskil output. Run: uv tool upgrade deskil`。
- `CANNOT_RUN`（起動失敗と時間切れ）は `Cannot run deskil. If it is missing: uv tool install git+https://github.com/wtnb75/deskil`。未導入では `upgrade` が失敗するので、設計書の対処と違い `install` を案内する。

- [ ] **Step 1: `plugin.json` と型を書き、失敗するテストを書く**

`plugin.json` は `name: "deskil-panel"`、`description: "Progress panel for deskil flow runs"`、`author`、`license: "MIT"`、`types: "./types/index.d.ts"`。

```ts
// helpers: st(id, over?) -> StateInfo, run(over?) -> RunInfo, texts(rows) -> string[]
test('marks, counts and next steps', ...)
// states a(visits 1, max 3: no count), skip(0), b(current, visits 2, max 3, next pass->c, fail->a), a2(visited, after b), c(0)
// -> ['impl  running  12m', '✓ a', '· skip', '▶ b ×2/3  3m', '    pass → c', '    fail → a', '✓ a2', '  c']
test('a group without the current or a visited state is one line', ...)  // '▸ decide (collapsed)'
test('a group with a visited state is expanded', ...)
test('only the first and the reached end states are listed', ...)        // '▸ other ends: 2'
test('a gate waits for approval only while running', ...)
test('an ended run shows frozen times', ...)                            // same rows for two values of now
test('the running run wins over a newer ended one, other running runs are listed', ...)
test('missing definition shows the current state and the note', ...)
test('changed definition without the current state puts it first', ...)  // no row starts with '·'
test('no runs', ...)
test('an error is a single row', ...)
test('a short pane keeps the current state', ...)
// 40 states, current s30: for bodyRows of 2, 3, 10 a row starts with '▶ s30';
// for 10: rows.length === 10 and 'more above' / 'more below' counts + shown states account for every state row
test('elapsed format', ...)      // 45000 -> '45s', 720000 -> '12m', 7500000 -> '2h05m'
test('readProgress classifies failures', ...)  // the three messages above, plus a good payload
test('auto open and dismissal', ...)
// one run: ('start','s',null,null) true; false for dismissedIn 's' or openedIn 's'; true for dismissedIn 'old'
// no runs and no error: false; error and no runs: false for 'start', true for 'flow', false for 'flow' with dismissedIn 's'
// dismissedAfterClose('person','s',null) === 's'; ('unload','s',null) === null
```

`...` の本体は、直下のコメントと上の表の値を assert にする。

- [ ] **Step 2: 失敗を確認する**

Run: `claude plugin test plugins/deskil-panel`
Expected: FAIL（`hooks/model.ts` がない）。hooks モジュールがないとテストが起動しない場合は、`hooks/hooks.json`（`{ "modules": ["./register.tsx"] }`）と `next(e)` を返すだけの `register.tsx` を先に置く。

- [ ] **Step 3: `hooks/model.ts` を実装する**

- [ ] **Step 4: テストを確認する**

Run: `claude plugin test plugins/deskil-panel`
Expected: すべて PASS

- [ ] **Step 5: コミットする**（`plugins/deskil-panel/`）: `deskil-panel: view model for the progress pane`

---

### Task 3: パネルのフック

**Files:**
- Create or modify: `plugins/deskil-panel/hooks/register.tsx`、`plugins/deskil-panel/hooks/hooks.json`
- Create: `plugins/deskil-panel/tests/pane.test.tsx`
- Create: `plugins/deskil-panel/tsconfig.json`

**Interfaces:**
- Consumes: Task 2 の `hooks/model.ts` と型

**決めたこと:**
- ペインの ID は `deskil-panel`、title は `deskil flow`、コマンドは `/deskil-panel`（応答は `Flow panel opened.`）。
- 取得は `$.process.run(['deskil','flow','progress','--session', await $.session.id(), '--json'], { cwd: await $.session.cwd(), timeoutMs: 10000 })`。`run` は `CLAUDE_CODE_SESSION_ID` を子に渡さないが、`--session` を明示するので影響しない。reject は `{ runs: [], error: CANNOT_RUN }`。
- `tool.call`（`{ tool: 'Bash' }`）: `const ran = await next(e)` の後、コマンドが `/\bdeskil\s+flow\s+(start|next)\b/` に一致したら `void refresh($).catch(() => {})` を呼び、`ran` をそのまま返す。
- 自動で開くのは `shouldAutoOpen` が真のとき。エラーだけの場合は、`deskil flow start|next` の後の取得でだけ開く（フローを使っていることが分かり、古い・未導入の `deskil` の理由が届くため）。セッション開始時は開かない。
- `$.ui.open` に渡すのは `{ id, title }` だけにする。`closeOnEscape`、`focus`、`holdToasts` は付けない。
- `openedIn` はモジュール変数（再読み込みで消え、開き直す）。`dismissedIn` は `$.state`（再読み込みをまたぐ）。閉じた記録はセッション ID で持つので、`/clear` の後の新しいセッションには引き継がない。
- `ui.close`（このペイン）: `dismissedAfterClose(e.origin.kind, …)` を保存して `next(e)`。
- `/deskil-panel`: `dismissedIn` を `null` にして取得し、`$.ui.open`。
- `session.start`: コマンド登録、タイマー開始（`$.clock.every`、10 秒、表示中の実行が実行中のときだけ `now` を更新）、取得。再読み込みではタイマーが止まるので、ここで毎回開始する。
- `/clear` と再開は `session.start` が来ないことがあるので、`classic.SessionStart` でも取得する。
- 描画は `e.props.scroll.bodyRows` を `paneRows` に渡し、`tone` を色にする（色の選択は実装者）。各行は 1 行に切り詰める。

- [ ] **Step 1: セッション ID が一致するかを先に確認する**

`session.start` で `$.session.id()` と、`$.process.run(['deskil', '--version'])` の結果（または reject の内容）を debug ログに出すだけの `register.tsx` を置く。

Run: `claude plugin validate plugins/deskil-panel`
Expected: エラーなし

次に、ユーザーに `claude --plugin-dir plugins/deskil-panel --debug` を起動してもらい、ログの ID と、その会話で実行した `printenv CLAUDE_CODE_SESSION_ID` が一致することを確認する。**一致しなければここで止め**、絞り込みの方法を設計書で決め直す。あわせて `deskil` が mod から起動できることを確認する（`$.process.run` はホストプロセスの環境で動き、Bash ツールのシェルと PATH が違うことがある）。存在しないコマンド名でも一度呼び、reject か非 0 の `exitCode` かを記録する。非 0 で返るなら、`CANNOT_RUN` を出す条件をそれに合わせる。確認後、ログの行は消す。

- [ ] **Step 2: 失敗するテストを書く**

`tests/pane.test.tsx`。下の層は `process.run`、`session.id`（`'s1'`）、`session.cwd`、`command.register`、`ui.open`（呼び出しを記録）、`session.start`、`tool.call`、`command.run`、`mock.clock` で差し替える。形は plugin-authoring の `examples/pane.test.tsx` に合わせる。

```ts
test('a run found at session start opens the pane and draws it', ...)
// process.run argv equals ['deskil','flow','progress','--session','s1','--json']; mounted pane has '▶ verify'
test('no runs: no pane is opened', ...)
test('deskil flow next refreshes, other commands do not', ...)
// 'deskil flow next r1 --result pass' adds one process.run; 'ls' adds none
test('a failing deskil leaves the Bash result unchanged', ...)
// process.run throws on 'deskil flow next': the tool.call result deep-equals the stub's, ui.open is called, the pane shows CANNOT_RUN
test('an old deskil opens the pane with the upgrade hint after a flow command', ...)
// exitCode 2, stderr "invalid choice: 'progress'", then 'deskil flow next': ui.open called, upgrade line shown
test('the same failure at session start opens nothing', ...)
test('the command opens the pane', ...)             // returns { text: 'Flow panel opened.' }
test('a person-dismissed pane is not reopened', ...)
// seed state dismissedIn 's1': session start calls no ui.open; /deskil-panel does, and clears it
test('dismissal belongs to its session', ...)       // seed dismissedIn 'old': ui.open is called
```

`ui.close` をテストから起こすと origin は `plugin` になる見込みなので、「手で閉じた」は状態を仕込んで確認し、origin の分岐は Task 2 の `dismissedAfterClose` のテストで押さえる。テストキットで `person` の close を起こせるなら、閉じる → 再取得で開かないことを直接テストする。`void` で呼んだ取得は、アサートの前に mock clock の `advance(0)` などで完了を待つ。

- [ ] **Step 3: 失敗を確認する**

Run: `claude plugin test plugins/deskil-panel`
Expected: `pane.test.tsx` が FAIL

- [ ] **Step 4: `register.tsx` を実装する**

- [ ] **Step 5: 検証する**

Run: `claude plugin test plugins/deskil-panel`
Expected: すべて PASS

Run: `claude plugin validate plugins/deskil-panel`
Expected: エラーなし

型検査: `tsconfig.json` は `{ "extends": "./.claude-plugin/types/tsconfig.json" }`。型は Step 1 の `--plugin-dir` 起動で `plugins/deskil-panel/.claude-plugin/types/` に置かれる（git の対象外になることを `git status` で確認する）。

Run: `pnpm --package=typescript dlx tsc -p plugins/deskil-panel`
Expected: エラーなし

- [ ] **Step 6: コミットする**（`plugins/deskil-panel/`）: `deskil-panel: progress pane for deskil flow runs`

---

### Task 4: 配布と README

**Files:**
- Modify: `.claude-plugin/marketplace.json`、`README.md`、`Taskfile.yml`
- Create: `tests/test_deskil_panel_plugin.py`

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_marketplace_lists_deskil_panel():
    # entry source == "./plugins/deskil-panel" and has a description

def test_plugin_json_names_deskil_panel():
    # name == "deskil-panel", license, description, no "version"

def test_hooks_module_exists():
    # every path in hooks/hooks.json "modules" is a file
```

- [ ] **Step 2: 失敗を確認する**

Run: `task test`
Expected: 追加分が FAIL

- [ ] **Step 3: 変更する**

- `marketplace.json` に `deskil-panel` を追加する。
- `Taskfile.yml` に `test:mod`（`claude plugin validate plugins/deskil-panel` と `claude plugin test plugins/deskil-panel`）を追加する。
- `README.md`: プラグイン表に `deskil-panel` を追加し、短い節を書く。内容は、入れ方（`/plugin install deskil-panel@deskil`）、必要なもの（deskil 1.1 以上、関数フックに対応した Claude Code。確認した版は 2.1.337）、`/deskil-panel`、閉じ方（閉じるマークか `ctrl+x tab` → `ctrl+x x`）、狭い端末では自動で開いたペインが出ないこと。コマンド一覧がある箇所には `progress` も足す。

- [ ] **Step 4: 確認する**

Run: `task test`
Expected: すべて PASS

Run: `task lint`
Expected: エラーなし

Run: `task test:mod`
Expected: すべて PASS

- [ ] **Step 5: コミットする**: `deskil-panel: add to the marketplace and document it`

---

### Task 5: 実機で確認する

**Files:**
- Modify: `docs/superpowers/specs/2026-12-03-flow-panel-design.md`（確認結果）
- Modify: `docs/BACKLOG.md`（見送る問題があれば）

端末の操作はユーザーに依頼する。作業ツリーのエンジンを使うため、先に `uv tool install --editable .` を実行する（利用者の環境の `deskil` が入れ替わるので、実行前に確認を取る）。

- [ ] **Step 1:** `claude --plugin-dir plugins/deskil-panel` で起動し、include と gate を含むフロー（`impl` など）を動かす。確認する点: 自動で開く、現在地が進む、折りたたみ、gate の強調、経過時間の更新、長い一覧の省略表示。
- [ ] **Step 2:** 手で閉じる → 次の `next` と mod の再読み込みで開き直さない。`/deskil-panel` で戻る。
- [ ] **Step 3:** サブエージェントの Bash で `deskil flow next` した実行、`/clear` の後、`claude --resume` の後で、表示される実行と、実行ファイルに記録された `session_id` を確認する。再開後に「手で閉じた」記録が残るかも見る。
- [ ] **Step 4:** 設計書の「実装の最初に確認すること」を確認結果に置き換え、`CANNOT_RUN` の文言（`install` を案内する）を反映する。直さない問題はバックログに追記して `task backlog:lint` を通す。
- [ ] **Step 5: コミットする**: `docs: record the flow panel checks`
