# B-215: 保護パスの親の symlink / gitlink を拒否する

## 変更

- `shared/flow/solo_publish.py` の `matches_protected`: 変更されたパスが保護パスの親の位置にある場合も一致とする（大文字小文字は区別しないまま）。`_is_protected` はこれに合わせて簡単にする。
- `shared/flow/solo_merge.py` と `shared/flow/solo_security.py` の `git diff`: `merge` は `--ignore-submodules=none`、セキュリティ検査と `solo diff` は `--ignore-submodules=dirty` を付ける。`.gitmodules` の `ignore = all` があると、gitlink が差分の一覧から消える（scratch のリポジトリで確認した）。

## テスト（先に失敗させる）

- `tests/test_solo_merge.py`: `.claude`（symlink、gitlink、大文字違い、`ignore = all`）、`.github` と `.github/workflows` の symlink、`protected_paths` の親の symlink を拒否する。無関係な symlink、`.claude-x`、`.github-old` は通る。
- `tests/test_solo_security.py`: `.claude` の symlink と gitlink が sensitive path に出る。
- 最後に `deskil solo run test` と `deskil solo run lint`。
