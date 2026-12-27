# B-220: 作業用の worktree に `.worktreeinclude` の無視ファイルをコピーする

## 対象ファイル

- `shared/flow/solo_branch.py`: 対象の選定、コピー、コピーした一覧の記録と、commit からの除外
- `shared/flow/solo_loop.py`: `add_worktree` でコピーする
- `shared/flow/solo_merge.py`: 検査用の worktree でコピーする
- テスト (`tests/test_solo_include.py`)、`README.md`、設計書

## 方針

1. 対象は、実行中の checkout の `.worktreeinclude`（通常のファイルのときだけ）で決める。`git ls-files --others --ignored` を `--exclude-from` と `--exclude-standard` の 2 回実行し、共通部分を取る。ツールの状態ディレクトリ、ネストしたリポジトリ、symlink は除く。
2. コピー先に何かがあれば上書きしない（ブランチのファイルを優先する）。親が symlink や通常のファイルなら飛ばす。
3. コピーする一覧は、コピーの前に worktree の git ディレクトリへ NUL 区切りで記録する。
4. 記録したパスは、`_stage_all` で merge-base の内容に戻し、`dirty_entries` からも除く。`solo commit`、WIP commit、レビュー用の diff に入らない。
5. 検査用の worktree では、base との結合の後、build / test / lint の前にコピーする。`prepare_worktree` は変えない（`publish` も使うため）。
