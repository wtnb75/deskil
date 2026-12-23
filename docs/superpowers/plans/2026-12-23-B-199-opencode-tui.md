# opencode で deskil-panel と solo の画面表示に対応する（B-199）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** opencode のプラグインに TUI パートと RPC を足し、現在のセッションと子セッションの flow run の進み具合をサイドバーに常時表示し、`/deskil-panel` でパネルとして開けるようにする。

**Architecture:** `rpc/index.mjs` に `deskil.progress` RPC の契約（JSON Schema、`Rpc.define` は恒等なので素の定義オブジェクトで Node からも読める）を定義する。`server/index.mjs` は `ctx.rpc.register` で `progress` を実装し、受け取った複数のセッション ID ごとに `deskil flow progress --session <id> --json` を `execFile` で実行し、`run_id` で重複を除いて `{schema: 1, runs}` にまとめる。`tui/index.mjs` は `context.client.rpc(...)` でそれを呼び、`sidebar.content` と `session.panel` のスロット、`/deskil-panel` の slash コマンドを登録する。

**Tech Stack:** Node ESM（`node:child_process`、`node:util`）、opencode v2.5.1 の plugin API（server `ctx.rpc.register`、TUI slot/keymap、`ctx.storage.memory`）、既存の Python/pytest テスト（`subprocess` で Node を実行し fake context を使う）。

**Spec:** `docs/backlog/B-199.md`

## Global Constraints

- 既存の `server/index.mjs` のスキル・エージェント登録と、Claude Code 側の動きは変えない。
- `package.json` は `"type": "module"` のまま。追加するファイルは Node から直接 import できる形（外部パッケージの静的 import なし）にする。
- `deskil flow progress --session <id> --json` はそのまま呼び、CLI の出力形式 `{"schema": 1, "runs": [...]}` を前提にする。
- セッション ID は `^[A-Za-z0-9_-]+$` だけを CLI に渡す（コマンドは `execFile` でシェルを通さない）。
- 利用枠の保存と表示は B-197 の範囲で、この項目では扱わない。
- `README.md` への追記は英語、`docs/opencode.md` への追記は日本語。

## Review Focus

- `tui/index.mjs` を Node のテストで import したとき、動的 import の失敗や `context` の一部欠落で `setup` が落ちないこと（fake context で登録だけでも成功する）。
- 同じ run が親と子の両方のセッションに一致するとき、RPC の結果に重複して出ないこと（`run_id` で重複を除く）。
- `session.panel` の render が `panel.name === "deskil.panel"` 以外のとき何も描かないこと（他プラグインのパネルと共存）。
- RPC ハンドラで `deskil` の実行が失敗したとき、黙って空を返さずエラーにすること（TUI はエラーを表示する）。

---

### Task 1: RPC 契約・server の progress 実装・パッケージの exports/peer 依存

**Files:**
- Create: `rpc/index.mjs`
- Create: `tui/index.mjs`（このタスクでは package.json の exports/files 確認用に空に近い骨組みでもよいが、Task 2 で完成させる）
- Modify: `server/index.mjs`
- Modify: `package.json`
- Test: `tests/test_opencode_plugin.py`

**Interfaces:**
- Consumes: 既存 `server/index.mjs` の `plugin.setup(ctx)`（技能・エージェント登録）。
- Produces: `rpc/index.mjs` の `export const FlowProgress = { id: "deskil.progress", methods: { progress: { input, output } }, events: {} }`。`progress` の入力は `{sessionIDs: string[]}`、出力は `{schema: 1, runs: object[]}`。
- Produces: `server/index.mjs` の `setup(ctx)` が `await ctx.rpc.register(FlowProgress, { progress: async (input, context) => ({schema: 1, runs}) })` を呼ぶ。
- Produces: `package.json` の `exports["./tui"] === "./tui/index.mjs"`、`exports["./rpc"] === "./rpc/index.mjs"`、`files` に `"tui"` と `"rpc"`、`peerDependencies` に `@opentui/core`、`@opentui/solid`、`solid-js`。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_opencode_plugin.py` に追加するテスト:
- `test_package_exports_tui_and_rpc`: `exports` の 2 エントリ、対象ファイルの存在、`files` に `tui` と `rpc` が入ること、`peerDependencies` に `@opentui/core`・`@opentui/solid`・`solid-js` があること。
- `test_server_registers_progress_rpc_and_merges_sessions`: fake の `deskil` を PATH に置いた Node スクリプトで `server/index.mjs` の `setup` を呼び、`ctx.rpc.register` に渡された定義の id が `"deskil.progress"`、handler が `progress` を持つことを確認する。`progress({sessionIDs: ["ses-parent", "ses-child", "bad/id"]})` を呼ぶと、fake `deskil` が `ses-parent` で run1、`ses-child` で run1 と run2 を返し、結果が `{schema: 1, runs: [run1, run2]}` に重複なくまとまり、`bad/id` は呼ばれないことを確認する。

- [ ] **Step 2: テストを実行して失敗を確認する**

Run: `uv run --with pytest pytest tests/test_opencode_plugin.py -q`
Expected: 追加したテストが失敗する。

- [ ] **Step 3: 実装する**

- `rpc/index.mjs`: `FlowProgress` オブジェクトを定義（id、methods.progress の input/output JSON Schema、events: {}）。
- `server/index.mjs`: `node:child_process` の `execFile` を `node:util` の `promisify` で包み、`ctx.rpc.register` で `progress` を実装。session id を検証し、`deskil flow progress --session <id> --json` を `cwd: ctx.location?.directory ?? process.cwd()`、`timeout: 30000`、`signal: context?.signal` で実行。`run_id` で重複を除いて返す。
- `package.json`: `exports` に `./tui` と `./rpc`、`files` に `tui` と `rpc`、`peerDependencies` を追加。
- `tui/index.mjs`: 一時的な最小の `export default { id: "deskil.tui", setup() {} }` を置く（Task 2 で置き換える）。

- [ ] **Step 4: テストを実行して成功を確認する**

Run: `uv run --with pytest pytest tests/test_opencode_plugin.py -q`
Expected: PASS。

- [ ] **Step 5: コミット**

コミットは `deskil solo commit` が行う（この項目のフローでは途中コミットしない）。

### Task 2: TUI パート（サイドバー・パネル・/deskil-panel コマンド）

**Files:**
- Modify: `tui/index.mjs`
- Test: `tests/test_opencode_plugin.py`

**Interfaces:**
- Consumes: `rpc/index.mjs` の `FlowProgress`。
- Produces: `tui/index.mjs` の default export `{ id: "deskil.tui", async setup(context) }` が、`context.ui.slot` に `append: "sidebar.content"` と `append: "session.panel"` の 2 つを登録し、`context.keymap.layer` で slash `{ name: "deskil-panel" }` のコマンドを登録する。コマンドは `context.ui.panel.open("deskil.panel")` を呼ぶ。パネルの render は `panel.name === "deskil.panel"` のときだけ内容を返す。
- Produces: TUI は `context.client.rpc(FlowProgress).progress({sessionIDs})` を呼ぶ。sessionIDs は現在のセッション ID と `context.data.session.family(sessionID)` の重複を除いた配列。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_opencode_plugin.py` に追加:
- `test_tui_registers_sidebar_panel_and_slash_command`: fake context（`ui.slot` 登録を記録、`keymap.layer` の factory を実行、`client.rpc` の progress 呼び出しを記録、`storage.memory` を最小実装、`data.session.family` を実装）で Node から `tui/index.mjs` を import して `setup` を実行。`sidebar.content` と `session.panel` のスロットが登録され、slash 名が `deskil-panel` で、コマンド実行後に `panel.open` が `"deskil.panel"` で呼ばれることを確認する。
- 同じテストで sidebar の render を `{sessionID: "ses-parent"}` で呼び、RPC に `{sessionIDs: ["ses-parent", "ses-child"]}` が渡り、render の結果に fake の run の状態（例: `"review"`）が含まれて更新後に表示が変わることを確認する。render の戻り値は Node では文字列になる。

- [ ] **Step 2: テストを実行して失敗を確認する**

Run: `uv run --with pytest pytest tests/test_opencode_plugin.py -q`
Expected: 追加した TUI テストが失敗する。

- [ ] **Step 3: 実装する**

- `tui/index.mjs`:
  - `context.storage.memory("deskil.runs", {initial: {runs: [], error: ""}})` で状態を持つ。
  - render の入力から sessionID を取り、5 秒以上の間隔または未取得のときだけ `context.client.rpc(FlowProgress).progress(...)` を呼んで状態を更新する。5 秒ごとの `setInterval` でも最新の sessionID を再取得し、cleanup で止める（`timer.unref?.()`）。
  - 行の表示: sidebar は `no runs` または `name current (status)` の箇条、panel は run_id と定義名・状態を含む形。エラーは `error: ...` を表示する。
  - `@opentui/solid/jsx-runtime` が動的 import できれば `box`/`text` 要素で返し、できなければ文字列を返す。
  - `context.ui.slot` の戻り値を cleanup で呼び、`keymap.layer` の slash コマンド `deskil-panel` を登録する。

- [ ] **Step 4: テストを実行して成功を確認する**

Run: `uv run --with pytest pytest tests/test_opencode_plugin.py -q`
Expected: PASS。

### Task 3: README と docs/opencode.md

**Files:**
- Modify: `README.md`
- Modify: `docs/opencode.md`

**Interfaces:**
- Consumes: Task 1・2 の実装。
- Produces: README の opencode の節にサイドバー表示と `/deskil-panel` の説明。`docs/opencode.md` に TUI で表示するもの、`/deskil-panel`、RPC、必要な peer 依存、利用枠の保存は B-197 であること。

- [ ] **Step 1: 文書を更新する**

- `README.md`: opencode の節（`### solo loop in opencode` の後ろ）に、TUI がサイドバーに flow run の進み具合を常時表示し、`/deskil-panel` で同じ一覧をパネルで開けること、peer 依存（`@opentui/core`・`@opentui/solid`・`solid-js`）が必要であることを英語で書く。
- `docs/opencode.md`: 「画面表示（opencode）」の節を追加し、表示対象（現在のセッションと `context.data.session.family` の子セッションの flow run、loop の run も flow run として出る）、`/deskil-panel`、RPC（`deskil.progress`）が複数セッションの `deskil flow progress --session <id> --json` を `run_id` で重複を除いてまとめること、`package.json` の peer 依存、利用枠の保存と表示は B-197 で扱うことを日本語で書く。

- [ ] **Step 2: 文書の記載を確認する**

Run: `rg -n 'deskil-panel|@opentui|sidebar' README.md docs/opencode.md`
Expected: opencode の節に説明があり、`@opentui/core`・`@opentui/solid`・`solid-js` と `deskil-panel` が引ける。

- [ ] **Step 3: コミット**

コミットは `deskil solo commit` が行う。
