# B-159: プロジェクトごとのスキル上書き 実装計画

## 方針

- 設定は `.solo/config.toml` の `[skills.<skill>.<state>]`。キーは `prompt_append` / `prompt` / `prompt_base_sha256` / `max_visits`。
- 合成は `deskil.py` の overlay。`flow.py` には汎用の口（`set_overlay` / `main(overlay=...)`）だけを足し、solo を import しない。
- overlay は読み込んだ定義（辞書）を lint の前に書き換え、変更の指紋を定義のハッシュに混ぜる（実行中の設定変更を検知する）。

## 変更するファイル

1. `shared/flow/solo_skills.py`（新規）: 形の検査、上書きの適用、`prompt_base_sha256` の照合、solo プラグインの `skills/` の探索、lint 用の検査。
2. `shared/flow/flow.py`: overlay の口。`Definition.warnings`、開始時の警告、`lint` への警告の反映、ハッシュへの指紋。
3. `shared/flow/deskil.py`: `skill_overlay`（solo プロジェクトの solo プラグインの flow だけに効く）。
4. `shared/flow/solo_config.py` / `solo_lint.py`: `[skills]` の読み込みと検査（`deskil solo lint`）。
5. `pyproject.toml`: `solo_skills` を同梱。

## テスト

`tests/test_solo_skills.py`: 追記、置換と SHA-256、`max_visits`、範囲外・未知のスキル・ステート・キー、`run` / `delegate`、`[security]`、`lint` / `dry-run` が合成後を見ること、`flow.py` が solo を import しないこと。

## ドキュメント

README（英語）と設計書の「設定」に書き方と上書きできない範囲を載せる。
