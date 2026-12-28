# B-234 設定値と項目ファイルの入力検証 実装計画

1. `shared/flow/solo_config.py`: `loop.merge_method` を `squash` / `merge` / `rebase` に限り、スキーマにも列挙する。`project.backlog_dir` は `modules.path` と同じ検査（相対パス、`..` なし）にかける。
2. `shared/flow/solo.schema.json`: `deskil solo schema` の出力から作り直す。
3. `shared/flow/solo_items.py`: 読めない項目ファイルを、ファイル名を示す `SoloError` にする。`load_items` を通らない読み込み（`solo_merge.py` のブランチの項目、`solo_publish.py` が運ぶ項目）も同じ読み込み関数を使う。
4. テストを先に書く（`tests/test_solo_config.py`、`tests/test_solo_schema.py`、`tests/test_solo_items.py`、`tests/test_solo_publish.py`、`tests/test_solo_merge.py`）。
