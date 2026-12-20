# プロジェクトのルール

## 言語

- ソースコードのコメント、ログ、エラーメッセージ、`README.md` は英語で書く。
- 設計書、実装計画、バックログなど、`docs/` 配下のドキュメントは日本語で書く。

## 共有スクリプト

- `plugins/*/scripts/` 配下のスクリプト（`backlog.py`、`common.sh`）は、`shared/` 配下の実体へのシンボリックリンクである。
- スクリプトを編集するときは、リンクではなく実体（`shared/backlog/backlog.py`、`shared/scripts/common.sh`）を編集する。リンクへの書き込みは拒否される。
- `flow.py` は同梱せず、導入済みの `deskil` コマンド（`deskil flow …`）で呼ぶ。実体は `shared/flow/flow.py`。このリポジトリで `flow.py` を直すときは、`uv tool install --editable .` で作業ツリーのエンジンを使う。

## バックログ

- 初版では「やらない」と決めたアイデアや、後で確認する事項は、決めたその場で `docs/backlog/` に項目として追加する（`solo:idea` を使う。`deskil solo new` で項目を作り（ID はこのコマンドが採番する）、`deskil solo lint` で確かめる）。
- 書式は設計書 `docs/superpowers/specs/2026-12-08-solo-design.md` の「ファイル配置と形式」に従う。項目は 1 項目 1 ファイル（`docs/backlog/B-NNN.md`、TOML front matter + 本文、受け入れ条件は `## Acceptance`）。
- 追加・優先度・判断・実装は `solo` のスキル（`idea` / `prio` / `refine` / `impl` / `triage`）で行う。変更は未 commit のまま残るので、反映は `deskil solo publish`。
- 設計書の「非ゴール」には、バックログの ID（`B-NNN`）を参照として書く。
- 突発的な修正や小さな実装は、バックログに載せずに直接実装してよい（`solo:impl` を通さなくてよい）。バックログに載せるのは、見送った案や後で確認する事項だけにする。
- バックログを使わずにブランチを切るときも、先に `git fetch origin` をして、`origin/<デフォルトブランチ>` から切る（`git switch -c <name> origin/main --no-track`）。
