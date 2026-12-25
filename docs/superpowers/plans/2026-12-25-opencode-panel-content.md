# opencode Panel Content Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** opencode の `/deskil-panel` パネルに Claude Code の deskil-panel ペインと同じフロー表示を出し、表示モデルを両者で共有する。

**Architecture:** プラットフォーム非依存の純粋なビュー模型を `shared/panel/model.ts` に置く。Claude Code プラグインはそれを re-export して Claude 固有の開閉判定だけを残し、opencode の TUI は `paneRows` の行を tone に応じた色で描く薄いアダプタにする。

**Tech Stack:** TypeScript / TSX（Claude Code mod、Bun でテスト）、Solid JSX（`@opentui/solid`、opencode TUI）、Python 3.11 + pytest（opencode プラグインのテストハーネス）。

**Spec:** `docs/superpowers/specs/2026-12-25-opencode-panel-content-design.md`

## Global Constraints

- ソースコードのコメント・ログ・エラーメッセージ・画面の文言は英語。`docs/` 配下のドキュメントは日本語。
- サイドバー（`sidebar.content`）の表示内容は変えない。
- RPC 契約（`deskil.progress`）と `server/index.mjs` は変えない。
- opencode の表示更新は既存の 5 秒ポーリング・スロットルのまま。Claude Code のフックと自動開閉も変えない。
- 共有モデル `shared/panel/model.ts` は Claude Code / opencode のどちらにも依存しない（import を持たない）。

## Review Focus

- RPC が古い・壊れた run を返したとき（`states` がない等）にパネルが落ちず、エラー行になること。
- 複数の run が current と子セッションから混ざったとき、実行中を優先し他の実行中が `also running` に出ること。
- パネルの描画入力に高さがないとき、全行が表示されること。
- RPC 失敗時にエラー文が 1 行の折り返し行としてパネルに出ること。
- サイドバーの文言・色（muted / base / error）が従来どおりであること。

---

### Task 1: 共有ビュー模型を切り出す

**実装時の変更（プラグイン検証の制約）:** Claude Code のプラグイン検証は、フックのコードがプラグインのフォルダーの外を import することを拒否し、symlink にも対応しない。そのため、純粋なビュー模型の実体は `plugins/deskil-panel/hooks/view.ts` に置き、`plugins/deskil-panel/hooks/model.ts` は `./view` を re-export、`shared/panel/model.ts` は `../../plugins/deskil-panel/hooks/view` を re-export する入口にした。`plugins/deskil-panel/types/index.d.ts` は自己完結のまま `RowTone` を足した。以下の Step の配置はこの形に読み替える。

**Files:**
- Create: `shared/panel/model.ts`
- Modify: `plugins/deskil-panel/hooks/model.ts`
- Modify: `plugins/deskil-panel/types/index.d.ts`
- Verify: `plugins/deskil-panel/tests/model.test.ts`（変更なしで通ること）

**Interfaces:**
- Produces: `shared/panel/model.ts` が `NextStep`、`StateInfo`、`RunInfo`、`Snapshot`、`Row`、`RowTone`、`CANNOT_RUN`、`TOO_OLD`、`UNREADABLE`、`PANEL_OLD`、`readProgress(exitCode, stdout, stderr): Snapshot`、`formatElapsed(ms): string`、`paneRows(snapshot, now, bodyRows): Row[]` を export する。
- Produces: `plugins/deskil-panel/hooks/model.ts` が共有モデルの上記（関数・定数・型）を re-export し、`shouldAutoOpen` と `dismissedAfterClose` を自前で定義する。

- [ ] **Step 1: `shared/panel/model.ts` を作る**

`plugins/deskil-panel/hooks/model.ts` の 1–205 行（型 import を除く表示部分）を移し、`NextStep` / `StateInfo` / `RunInfo` / `Snapshot` / `Row` / `RowTone` の型定義をこのファイルに置く。`Row['tone']` は `'header' | 'current' | 'gate' | 'done' | 'skipped' | 'plain' | 'note'`。ファイル先頭のコメントは `// Pure view model of the progress pane, shared by every coding-agent adapter: no platform imports.` とし、import 文を持たない。

- [ ] **Step 2: `plugins/deskil-panel/hooks/model.ts` を共有モデルの薄い層にする**

```ts
// Claude Code pane behavior; the view model itself lives in shared/panel/model.ts.

import type { Snapshot } from '../../../shared/panel/model'

export {
  CANNOT_RUN,
  formatElapsed,
  PANEL_OLD,
  paneRows,
  readProgress,
  TOO_OLD,
  UNREADABLE,
} from '../../../shared/panel/model'
export type {
  NextStep,
  Row,
  RowTone,
  RunInfo,
  Snapshot,
  StateInfo,
} from '../../../shared/panel/model'

export function shouldAutoOpen(...) // 既存の実装のまま
export function dismissedAfterClose(...) // 既存の実装のまま
```

- [ ] **Step 3: `plugins/deskil-panel/types/index.d.ts` の型を共有モデル参照にする**

`NextStep` / `StateInfo` / `RunInfo` / `Snapshot` / `Row` の定義を消し、次に置き換える。

```ts
import type { Snapshot } from '../../../shared/panel/model'

export type {
  NextStep,
  Row,
  RunInfo,
  Snapshot,
  StateInfo,
} from '../../../shared/panel/model'
```

`declare module 'claude-code'` の `PluginState['deskil-panel']` は `Snapshot` を使ったまま残す。

- [ ] **Step 4: テストを実行する**

Run: `claude plugin test plugins/deskil-panel`
Expected: 34 pass, 0 fail（既存の model / pane テストが re-export 経由で通る）

Run: `claude plugin validate plugins/deskil-panel`
Expected: 成功（plugin 外の `shared/panel/model.ts` を参照しても検証を通ること。失敗する場合は `hooks/model.ts` を symlink ではなく共有モデルの写しにせず、原因を確認して設計を見直す）

- [ ] **Step 5: コミットする**

```bash
git add shared/panel/model.ts plugins/deskil-panel/hooks/model.ts plugins/deskil-panel/types/index.d.ts
git commit -m "deskil-panel: share the pane view model across platforms"
```

---

### Task 2: opencode のパネルを `paneRows` で描く

**Files:**
- Modify: `tui/index.tsx`
- Modify: `tests/test_opencode_plugin.py`
- Modify: `package.json`
- Modify: `docs/opencode.md`

**Interfaces:**
- Consumes: Task 1 の `shared/panel/model.ts` の `paneRows(snapshot: Snapshot, now: number, bodyRows: number): Row[]` と `Row` / `RowTone` / `Snapshot` 型。
- Produces: `tui/index.tsx` の `panelRender` が `panel.name === 'deskil.panel'` のとき `paneRows` の行を `<text fg=...>` で描く。サイドバーは従来の `linesFor(state, false)` のまま。

- [ ] **Step 1: 失敗するテストを `tests/test_opencode_plugin.py` に書く**

`test_tui_registers_sidebar_panel_and_slash_command` の fake theme と fake RPC の run を詳細表示できる形に更新し、期待値を次にする。

- fake theme:
  ```js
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
  ```
- fake RPC の返り値: `ses-parent` では `r1`（`impl`, running, current `review`, `started_at: null`, `current_since: null`, `definition_state: 'ok'`, `states` は `plan`（visits 1, spent 60）→ `review`（visits 1, gate true, next `pass→done` / `fail→plan`）→ `done`（end, visits 0））と `r2`（`idea`, ended, current `plan`, `states: []`）。`ses-child` を渡したときは上に `r3`（`wiki`, running, current `check`, `started_at: null`, `current_since: null`, `definition_state: 'ok'`, `states: [{id:'check', ...gate false, visits 0...}]`）を足す。他に必要な `RunInfo` フィールド（`definition`, `updated_at`, `run_id`）を埋める。
- パネルの render 入力に `bodyRows: 20` を渡す。
- 期待する `panelText`（`flatten` の `{text, fg}` 配列）:
  ```python
  [
      {"text": "impl  running", "fg": "#base"},
      {"text": "✓ plan  1m", "fg": "#success"},
      {"text": "▶ review  waiting for approval", "fg": "#warning"},
      {"text": "    pass → done", "fg": "#base"},
      {"text": "    fail → plan", "fg": "#base"},
      {"text": "  done", "fg": "#base"},
      {"text": "also running: wiki — check", "fg": "#base"},
  ]
  ```
- `beforeRefresh` / `afterRefresh`（サイドバー）の期待値は、サイドバーの行が run ごとの `impl  review (running)` / `idea  plan (ended)` / `wiki  check (running)` になることだけ更新する（見出し `Flow runs` と `no runs` の muted はそのまま）。
- さらに、`ses-fail` でパネルも render し、`panelErrorText` が `[{"text": "progress failed", "fg": "#muted"}]` になることを assert する（`Session` の呼び出し順でスロットル・inFlight に注意し、`await new Promise(r => setTimeout(r, 20))` の後に render する）。
- `test_opencode_package_exposes_tui_tsx` で `package.json` の `files` に `"shared/panel"` が含まれることも assert する。

- [ ] **Step 2: テストを実行して失敗を確認する**

Run: `uv run --with pytest pytest tests/test_opencode_plugin.py::test_tui_registers_sidebar_panel_and_slash_command tests/test_opencode_plugin.py::test_opencode_package_exposes_tui_tsx -q`
Expected: FAIL（`Flow runs` がパネルに出る、詳細行がない、`shared/panel` が files にない）

- [ ] **Step 3: `tui/index.tsx` を実装する**

- import に `import { paneRows } from '../shared/panel/model';` と `import type { Row, RowTone, Snapshot } from '../shared/panel/model';` を足す。
- store の初期値を `{ runs: [], error: '', now: 0 }` にし、`State` を `{ runs: any[]; error: string; now: number }` にする。
- `refresh` の成功時は `draft.runs = runs; draft.error = ''; draft.now = Date.now();`、失敗時は `draft.runs = []; draft.error = message; draft.now = Date.now();` を設定する。
- サイドバー用の `flowLabel` / `linesFor(state, false)` は残す。`panelLine` と `detailed` 分岐は消す。
- tone → 色の関数を足す（`theme.text.base` へフォールバック、色は string でも `{ base }` でも受ける）:
  - `current`: accent（`theme.text.accent?.base ?? theme.text.accent ?? base`）
  - `gate`: feedback.warning（なければ feedback.error、なければ base）
  - `done`: feedback.success（なければ base）
  - `skipped` / `note`: muted
  - `header` / `plain`: base
- `panelRender(panel)`:
  - `panel.name !== 'deskil.panel'` なら `null`。
  - sessionID を更新し `void refresh(sessionID)`。
  - `bodyRows` は `panel.bodyRows` か `panel.height` が正の数ならそれ、なければ `Number.POSITIVE_INFINITY`。
  - `<box flexDirection="column">` の中のリアクティブな子 `() => paneRows({ runs: state.runs ?? [], error: state.error || null }, state.now || Date.now(), bodyRows).map(row => <text fg={toneColor(row.tone, context.theme)}>{row.text}</text>)` を返す。
  - `paneRows` が投げた場合（壊れた run など）は `Cannot read deskil output. Run: uv tool upgrade deskil` を 1 行で出す try/catch にする。

- [ ] **Step 4: `package.json` と `docs/opencode.md` を直す**

- `package.json` の `files` 配列に `"shared/panel"` を足す。
- `docs/opencode.md` の「画面表示（opencode）」の `sidebar.content` の項は現状維持の説明にし、`/deskil-panel` の項を「Claude Code のペインと同じ内容（ヘッダー・状態一覧の印・訪問回数・滞在時間・gate の待ち・遷移・折りたたみ・注記・`also running`）を `shared/panel/model.ts` の `paneRows` で描く。パネルの高さがあれば `paneRows` で省略し、なければ全行を出す。エラーは RPC のメッセージを折り返し 1 行で出す（インストール・更新の案内への言い換えはしない）。サイドバーは従来の一覧のまま。」に更新する。共有モデルが他エージェントのアダプタにも使えることを 1 文足す。

- [ ] **Step 5: テスト・ビルドを実行する**

Run: `uv run --with pytest pytest tests/test_opencode_plugin.py -q`
Expected: 全 pass

Run: `claude plugin test plugins/deskil-panel && claude plugin validate plugins/deskil-panel`
Expected: 34 pass, 0 fail、validate 成功

Run: `uv run --with ruff ruff format --check . && uv run --with ruff ruff check .`
Expected: 成功

- [ ] **Step 6: コミットする**

```bash
git add tui/index.tsx tests/test_opencode_plugin.py package.json docs/opencode.md
git commit -m "opencode: render the deskil panel with the shared view model"
```
