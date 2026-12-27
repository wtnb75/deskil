# B-225: 秘密情報を含む reason-file でも `loop fail` が失敗を数える

## 方針

- `shared/flow/solo_config.py`: `read_cache_text` にキーワード引数 `refuse_secret`（既定 `True`）を足す。場所、symlink、空、長さ、UTF-8 の検査は常に行う。
- `shared/flow/solo_loop.py`: `loop fail` 専用の `read_fail_reason_file` を足す。`refuse_secret=False` で読み、切り詰めずに返す（500 文字で切ると秘密情報が途中で切れて検査に当たらなくなる）。伏せる処理と切り詰めは `fail_item` の `safe_reason` が行う。
- `shared/flow/solo.py`: `loop fail` だけ新しい読み込みを使う。`areas skip` と `loop note` は変えない。

## テスト（`tests/test_solo_loop.py`）

- 秘密情報を含む理由ファイルの `loop fail`（PR あり / なし）: 失敗が数えられ、出力、実行記録、PR に秘密情報が出ない。
- 500 文字の境界をまたぐ秘密情報も出ない。
- `.solo/cache/` の外の理由ファイルと、秘密情報を含む `loop note` は拒否し、何も記録しない。
