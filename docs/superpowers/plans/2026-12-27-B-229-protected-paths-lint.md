# B-229: 一致しない protected_paths を lint で指摘する

## 変更

- `shared/flow/solo_config.py`: `Config` を組み立てるときに `protected_paths` の先頭の `./` を取り除く。`merge` と `security-signals` の両方に効く。
- `shared/flow/solo_security.py`: 追跡ファイルに一致しない項目を返す関数を足す。比較は `merge` と同じ `matches_protected` を使う。
- `shared/flow/solo_lint.py`: その項目を `lint` の指摘にする。
- `docs/attack-surface.md`: 上の挙動を書き足す。

## テスト

- lint: 打ち間違いと未追跡だけの一致は指摘し、ディレクトリ指定と大文字小文字違いは指摘しない。
- `merge` と `security-signals`: `./` 付きの指定が効く。
