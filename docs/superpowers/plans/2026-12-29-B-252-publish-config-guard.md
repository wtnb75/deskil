# B-252: publish で保護に関わる設定の差異を拒否する

## 方針

`publish()` は fetch の後に origin のデフォルトブランチの設定を 1 回読む（`_config_on`。読めなければ拒否、なければ比較しない）。
`--include` の保護パスの拒否、競合の確認の後に、手元の設定と origin の設定を読み込んだ値で比べる。

- `project.backlog_dir`: 常に比べる。
- `[security]` の 3 キー、モジュールの保護対象、`loop.merge`: `.solo/config.toml` が運ぶ変更に含まれるときだけ比べる。
- モジュールの保護対象は `{名前: 実効の glob}`（`sensitive_paths` のないモジュールは含めない）で比べる。

## 作業

1. `tests/test_solo_publish.py` にテストを足し、失敗を確かめる。
2. `shared/flow/solo_config.py` に `module_globs` を置き、`solo_security.sensitive_globs` で使う。
3. `shared/flow/solo_publish.py` に `_refuse_config_change` を足し、`publish()` から呼ぶ。
4. `README.md` と、この変更で誤りになる記述を直す。
