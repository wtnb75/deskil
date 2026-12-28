# B-235: publish --include でも protected_paths を確かめる

## 方針

- `shared/flow/solo_publish.py`: `origin/<デフォルトブランチ>` の `.solo/config.toml` から `protected_paths` を読み、`git fetch` の後、ブランチを作る前に確かめる。
  - 対象は `--include` の指定と、実際に集めた変更（ディレクトリやワイルドカードの展開先）。比較は `merge` と同じ `matches_protected`。
  - 常に運ぶパス（バックログ、設定、`docs/attack-surface.md`）の変更は対象外。`--include` で明示した場合は拒否する。
  - origin に設定がなければ一覧は空。読めない設定は拒否する（手元の設定には戻らない）。
- `shared/flow/solo_config.py` と `solo.schema.json`: `protected_paths` の説明に `publish --include` を足す。
- `shared/flow/solo.py`: `publish` の説明に拒否することを足す。
- 設計書の `publish` の行を直す。
- テストは `tests/test_solo_publish.py`。
