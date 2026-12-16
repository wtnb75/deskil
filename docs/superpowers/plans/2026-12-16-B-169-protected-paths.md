# B-169: 保護パス判定を大文字小文字を区別しない共通関数にする

## 方針

`shared/flow/solo_publish.py` に `matches_protected(path, prefixes)` を追加し、`path.casefold()` と接頭辞の `casefold()` を比べる。
保護パスの判定はすべてこの関数を、モジュール属性（`solo_publish.matches_protected`）として呼ぶ。

## 変更

1. `solo_publish.py`: `matches_protected` と `OWNER_PATHS` を追加する。`_is_protected`（「含む」側の判定は残す）と `collect_changes` が使う。
2. `solo_merge.py`: `OWNER_PATHS` は `solo_publish.OWNER_PATHS` を使い、設定・`.claude/` と CI の判定を共通関数にする。
3. `solo_security.py`: `is_owner_path` を共通関数にする。
4. `README.md` と `docs/security.md`: 大文字小文字を区別しないことが `merge` とセキュリティ検査にも当てはまると書く。

## テスト

- 大文字小文字の違うパスは、大文字小文字を区別しないファイルシステムでは小文字の既存ファイルに吸収されるので、
  git の index に直接登録して（`hash-object` と `update-index --cacheinfo`）PR を作る。
- 修正前のコードで失敗することを確かめてから実装する。
- `publish`、`merge`、セキュリティ検査が `matches_protected` を呼ぶことを、差し替えた関数で確かめる。
