# B-245: 未 push の commit にあるバックログの変更を黙って無視しない

## 方針

- `shared/flow/solo_branch.py` に `unpublished_backlog_commits(cfg)` を足す。HEAD にあって origin のどのブランチにもなく、バックログディレクトリか `.solo/config.toml` に触れる commit を返す。
  - デフォルトブランチにない候補がなければ通信しない。あれば `git fetch --prune origin` をしてから、origin のどのブランチにもないものを数える。
  - 次のものは、デフォルトブランチに同等の内容があるとみなして除く。
    - 同じパッチがある（`unmerged_commits`）。
    - 触れたパスの内容が、HEAD とデフォルトブランチで同じ。
    - その commit を含む範囲が、1 つの commit に squash マージされている（`_is_squash_merged` に `ref` を渡す）。
  - merge commit は、どの親とも違い、git の自動マージの結果とも違うパス（衝突の解決やマージ中の編集）がある場合だけ数える（親が 3 つ以上の場合は、どの親とも違うパス）。
- `solo_loop.start_run` は、該当があれば実行の記録を作る前に `SoloError` にする。
- `solo.cmd_publish` は、`publish` を呼ぶ前に「この commit は運ばれない」と知らせる（`nothing to publish` の場合にも出る）。調べられなくても `publish` は止めない。
- テストの `settle()` は、準備の commit を origin に push する。
- 設計書の「開始時の確認」と `publish` の節を更新する。
