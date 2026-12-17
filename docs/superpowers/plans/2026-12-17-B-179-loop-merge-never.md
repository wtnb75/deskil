# B-179 loop の merge = never モード 実装計画

依存する B-180（`merge --check-only`）は実装済み。この項目は設定、実行の記録、flow の分岐、report、README を担当する。

## 変更

1. `shared/flow/solo_config.py`: `LOOP_DEFAULTS` に `merge = "auto"` を足し、`MERGE_VALUES = ("auto", "never")` で `_problems` が不正値を指摘する。
2. `shared/flow/solo_loop.py`: `LoopRun.merge_mode`（`merge` / `handoff`、既定 `merge`）を足し、`start_run` が設定から決めて保存する。`mode(cfg, run)` が `merge` か `handoff` を返す。`report` に `handed over:` を足す。
3. `shared/flow/solo.py`: `deskil solo loop mode [--run ID]` を足す。
4. `plugins/solo/skills/loop/flow.toml`: 独立レビューのあと（`review_check` の skip、`review` の clean、`review_fix` の fixed）を `merge_mode` ステートに向け、`merge` / `handoff` に分岐する。`handoff` ステートは `deskil solo merge <ID> --check-only --run <記録 ID>` を実行し、成功なら `next`、拒否なら `fail`。
5. `README.md`: `loop` の節に `merge = "never"` を書く。
6. テスト: `tests/test_solo_config.py`、`tests/test_solo_loop.py`、`tests/test_solo_skills.py`（経路）。

## 方針

- モードは `loop start` で記録に固定する。実行中に設定ファイルが変わっても切り替わらない。
- 旧い記録（`merge_mode` なし）は `merge` として読む。
- `--run` 上書きは入れない（項目の判断どおり）。
