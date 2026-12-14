# B-145 実装計画: merge とセキュリティ検査の設定を持ち主のものにする

## 方針（B-145 の決定どおり）

1. `shared/flow/solo_config.py`: 設定の文字列から `Config` を作る `load_config_text(root, text)` を足す（`load_config` はこれを使う）。
2. `shared/flow/solo_merge.py`:
   - `_merge` で `git fetch` のあと、`git show origin/<デフォルトブランチ>:.solo/config.toml` を読んで検査設定に使う（`root` は作業ツリーのまま）。読めない・不正なときは `MergeRefused`。
   - ループ実行の `[loop]` 上書き（`run.overrides`）は、origin の設定にもう一度かける。
   - `_check_workflows_untouched` を拡張し、`.solo/config.toml` と `.claude/` の変更も拒否する（許可の設定は作らない）。
3. `shared/flow/solo_security.py`: `collect` で `.solo/config.toml` を変更の一覧に残し、`.solo/config.toml` と `.claude/` を sensitive path とみなす（バックログのパスだけを除外する）。
4. `docs/security.md` の「すでにある防御」を直す。
5. テスト: `tests/test_solo_merge.py` と `tests/test_solo_security.py` に、受け入れ条件ごとのテストを足す。
