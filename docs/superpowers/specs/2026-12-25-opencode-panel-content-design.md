# opencode のパネル表示を Claude Code のペインに合わせる

## 背景

`deskil-panel` は Claude Code ではフローの状態一覧（現在地・遷移・訪問回数・滞在時間・gate・折りたたみ・注記）をペインに表示する。一方 opencode の `/deskil-panel` パネルは、RPC で同じ `deskil flow progress --json` の結果を受け取っているにもかかわらず、run 名・現在地・status・run_id を 1 行ずつ並べるだけである。

表示のきっかけ（Claude Code は自動で開く、opencode は `/deskil-panel`）と更新方法（フック、ポーリング）はプラットフォームのままでよいが、表示内容は Claude Code に合わせる。

## ゴール

- opencode の `/deskil-panel` のパネルに、Claude Code のペインと同じ内容を表示する。
- 表示内容を組み立てる純粋なビュー模型を 1 か所に置き、Claude Code と opencode で共有する。ほかのコーディングエージェント向けのプラグインを足すときも、その模型を再利用できるようにする。

## 非ゴール

- opencode のサイドバーの一覧表示は変えない。
- 表示を開く条件・自動で開くかどうか・更新の間隔やトリガーは変えない。
- RPC の契約（`deskil.progress`）と server パートは変えない。
- Claude Code 以外のエージェント向けのアダプタはこの変更では作らない。

## アプローチ

1. opencode の TUI に表示ロジックを写す。
   - 変更は小さいが、Claude Code 側と二重管理になりずれていく。
2. 表示モデルを共有し、両方から使う（採用）。
   - 純粋な表示モデルを `plugins/deskil-panel/hooks/view.ts` に分ける。Claude Code のプラグイン検証はプラグインのフォルダーの外を import することを許さないため、実体はプラグイン側に置く。
   - `plugins/deskil-panel/hooks/model.ts` は共有モデルを re-export する薄い層とし、Claude 固有の自動開閉の判定だけを残す。
   - `shared/panel/model.ts` をほかのエージェント向けの入口として共有モデルを re-export する。opencode の TUI はここから `paneRows` を読み、tone をテーマ色に対応させるだけの薄い描画にする。
   - ほかのエージェントも `shared/panel/model.ts` を読めば同じ表示内容を得られる。

## 設計

### 共有ビュー模型: `plugins/deskil-panel/hooks/view.ts`（新規）と `shared/panel/model.ts`（新規）

`plugins/deskil-panel/hooks/model.ts` から、プラットフォームに依存しない表示の型・定数・関数を `plugins/deskil-panel/hooks/view.ts` に移す。

- 型: `NextStep`、`StateInfo`、`RunInfo`、`Snapshot`、`Row`、`RowTone`（`plugins/deskil-panel/types/index.d.ts` に定義し、`view.ts` が re-export する）
- 定数: `CANNOT_RUN`、`TOO_OLD`、`UNREADABLE`、`PANEL_OLD`
- 関数: `readProgress`、`formatElapsed`、`paneRows`

Claude Code 固有の `shouldAutoOpen` と `dismissedAfterClose` は `plugins/deskil-panel/hooks/model.ts` に残し、共有部分を `./view` から re-export する。

`shared/panel/model.ts` は `../../plugins/deskil-panel/hooks/view` の関数と型を re-export するだけの入口とする。opencode や今後のエージェント向けのアダプタはここを import する。

### Claude Code のペイン

表示内容は変わらない。`hooks/register.tsx` は従来どおり `paneRows` を使う。

### opencode のパネル: `tui/index.tsx`

- RPC の結果（現在のセッションと子セッションの run を `run_id` で重複除去した一覧）を `Snapshot` にして `paneRows(snapshot, now, bodyRows)` に渡す。
  - `now` は取得時刻。取得のたびに更新する。
  - `bodyRows` はパネルの描画入力に高さがあればそれを使い、なければ全行を出す（`Infinity`）。
- 返った `Row` を、tone に応じた opencode のテーマ色で 1 行ずつ描く。行の文言・並び・折り返しは Claude Code と同じ。
- 見出しの `Flow runs` は出さない（Claude Code のペインには見出しがない）。
- RPC が失敗したときはエラーメッセージを `Snapshot.error` として渡し、`paneRows` のエラー行（折り返し）で表示する。Claude Code のようなインストール・更新の案内文への言い換えはしない。
- 複数の run の扱いは `paneRows` の規則に従う（実行中を優先し、その中で最新の 1 件を詳しく表示し、ほかの実行中は `also running` の 1 行）。対象は従来どおり現在と子セッションの run をまとめたもの。
- サイドバーは従来の簡潔な一覧（見出し `Flow runs`、run ごとに名前・現在地・status、空なら `no runs`、エラーなら `error: …`）のままにする。
- tone とテーマ色の対応は実装者の裁量とし、テーマに色がなければ `theme.text.base` に落とす。

### パッケージ

`package.json` の `files` に `shared/panel`、`plugins/deskil-panel/hooks/view.ts`、`plugins/deskil-panel/types/index.d.ts` を足し、npm パッケージにも共有モデル（とその型）を含める。

### テスト

- `plugins/deskil-panel/tests/model.test.ts` は re-export 経由で従来どおり通ること。
- `tests/test_opencode_plugin.py` で、パネルが Claude Code と同じ詳細（ヘッダー、状態一覧の印、遷移、`also running` など）を表示し、サイドバーは従来の一覧のままであることを確かめる。
- opencode の TUI が共有モデルを import した状態で `bun build` できること。

### ドキュメント

`docs/opencode.md` の「画面表示（opencode）」に、パネルが Claude Code のペインと同じ内容を共有モデル `shared/panel/model.ts` で描くこと、サイドバーは一覧のままであることを書く。
