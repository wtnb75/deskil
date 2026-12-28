# B-250: 新しい項目の `parallel` の既定値

`[project] default_parallel`（真偽値、既定 `false`）を追加する。`true` のとき `deskil solo new` は `parallel = true` を書き、refine は具体的な理由があるときだけ `false` にする。`new` のオプションは足さない。

1. `tests/test_solo_default_parallel.py` を書いて失敗を確認する（`true` / 未指定 / `false` / 真偽値でない値）。
2. `shared/flow/solo_config.py`: 既知のキー、説明、schema、型の検査、`Config.default_parallel`。
3. `shared/flow/solo_items.py` の `new_item_text` と `shared/flow/solo.py` の `cmd_new`。
4. `shared/flow/solo.schema.json` を `solo.py schema` で再生成する。
5. `plugins/solo/skills/refine/flow.toml` の `write_ready` に基準を書き、`deskil flow lint` で確認する。
6. 設計書と `README.md` に追記する。
