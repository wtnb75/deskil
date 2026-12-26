# B-207: loop の項目を worktree 上で実装する

決定と受け入れ条件は `docs/backlog/B-207.md`。各手順はテストを先に書き、失敗を確認してから実装する。
新しいモジュールは作らない（保護対象の `pyproject.toml` を変えないため）。

## 手順

1. `solo -C <dir>`: `shared/flow/solo.py` の parser に追加し、`contextlib.chdir` で実行する。存在しないディレクトリはエラー。
2. `solo loop worktree add|remove <ID> --run <id>`（`solo_loop.py`）
   - `add`: `origin/<default>` の detached worktree を `.solo/cache/loop/<run>/<ID>` に作る。`.solo/config.toml` がなければ削除して失敗。
   - `remove`: 対象がなければ何もせず成功。変更があれば項目ブランチに WIP commit（`--no-verify`、ツールの状態は除く）。
     commit できない場合（detached、別のディレクトリを指す git など）は残して非ゼロ。
3. `loop finish`: 項目ブランチは従来どおり detach。ほかはクリーンで fast-forward できるときだけ進める。
4. `loop report`: rejected の件数を origin のツリーから数える（失敗時はローカル）。
5. `doctor`: 残った項目の worktree を warning で報告する。
6. flow と agent
   - `impl/flow.toml`: 引数 `dir`（既定 `.`）と、`-C` を使う共通ルール。レビュー系の状態に外部スキルの代替手順。
   - `loop/flow.toml`: `next` で worktree を作り、成功経路は `mode_check` の前の `cleanup` で、失敗経路は `fail` の中で削除する。
     `finish` を wiki 更新の前に移す。
   - `impl-worker.md`、`loop/SKILL.md`。
7. `README.md`、`docs/attack-surface.md` の追記。
