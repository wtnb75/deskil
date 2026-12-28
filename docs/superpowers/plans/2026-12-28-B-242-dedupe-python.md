# B-242: Python の重複をまとめる

項目: `docs/backlog/B-242.md`。動きは変えない。flow の状態と `plugins/` は触らない。

## 変更

1. `shared/flow/solo_gh.py` に `item_branch_re(cfg, item_id=None)` を置く(`id` と `n` の名前付きグループ)。
   `solo_branch` が `solo_gh` を import するので、定義は `solo_gh` 側に置く。新しいモジュールは作らない。
2. `solo_branch.py`、`solo_gh.py`、`solo.py`、`solo_loop.py` の各正規表現をこの関数の呼び出しに置き換える。
3. `opencode_db_path` は `usage.py` の定義を残し、`solo_loop.py` は import する。

## テスト

- `tests/test_solo_dedupe.py`: 関数の一致・不一致とグループ、`solo_loop.opencode_db_path` が `usage` のものと同一であること。
