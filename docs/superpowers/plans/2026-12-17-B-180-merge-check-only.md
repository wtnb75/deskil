# B-180: `deskil solo merge --check-only` 実装計画

## 方針

`merge` と同じ検査の経路を通し、`gh pr merge` の直前で分岐する。検査は 2 通りに分けない。

## 変更

- `shared/flow/solo_loop.py`: `LoopRun` に `handed_over`(`{"id", "url"}` の一覧、既定は空)を足す。既定値があるので、古い実行の記録も読める。
- `shared/flow/solo_merge.py`: `merge` / `_merge` に `check_only` を足す。検査とワークツリーの後片付けの後で分岐する。`--run` が指定され、記録が見つかるときだけ、`handed_over`・`processed`・`consecutive_failures` を更新する。拒否の記録は、既存の経路のまま。
- `shared/flow/solo.py`: `merge` に `--check-only` を足し、成功時に `checked: <url>` を出す。
- `README.md`: `--check-only` と `handed_over` を書く。

## テスト(`tests/test_solo_merge.py`)

- 成功時は `pr merge` を呼ばず、記録の `handed_over`・`processed`・連続失敗が更新され、`merged` は増えない。
- `--run` がなければ、記録を更新しない。
- 条件を満たさないとき(印の不足、build / test / lint、CI、コンフリクト)は、拒否が `refusals` に残る。
- CLI の出力と終了コード。

## 範囲外

`loop report` の表示と `loop` の flow は、B-179 が扱う。
