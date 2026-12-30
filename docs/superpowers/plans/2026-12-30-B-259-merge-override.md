# B-259: loop の引数による merge の上書き

## 方針

- `[loop] allow_merge_override`（真偽値、既定 `false`）を足し、スキーマを作り直す。`PUBLISHABLE_SETTINGS` には入れない。
- `loop start` の `merge=auto` / `merge=never` は、数値の `overrides` と分けて、記録の `merge_override`（既定 `None`）に持つ。
- `loop start` は、設定が `never` で許可がないときの `merge=auto` を、記録を作る前に拒否する。判定は origin との設定一致の確認の後に行う。
- `merge_mode` は、上書きがあればそれ、なければ設定から決める。
- `merge --run` の実マージは、記録の上書きが `never` なら拒否する。origin の設定が `never` なら、上書きが `auto` で、かつ origin の `allow_merge_override` が `true` の場合だけ通す。
- `with_loop_overrides` は数値キー（`LOOP_INT_RANGES`）だけを重ねる。記録の `overrides` を書き換えて `merge` や許可キーを差し込めないようにする。
- `loop report` の overrides の行に `merge=...` を出す。
- ドキュメント: loop の `SKILL.md` / `flow.toml`、README、設計書、`solo.py` のヘルプ。

## テスト（先に書く）

- `tests/test_solo_config.py` / `test_solo_schema.py`: 型とスキーマ。
- `tests/test_solo_loop.py`: 受け付ける値、不正な値、2 回の指定、許可がない場合、`loop mode`、report。
- `tests/test_solo_merge.py`: 実マージ、記録の書き換え、手元だけの許可、`merge=never`。
- `tests/test_solo_publish.py`: `loop.allow_merge_override` の拒否。
