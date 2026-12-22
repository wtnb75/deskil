# B-196: solo loop の実時間の停止条件

## 方針

- `loop start` の引数に `max_minutes=N`（1〜10080）と `until=HH:MM`（ローカル時刻）を足す。`[loop]` のキーではないので、`LOOP_DEFAULTS` / `LOOP_INT_RANGES` / 実行の `overrides` には入れない（設定ファイルに書くと未知のキーになり、`merge` の設定にも混ざらない）。
- 期限は `loop start` で UTC オフセットつきの絶対時刻にして `LoopRun.deadline` に残す。両方あれば早い方。`until` が開始時刻以前なら翌日。
- `loop next` は期限以後なら `stop deadline: ...` を返す。gh や git の失敗に隠れないように、それらより前に調べる。実装中の項目は打ち切らない。

## 変更するファイル

1. `tests/test_solo_loop.py`, `tests/test_solo_skills.py`: 先にテストを書く。
2. `shared/flow/solo_loop.py`: 引数の解析、期限の計算、`next_item`、`report`。
3. `shared/flow/solo.py`: `loop start` が 2 行目に期限を表示する。ヘルプ。
4. `plugins/solo/skills/loop/flow.toml`, `SKILL.md`: 2 つの指定と言い方の変換。
5. `README.md`, `docs/superpowers/specs/2026-12-08-solo-design.md`: 説明。
