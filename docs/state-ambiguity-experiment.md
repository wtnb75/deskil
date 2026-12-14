# 実験: ステート単体で読ませて曖昧なプロンプトを見つける（B-084）

実施日: 2026-12-06

## 結論

- 読ませた 5 ステートのうち、事前に決めた基準で曖昧と判定したのは `offer_decide` の 1 つ。`pick`、`plan`、`classify`、`triage` は一致した。
- 読み手は答えの中でプロンプトの不足も指摘した。`pick` と `plan` の指摘は、答えの食い違いだけを見ると拾えない。
- 残りの 3 ステート（`prepare`、`verify`、`review`）は、トークンの上限のため読ませていない。
- `flow-review` の手順にするかは B-089 で決める。

## 方法

- 対象の定義: `plugins/deskil-dev/skills/impl/flow.toml`（当時のパス。B-157 で削除済みで、当時の記録として残す）
- `deskil flow dry-run` の出力を `---` で分け、1 ステート分（プロンプト、Notes、`next` コマンドの案内）を 1 ファイルにした。手は加えていない。
- 1 回ごとに新しいサブエージェント（`general-purpose`、モデルの指定なし。実行元のセッションは `claude-sonnet-5-5`）を起動し、そのファイルだけを Read で読ませた。ツールの使用は全回 1 回だった。
- 1 ステートにつき 3 回。判定は実装するセッションが行った。

### 質問文

全回で同じ文を使い、`<STATE>` だけを変えた。

```text
Read the single file <scratch dir>/<STATE>/state.txt with the Read tool.
It is the complete text an agent receives for one step of a workflow.
Apart from that one Read, do not use any tool, do not read other files, do not run commands, and do not carry out the step.
Answer only from that text, in Japanese, in 250 characters or fewer per question:
Q1: What do you do in this step? List the concrete actions in order.
Q2: What condition means the step is finished, and what exactly do you run or report then?
If something is unclear, still give your single best answer.
```

### 判定の基準（答えを読む前に固定した）

- 言い回しが違っても意味が同じなら一致とする。
- ある答えだけがする（または禁じる）行動、違う終了条件、違う結果ラベルや次のコマンドは、食い違いとする。
- 字数の制限で触れていないだけの細部は、起きることが変わらない限り食い違いとしない。
- 3 つの答えのどれか 2 つの間で Q1 か Q2 が食い違えば、そのステートは曖昧とする。

## 打ち切りと対象の選び方

- 最初の `pick` の 3 回で、1 回あたり約 3.2 万トークンと分かった。24 回では約 77 万トークンになり、上限の目安（50 万）を超えるため、15 回で打ち切った。
- 残りの 4 ステートは、`pick` の答えを読んだ後、ほかのステートの答えを読む前に、判断を伴うもの（`offer_decide`、`plan`、`classify`、`triage`）を選んだ。判断に書かれた並び順ではない。

## 結果

| ステート | Q1（すること） | Q2（終了条件と報告） | 判定 | 起動ごとのトークン |
|---|---|---|---|---|
| `pick` | 3 回とも: 指定があれば使う。なければ fetch、デフォルトブランチの特定（失敗なら停止して質問）、ready・未着手・非ブロックの一覧の先頭を選ぶ、`show` で判断を読む。隠れた ID の提示は 3 回とも挙げた | 3 回とも `--result found` / `--result none` の条件が同じ | 一致 | 32,111 / 32,153 / 32,050 |
| `offer_decide` | 3 回とも: todo の一覧、候補の選び方、ID とタイトルを示して質問し回答を待つ、同意なしに始めず 1 件だけ | 3 回とも: 同意なら `--result yes`、候補なしか拒否なら `--result no` | 曖昧: 1 回目の Q1 は、同意があればこのステップで decide することを挙げた。2 回目と 3 回目は、このステップでは始めないとした | 32,081 / 32,020 / 31,985 |
| `plan` | 3 回とも: 判断を計画にする、小さければ返信内の短い一覧、大きければ `docs/superpowers/plans/`、範囲を広げない | 3 回とも: 計画ができたら `next`（結果ラベルなし） | 一致 | 31,864 / 31,944 / 31,755 |
| `classify` | 3 回とも: 実装した作業ツリーで `git diff --name-status origin/HEAD` と `git status --porcelain --untracked-files=all`、空でもツリーを確認、文書とバックログだけかを判定 | 3 回とも: それ以外が 1 つでもあれば `--result review`、なければ `--result skip` | 一致 | 32,076 / 32,099 / 32,111 |
| `triage` | 3 回とも: 実在・範囲内・具体的な失敗を示せる指摘だけ採用、一度だけ修正、却下分を `docs/REVIEW-REJECTED.md` に記録（却下なしなら触らない）、コミットしない | 3 回とも: 1 件でも修正したら `--result fixed`、なければ `--result not_fixed` | 一致 | 32,173 / 32,347 / 32,192 |

起動は 15 回、合計 480,961 トークン。

## 読み手が指摘した点

判定には使っていない。質問文の「If something is unclear, still give your single best answer.」に対して、一部の読み手が自分から書き添えた。

| ステート | 指摘 | 回数 | 扱い |
|---|---|---|---|
| `pick` | 項目を指定された場合も `show` に `origin/<デフォルトブランチ>` が要るが、調べる手順は指定がない場合の側にある | 1/3 | プロンプトの不足（B-090） |
| `offer_decide` | `yes` を報告するのが同意の直後か decide の後か、末尾の「After finishing the work」からは両方に読める。この回は Q1 に decide の実行も挙げた（Q2 で示した最善の解釈はほかの回と同じ） | 1/3 | プロンプトの不足（B-090）。曖昧と判定した食い違いの元 |
| `plan` | 小さい変更と大きい変更の基準がない | 2/3 | プロンプトの不足（B-090） |
| `classify` | dry-run のためコマンドが実行されていない | 3/3 | この実験の方法によるもの |
| `triage` | 指摘の一覧が文章に含まれていない | 3/3 | 単体で読ませる方法によるもの（前のステートから引き継ぐ情報） |

## 限界

- 具体的な状況を与えずに読ませたため、実行時の判断の境目（`plan` の大小、`triage` の「実在の問題」）で割れるかは分からない。読み手は基準の文をそのまま繰り返せる。
- 回答を 250 字以内にしたため、細かい違いが消えた可能性がある。
- 3 回とも同じモデルで、3 回の一致は曖昧でないことの保証にならない。
- サブエージェントには、渡した文章のほかにハーネスの指示が入る。プロジェクトの `CLAUDE.md` などが含まれたかは確かめていない。
- 判定は実装するセッション（同じモデル）が行った。
- 読ませたステートの文章は 880〜1,661 文字で、1 回約 3.2 万トークンのほとんどは文章以外の固定の分とみられる（内訳は測っていない）。
