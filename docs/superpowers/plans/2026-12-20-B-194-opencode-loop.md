# opencode で solo の loop を動かす 実装計画（B-194）

**Goal:** opencode の `solo-loop` エージェントで `loop` を実行できるようにする。Claude Code の動きは変えない。

**Architecture:** `server/index.mjs` が `loop` スキルと 3 エージェント（`solo-loop`、`solo:impl-worker`、`solo:wiki-worker`）を登録する。ワーカーの定義は `plugins/solo/agents/*.md` を読む。`loop` のパスはスキルのディレクトリを基準にする。

**Spec:** `docs/backlog/B-194.md`

## 制約

- 3 エージェントは shell の `gh *` と `git *push*` を deny にする。ワーカーは `question` と `subagent` も deny にする。
- `build` などほかのエージェントは変えない。
- コメント、ログ、`README.md` は英語、`docs/` は日本語。

## 注意点（テストで固定できないもの）

- `review` の `general` サブエージェントには deny が付かない見込み。範囲は広げず、限界として文書に書く。
- deny が実行時に効くか、`*` が空白をまたぐかは、手で確かめる。

## Task 1: プラグインの登録

**Files:** `server/index.mjs`、`package.json`、`tests/test_opencode_plugin.py`

- [ ] 失敗するテストを書く: 偽の `ctx.agent.transform` で、登録される ID が `solo-loop`、`solo:impl-worker`、`solo:wiki-worker` だけであること、deny ルール、`mode`（`primary` / `subagent`）、ワーカーの `system` が md の本文、`loop` の登録、`files` の `plugins/solo/agents`
- [ ] 実装: `EXCLUDED` から `loop` を外し、`files` に `plugins/solo/agents` を足し、`ctx.agent.transform((draft) => draft.update(id, fn))` で登録する

## Task 2: loop の手順

**Files:** `plugins/solo/skills/loop/SKILL.md`、`flow.toml`、`tests/test_solo_skills.py`

- [ ] 失敗するテストを書く: `SKILL.md` に `CLAUDE_PLUGIN_ROOT` がなく `<base directory>/flow.toml` を指す、`<plugin root>` は `<base directory>/../..`、`solo-loop` の記載、`review` の文面に `Agent` と `subagent` の両方
- [ ] 実装

## Task 3: 文書

**Files:** `README.md`、`docs/opencode.md`

- [ ] `solo-loop` での実行方法、権限の限界（文字列の照合、`build` での実行、`general` のレビュー担当）、利用枠と費用の上限が効かないこと

## 確認

`deskil solo run build` / `test` / `lint`、`rg -n 'CLAUDE_PLUGIN_ROOT' plugins --glob '!**/skills/hello/**'` が 0 件。
