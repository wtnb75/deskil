# B-180 merge --check-only 実装計画

仕様: `docs/backlog/B-180.md`。前回の試行(`solo/B-180`)は参考にするだけで、現在の `main` に手で書き直す。

## 変更

- `shared/flow/solo_loop.py`: `LoopRun` に `handed_over: list[dict]`(`{"id", "url"}`、既定は空)を足す。
- `shared/flow/solo_merge.py`: `merge(cfg, item_id, run_id, sleep, now, check_only=False)`。
  検査は通常の `merge` と同じ経路を通し、`gh pr merge` の直前で URL を返す。
  成功の記録は `_record_success(cfg, item_id, run_id, handed_over_url=None)` にまとめる。
  `check_only` の成功は、`run_id` が指定されたときだけ記録する。
- `shared/flow/solo.py`: `merge` に `--check-only` を足し、成功時は `checked: <url>` を出す。
- `README.md`: `--check-only` と `handed_over` を書く。

## テスト (`tests/test_solo_merge.py`)

- 成功: `pr merge` を呼ばず、`handed_over` に記録し、`processed` +1、連続失敗 0、`merged` は空。
- `--run` なしの成功は、実行の記録を変えない。
- `--run` なしの拒否は、通常の `merge` と同じく最新の実行の `refusals` に残る。
- 拒否: 受け入れ条件の印、build、test、lint、CI、コンフリクト。
- CLI の出力と終了コード。
- `handed_over` がない古い実行の記録も読み込める。
