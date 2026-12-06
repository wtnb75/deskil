# B-083 deskil 以外のスキルを書き方の基準でレビューする: 実装計画

基準は `plugins/deskil/skills/flow-author/writing.md`（以下の「基準」は同ファイルの番号）。
対象は `deskil-dev` の 5 スキルと `feature-a` の `review-loop`。ステートの追加・削除・改名はせず、動作を保って文言だけを直す。
`impl/decide-part.toml` は `decide/flow.toml` へのシンボリックリンクなので、decide の変更は impl にも反映される。

## 直すもの

| ファイル | 基準 | 場所 | 問題 | 直し方 |
|---|---|---|---|---|
| decide/SKILL.md | 4 | 本文の 2 段落 | スコープの読み方と、バッチの相談・defer の規則が flow の `pick`、`options` と重複 | 2 段落を削除する |
| decide/flow.toml | 3 | `lint` | `ok_ready` / `ok_not_ready` を、このステップの結果だけでは判定できない | ready にした項目があるかの確認をプロンプトに加える |
| decide/flow.toml | 2 | notes、`pick`、`investigate` | 判断に使わない理由の説明。`this project writes docs/ in Japanese` は配布先では誤りになる | 削る |
| add/flow.toml | 2 | notes | 同上（`this project writes docs/ in Japanese`） | 削る |
| impl/flow.toml | 2 | `pick`、`offer_decide`、`after_decide`、`prepare`、`triage` | 判断に使わない理由の説明 | 削る |
| triage-rejected/flow.toml, SKILL.md | 2, 4 | notes | 「ユーザーが頼んだときだけ実行する」は開始後のステップでは使えない。件数のしきい値がないことは `read` の選択肢で足りる | 前者を SKILL.md に移し、後者を削る |
| review-loop/prompts/fix.md | 1, 4 | 末尾 | 「戻ってテストを再実行する」は flow の `goto` と重複 | 削る |

`prio` は直す点なし。

## 意図して残すもの

- 「`cd` しない」の note: テストが文言を固定している。
- `impl` の `classify`、`security_review` の長い説明: 誤判定やフローの停止を防ぐために読み手が必要とする。
- `impl` の `review` の分岐条件の具体化: 基準そのものの見直し（B-085）で扱う。

## テスト

SKILL.md に規則があることを要求している `test_decide_batch_consults_items_with_open_points_one_by_one` は、
重複を固定しているので、「flow にあり SKILL.md にはない」ことを確認する形に変える（意図した仕様変更）。
各修正には、先に失敗するテストを追加する。確認は `task test`、`task lint`、`task lint-flow`、`deskil flow fmt --check`。
