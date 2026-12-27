# B-221: 未 commit の変更があっても loop を開始する

## 変更

1. `shared/flow/solo_loop.py`
   - `start_run`: `split_dirty` の `others` を理由にした拒否をやめる。未公開のバックログと `.solo/config.toml` の変更は今までどおり断る。
   - `finish`: 変更があると何もしない判定を削除する。上書きになる場合は `git switch --detach` / `git merge --ff-only` が何も変えずに拒否し、`stayed on ...` を出す。
2. `shared/flow/solo_branch.py`
   - `deleted_overlap`: 未 stage の削除は git が上書きと見なさず復元するので、取り込み先で内容が違うものがあれば `finish` は何もしない。
   - `dirty_entries`: `--no-renames` を付ける。rename の移動元が落ちると、バックログから外への `git mv` が「other」だけに見えて開始できてしまうため。
3. `plugins/solo/skills/loop/flow.toml`、`plugins/solo/skills/impl/flow.toml`、`README.md`、設計書の説明を直す。

## テスト（`tests/test_solo_loop.py`、先に書いて失敗を確認する）

- 追跡ファイルの変更と未追跡ファイルがあっても開始できる。
- `.solo/config.toml` の変更、バックログからの移動は断る。
- 重ならない変更があるとき、`finish` は進めて変更を残す（`main` と項目ブランチ）。
- 重なる変更（追跡ファイル、未追跡ファイル）があるとき、`finish` は何も変えず `stayed on` と理由を出す（同上）。
