# B-251 未レビューの項目の実マージを `merge --run` でも拒否する

方針: 「レビュー不要」か「レビュー済み」の記録がある項目だけを実マージする。付け忘れは拒否する側に倒れる。

## 変更

1. `shared/flow/solo_loop.py`
   - `LoopRun.reviews`(項目 ID → `skip` / `reviewed`)を足す。古い記録は空として読める。
   - `record_review` / `clear_review` と定数 `REVIEW_STATES` を足す。書き込みは `updating` のロック内。
2. `shared/flow/solo.py`
   - `review-signals --run` は、checkout 中の項目ブランチから項目 ID を取る。`skip` は記録してから出力し、記録できなければエラーにする。`run` はその項目の記録を(値を問わず)消す。
   - `loop review-state <ID> --run R [--reviewed]` を足す。`reviewed` / `skip` / `unreviewed` を出力し、`--reviewed` は先に記録する。
3. `shared/flow/solo_merge.py`: `--run` 付きの実マージは、記録がなければ拒否する。
4. `plugins/solo/skills/loop/flow.toml`
   - `review`: 使える返答を得た項目を記録する。
   - `merge`: `loop report` の `limit:` を読まず、`review-state` で分ける。
5. テストと文書(設計書、`docs/attack-surface.md`)を更新する。

## やらないこと

- 記録を commit の SHA に結び付けない(レビュー後の修正で head は動く)。
- `--check-only` と `--run` のない `merge` は変えない。
