# B-178: `.solo/config.toml` の JSON Schema 実装計画

## 方針

- 生成は `shared/flow/solo_config.py` の `config_schema()` に置く。定数と同じ場所にあり、`pyproject.toml`（`py-modules`、保護パス）を変えずに済む。
- 説明文は同じモジュールの辞書 `SCHEMA_DESCRIPTIONS` に置く。
- 集合（`KNOWN_KEYS` の値、`MODULE_KEYS`、`PATTERN_KEYS`）は、並べ替えてから使う（出力を毎回同じにする）。
- 値どうしの関係と実在の確認は、`deskil solo lint` に残す。

## 変更

1. `tests/test_solo_schema.py`（新規、先に書く）と、`tests/test_schema_file.py` の Taplo のテスト（規則が 2 つになる）。
2. `shared/flow/solo_config.py`: `config_schema()`。
3. `shared/flow/solo.py`: `schema` サブコマンド（設定がなくても動く）。
4. `shared/flow/solo.schema.json`: コマンドの出力をコミットする。
5. `.taplo.toml`: `.solo/config.toml` 向けの規則。
6. `plugins/solo/skills/init/flow.toml`（`propose_config`）と `README.md`: 使い方の案内。

## 確認

`deskil solo run test` と `deskil solo run lint`。
