# B-213: 空白だけが違うコミットを取り込み済みにしない 実装計画

## 方針

`git cherry` の判定は残し、`-`（取り込み済み）のコミットだけを `git patch-id --verbatim` で確かめ直す。

## 変更

1. `shared/flow/solo_publish.py`
   - `solo_branch.py` のパッチ ID の補助（引数と `patch-id` の呼び出し）を移して共有する。
   - `unmerged_commits`: `-` のコミットの verbatim なパッチ ID が `ref..base` のどのコミットにもなければ、未取り込みとして返す。順序は `git cherry` のまま。パッチ ID のない空のコミットは `git cherry` の判定のままにする。
2. `shared/flow/solo_branch.py`: `_is_squash_merged` を移した補助に合わせる（動作は変えない）。
3. `shared/flow/solo_doctor.py`: git の最小版を 2.39 にする。
4. 設計書 `docs/superpowers/specs/2026-12-08-solo-design.md` の `doctor` と `sync` の記述をそろえる。

## テスト

- `tests/test_solo_publish.py`: インデントだけが違うコミット、個別に rebase 済みのコミット、空のコミット。squash merge 済みは既存のテスト。
- `tests/test_solo_sync.py`: 非 0 で終了し、ブランチと HEAD が変わらない。
- `tests/test_solo_doctor.py`: 2.38 は古い、2.39 は通る。
