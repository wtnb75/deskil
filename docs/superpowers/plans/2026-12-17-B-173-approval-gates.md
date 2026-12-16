# B-173: 承認を待つステップを gate にする 実装計画

項目: `docs/backlog/B-173.md`(案 A)。

## 変更

1. テスト(`tests/test_solo_skills.py`)を先に足して失敗を確かめる。
   - スキル名とステート名の表(11 ステート)で、`gate = true` があり `delegate` がないこと。
   - 対象ステートの `deskil flow dry-run` の出力に `--approval` 付きの `next` の案内があること。
   - `impl` の `pick` と `check_unpublished` に `gate` がなく、理由の注記があること。
   - `wiki` の `show_diff` が `loop` で `--approval "loop.update_wiki=true"` を渡すと書いていること。
2. flow 定義に `gate = true` を足す。
   - `plugins/solo/skills/`: `full-review`(`confirm`)、`prio`(`confirm`)、`triage`(`confirm`)、`refine`(`options`)、`init`(`propose_config`、`confirm_counts`、`cleanup`)、`wiki`(`propose_first`、`show_diff`)
   - `plugins/deskil/skills/flow-convert`(`assess`、`table`)
3. `wiki` の `show_diff` の本文を、`loop` では固定の文字列を渡す形にする。
4. `impl` の flow に、`pick` と `check_unpublished` を gate にしない理由の注記を足す。
5. `README.md` の solo の節に、承認のステップは gate で `next` に `--approval` が要ることを書く。

## 確認

`deskil solo run test`、`task lint-flow`、`deskil solo run lint`。
