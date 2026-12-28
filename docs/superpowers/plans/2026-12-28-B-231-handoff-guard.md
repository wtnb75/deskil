# B-231: handoff 指定でも実際にマージされる経路を塞ぐ

## 変更

1. `shared/flow/solo_loop.py` の `load_run`: 指定された実行 ID は `check_run_id` で形式を確かめる（ID を省いたときの最新の記録の選び方は変えない）。
2. `shared/flow/solo_merge.py`:
   - `--run` があるときは、記録が読めなければ `MergeRefused` にする（`--check-only` も同じ）。
   - `--run` があり実マージのときは、記録の `merge_mode` が `merge` でなければ拒否する。
   - 同じく、origin の設定が `loop.merge = "never"` なら拒否する（worktree を作った後、CI を待つ前）。
   - `--run` のない手動の `merge` は変えない（B-180）。
3. `plugins/solo/skills/loop/flow.toml` の `mode_check`: `merge` は `merge` と出力されたときだけにし、失敗は `failed` で `fail` に進める。

## テスト

- `tests/test_solo_merge.py`: 読めない記録、記録の handoff、origin の `never`、`--check-only`、手動の `merge`。
- `tests/test_solo_loop.py`: `load_run` の実行 ID の形式。
- `tests/test_solo_skills.py`: `mode_check` の失敗が `fail` に進むこと。

## 文書

設計書のマージ条件と `docs/attack-surface.md` に規則を足す。
