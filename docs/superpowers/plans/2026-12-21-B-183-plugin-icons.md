# B-183 プラグインアイコンの実装計画

仕様: `docs/backlog/B-183.md`。

## 決めたこと

- `jdenticon@3.3.0` に版を固定し、`pnpm dlx` で実行する（作り直しても差分が出ないようにする）。
- 文字列は `deskil-<プラグイン名>`（`deskil-deskil`、`deskil-solo`、`deskil-deskil-panel`）。大きさは 512 px、ほかは既定値。
- `version` は足さない。

## タスク

1. `tests/test_plugin_icons.py` を先に書き、失敗を確かめる（PNG の署名と `IHDR` を標準ライブラリで読む）。
2. `Taskfile.yml` に `icons` タスクを足し、`plugins/{deskil,solo,deskil-panel}/.claude-plugin/icon.png` を生成する。
3. 2 回作り直して差分がないこと、`claude plugin validate` に `ICON_MISSING` がないこと、`task test` が通ることを確かめる。
