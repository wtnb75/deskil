# B-208: modules が重ならない項目を組で並列に実装する

決定と受け入れ条件は `docs/backlog/B-208.md`。各手順はテストを先に書く。新しいモジュールは作らない。

## 手順

1. 設定と項目: `[loop] parallel`（1〜100、既定 1、実行ごとの上書き可、schema と説明）。項目の `parallel = true|false`（`solo set`、`lint`）。
2. ロック: `atomic.py` に fcntl のファイルロック（待ち時間に上限）。
   - loop の記録は、ロック → 読み直し → 変更 → 保存だけを囲む（`next`、`note`、`fail`、`merge` の記録）。
   - `solo_publish.git` の `fetch` と `push` を、git の共通ディレクトリのロックで直列にする。
3. 組の選択（`next_item`）: 先頭の選び方は変えない。先頭が並列可能なときだけ、重ならない後続を足す。
   `path` の入れ子は重なりとして扱う。件数は `parallel`、`max_open_prs - open`、`max_items - processed` の最小値。
4. `merge`: 土台が古ければ、一時 worktree で `git merge --no-commit` してから検査する。`mergeable` の待ちを延ばす。
5. `loop report`: 結果が記録されていない `tried` の項目を出す。
6. flow と agent: 状態は増やさず、各状態が組の全項目を処理する。`implement` / `review_fix` の `delegate` を外し、
   worker には ID、worktree、flow の場所だけを渡す。refine の flow に印の指示を足す。
7. README、`docs/attack-surface.md`、設計書。

## 既知の制限

- ブランチ保護で「最新であること」を必須にしていると、組の 2 件目以降のマージは拒否される（自動リベースはしない。B-209）。
