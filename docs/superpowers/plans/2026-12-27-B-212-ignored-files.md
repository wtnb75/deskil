# B-212: ブランチの切り替えで無視ファイルを上書きしない

## 方針

- `shared/flow/solo_branch.py`: `switch --no-overwrite-ignore` を実行し、git の stderr 全体（上書きされるパスを含む）を理由にする `switch()` を追加する。`sync_default` と `create_branch` が使う。`sync_default` の失敗時に元のブランチへ戻す `switch` にもオプションを付ける。
- `shared/flow/solo_loop.py`: `finish` の detach は `switch()` を使い、失敗したら `stayed on ...` を返す。
- `shared/flow/solo_publish.py`: `_sync_working_tree` は、公開した変更を取り消す前に、移動先が上書きする未追跡ファイル（無視ファイルを含む）を調べる。ある場合は何も変えずに、そのパスを理由にする。`reset --keep` にはオプションがないので、この事前確認が守る。`merge --ff-only` には `--no-overwrite-ignore` も付ける。
- 事前確認はパスの存在をファイルシステムに聞く。大文字小文字を区別しないファイルシステムと、ファイルとディレクトリが入れ替わる場合も検出できる。

## テスト

`tests/test_solo_sync.py`、`test_solo_branch.py`、`test_solo_loop.py`、`test_solo_publish.py` に、重なる場合（何も変わらない）と重ならない場合を追加する。
