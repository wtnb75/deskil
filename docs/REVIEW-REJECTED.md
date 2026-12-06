# 却下したレビュー指摘

`impl` の実装後レビューで却下した指摘の記録。1 項目 = 1 指摘で、項目 ID、レビューの種類、場所、指摘、却下の理由を書く。

## B-048 / code-review / `shared/flow/flow.py:1171`

- 指摘: ハッシュに `{ file }` の本文が入るため、旧バージョンで開始した既存の run は `resume` で「definition changed」になる。ハッシュの版管理か旧ハッシュへのフォールバックが必要。
- 却下の理由: 項目の概要が「特別な移行はせず、`next` が変更を検知して `--force` を求める現状の動きに任せる」と決めている。

## B-048 / code-review / `shared/flow/flow.py:1137`

- 指摘: どの state も使わない `common` ノートのファイルまで読み込み時に読むため、読めないファイルがあると `flow runs` の全 run が `[definition changed]` になる。
- 却下の理由: 項目の判断が「すべてのファイルを同じ扱いにする」と決めている。ファイルが無い場合は従来から lint の `file-missing` で読み込みが失敗しており、新たに増えるのは UTF-8 不正など稀なケースだけ。`_definition_mark` が読み込み失敗を「changed」と表示する点は別件で、今回の範囲外。

## B-048 / code-review / `shared/flow/flow.py:2151`

- 指摘: include の有無を `sources` と `text_files` の集合の差で判定しているため、`{ file }` と部品が同じパスのとき include の警告を見落とす。
- 却下の理由: 部品は TOML、`{ file }` は prompt の本文で、同じパスを両方に使う定義は現実的でない。部品用の別フィールドを足すほどの問題ではない。

## B-050 / code-review / `shared/flow/flow.py:1475`

- 指摘: `os.fdopen` が失敗すると fd がリークする。`mkdir(parents=True)` の mode はリーフにしか効かず、途中の親ディレクトリが 0o755 になる。
- 却下の理由: `fdopen` が `open` 直後に失敗するのは fd 枯渇などの異常時だけで、プロセスも短命。親ディレクトリ（`.flow`）は項目が 0o700 を求めた対象（`.flow/runs` と run ディレクトリ）に入っておらず、中身は 0o700 のディレクトリが守る。

## B-050 / code-review / `shared/flow/flow.py:1495`

- 指摘: 出力の行を `\n` だけで分けるため、`\r` 区切りや改行なしの巨大な出力は 1 行として全量がメモリに載り、旧 `splitlines` と行数も変わる。
- 却下の理由: 項目の目的は終了コードと出力の保持で、メモリの上限は目的に含まれない（旧実装も全量をメモリに持っていたので悪化しない）。行の数え方は `\n` に揃える方が `tail` の感覚に合う。

## B-050 / code-review / `shared/flow/flow.py:1700`

- 指摘: 本体の終了後に残った孫プロセスが kill されず、保存先のファイルへ書き続ける。
- 却下の理由: 項目の判断が「本体の終了だけを待つ」ことで、バックグラウンドの孫が成功扱いのまま残るのが期待する動き。孫の後始末は B-055 の範囲。

## B-050 / code-review / `shared/flow/flow.py:1678`

- 指摘: コマンドの起動に失敗したとき、空の出力ファイルが残る。
- 却下の理由: 空ファイルが残るだけで、レンダリングは `error` を先に見るので表示に影響しない。存在しないコマンドが何度も起動される状況は想定しにくい。

## B-055 / code-review / `shared/flow/flow.py:1442`

- 指摘: `gc` や失敗した `start` が `.lock` ファイルを消すと、消す前にそれを開いていた別プロセスが消えた inode のロックを取り、`flock` の排他が崩れる。
- 却下の理由: `gc` は自分でロックを持ったまま消すので、その間に `next` がロックを取れず「in use」で失敗する。`gc` がロックを手放した後に消えた inode のロックを取っても、run 本体はすでにないので、ロック内の存在確認が「not found」で終わり、書き込みは起きない（この確認と `.lock` の後始末は採用した別の指摘で入れた）。

## B-049 / code-review / `shared/flow/flow.py:1977`

- 指摘: 超過回数の記録がない旧 run を `next --force` で進めると、`stats` の再生フォールバックが新しい定義で履歴を再生し、実際には起きていない超過を数える。
- 却下の理由: 項目の概要が「記録のない旧 run は、従来どおり履歴の再生にフォールバックする」と決めている。対象は修正前に開始した run だけで、時間とともに消える。

## B-049 / code-review / `shared/flow/flow.py:1390`

- 指摘: `load_run` が `exceeded` の値の型を検査しないため、手で壊した run ファイルでは `next` が `TypeError` で落ちる。
- 却下の理由: `commands` や `visits` も値の型は検査しておらず、同じ扱い。手編集した run ファイルだけの話で、通常は起きない。

## B-049 / code-review / `shared/flow/flow.py:1808`

- 指摘: `run.exceeded` の更新と保存の順序が、保存の失敗時に食い違う恐れがある。
- 却下の理由: 具体的な不具合が示されていない。`next_step` は検査をすべて通してから変更し、最後に一度だけ原子的に保存する（`save_run` は一時ファイルと置き換え）。

## B-056 / code-review / `shared/backlog/backlog.py:716`

- 指摘: 書き込み先が存在しないとき、`write_atomic` の新規ファイルの権限が umask ではなく `mkstemp` の 0600 になる。
- 却下の理由: `write_checked` が書くのは、読み込み済みの既存の docs/BACKLOG.md だけで、存在しない先へ書く経路がない。具体的な不具合を示せない。

## B-058 / code-review / `shared/flow/flow.py:747`

- 指摘: 定義のあるディレクトリ自体が symlink でリポジトリの外を指す場合や、symlink の連鎖の最終的な実体は検査しない。
- 却下の理由: 項目の概要は「include のパスの途中の symlink」の拒否で、ルートの定義ディレクトリの検査は含まない。実行対象の保証の範囲を TOML と部品に限る方針（B-046）とも合わせて、範囲外。

## B-058 / code-review / `shared/flow/flow.py:794`

- 指摘: `..` の検査が `/` 区切りだけで、Windows の `\` 区切りでは検出できない。
- 却下の理由: Windows は対象外（設計書 §3。symlink を使うため）。

## B-060 / code-review / `shared/backlog/backlog.py:771`

- 指摘: 通知する ID は `--priority` と `--unblocked` を適用する前に数えるため、それらの条件で元々表示されない着手済み項目も出る。
- 却下の理由: 通知の目的は「origin にブランチが残っている項目」を知らせることで、多めに出ても害はない。条件ごとに数え直すと `render_list` の絞り込みを二重に持つことになる。

## B-061 / code-review / `shared/backlog/backlog.py:208`

- 指摘: `--no-merged` はスカッシュマージ済みのブランチを除外できないため、このリポジトリのようにスカッシュマージして削除しない運用では、`next-id` の新しい順 20 本の枠が埋まる。バックログの内容が default と同じブランチも落とす、または `git cherry` で判定する案。
- 却下の理由: 項目の判断が「`--no-merged` に絞る」と決めている。スカッシュマージ後のブランチは `--prune` と PR 側の自動削除で消す運用で、内容比較に広げるのは別項目の話。

## B-061 / code-review, altitude / `shared/backlog/backlog.py:498`

- 指摘: `lint --against` が「ID が同じでタイトルが違う」ことを衝突の目印にしているため、既存項目のタイトルを直しただけでも指摘される。merge-base から見て「このブランチで追加した ID が origin にもある」を判定する案。
- 却下の理由: 項目の判断は「別ブランチの項目と ID が重なっていないか」の検査で、タイトルの比較はその近似として許容する。タイトルを直すのは稀で、指摘されても確認すれば済む。merge-base 方式は別項目として扱う。

## B-053 / code-review / `shared/flow/flow.py:2513`

- 指摘: 終了ステートの rename を一律に拒否するため、includer のない root 定義の終了ステートも `--allow-end` なしでは rename できない。部品かどうかを includer の探索で判定し、部品のときだけ拒否する案。
- 却下の理由: 項目の判断が「includer を探して書き換える案は、探索の範囲が未決なので採らない」と決めている。部品かどうかはファイル単体では分からないので、一律に拒否して `--allow-end` で通す形が判断の範囲。README と SKILL.md に理由を書いた。

## B-053 / code-review / `shared/flow/flow.py:2513`

- 指摘: includer を探して `exits` のキーを直す、または rename 後に includer を検証する仕組みがない。
- 却下の理由: 上と同じ。項目の判断が includer の探索と書き換えを採らないと決めている。

## B-053 / code-review / `tests/test_rename.py:51`

- 指摘: 既存のテストが `allow_end=True` で拒否を避けており、root の終了ステートを既定で rename できることを確かめるテストがない。
- 却下の理由: 既定の動きは「終了ステートは拒否」で、それを確かめる新しいテストを足した。「root は通る」は採用した動きではないので、確かめるテストは要らない。

## B-061 / code-review / `shared/backlog/backlog.py:816`

- 指摘: `--against` の ref が読めないと `BacklogError` で止まり、ローカルの lint の結果が表示されない。
- 却下の理由: 原因（ref を読めない）がエラーで明示され、ref を直せば済む。ローカルの lint は `--against` なしで実行できる。

## B-062 / code-review / `shared/bench/tokens.py:90`

- 指摘: 別の配置のサブエージェントのログ（入れ子や別名）があると `sub_total` が黙って 0 になり、`all_total` が過小になる。
- 却下の理由: 実際の配置は `<id>/subagents/agent-*.jsonl` で確認済み（項目の判断が「実装の最初に確かめる」と決めている）。ログを `<id>/` なしでコピーした場合の 0 は、文書に注意書きを足して対応した。警告の出力や入れ子の探索は項目の範囲外。

## B-062 / code-review / `shared/bench/tokens.py:90`

- 指摘: `path.with_suffix("")` は `.jsonl` 以外の名前（`session.copy` など）で別のセッションのディレクトリを指しうる。
- 却下の理由: 入力は Claude Code が書いた `<id>.jsonl` に限る道具で、`.jsonl` 以外を渡す使い方は想定しない。具体的な失敗は人為的な入力に限られる。

## B-062 / code-review / `tests/test_bench_tokens.py:101`

- 指摘: サブエージェントのログが親のメッセージを再掲していると、ファイルごとの数え方で二重に数える可能性がある。
- 却下の理由: サブエージェント付きの 23 セッションを実際に調べたところ、ファイルをまたいだ重複 ID は 0 件だった。再現しない。

## B-062 / simplify / `shared/bench/tokens.py:58`

- 指摘: `sub_*` の 4 フィールドを `Stats.sub: Stats` と `__add__` にまとめれば、重複が減り内訳（`sub_input` など）も出せる。
- 却下の理由: 好みの範囲で、得られるのは約 10 行の重複の削減だけ。ネスト構造は `row()` と JSON の形を複雑にする。内訳の表示は項目の判断（別の列と合計）の範囲外で、必要になった時点で足せる。

## B-062 / simplify / `shared/bench/tokens.py:201`

- 指摘: JSON を `dict(zip(COLUMNS, stats.row()))` から作れば、`total` と `all_total` を手で足さずに済む。
- 却下の理由: 出力の形（`asdict` の項目に `total` を足す）を変える提案で、項目の範囲外。既存の書き方と揃えており、手書きは 1 行増えただけ。

## B-062 / simplify / `shared/bench/tokens.py:88`

- 指摘: `subagent_logs()` は 1 か所からしか呼ばれないので `collect()` にインライン化できる。
- 却下の理由: 名前と docstring でレイアウトを説明する単位として残す価値がある。好みの範囲。

## B-062 / simplify / `docs/bench-token-comparison.md:42`

- 指摘: 追加した段落がモジュールの docstring と一部重複している。
- 却下の理由: docstring は CLI だけ使う人向け、文書は集計手順を読む人向けで、読む場所が違う。好みの範囲。

## B-063 / code-review / `shared/flow/flow.schema.json:12`

- 指摘: `text` 定義が `oneOf` なので、`prompt = { file = "a", extra = 1 }` のようなときの Taplo のエラーが曖昧になる。
- 却下の理由: 詳しいメッセージは `flow.py lint` が出す。スキーマは構造の概略をエディタに示すのが役目で、メッセージの質は好みの範囲。

## B-063 / code-review / `tests/test_schema_file.py:78`

- 指摘: `new` の `#:schema` のテストが、ディレクトリがリンク経由の場合と、別ドライブで `relpath` が失敗する場合を確かめていない。
- 却下の理由: 別ドライブの失敗は `ValueError` を捕まえて directive を省く処理と、その手前でファイルを作らないテストで確かめている。リンク経由は `resolve()` の標準の動きに任せる。

## B-070 / code-review / `shared/flow/usage.py:select_logs`

- 指摘: subagent の判定が、主体のログ全文に id が部分文字列として含まれるかどうかだけなので、短い id では別の文字列と誤一致しうる。主体のログも全文をメモリに読む。
- 却下の理由: 実際の subagent の id は長い hex で、誤一致は実用上起きない。全文を読むのは `read_turns` と同程度で、具体的な不具合を示せない。

## B-075 / code-review / `shared/flow/usage.py:128`

- 指摘: ツール名を 60 文字で切るため、先頭 59 文字が同じ長い MCP ツール名が 1 つのキーに合算され、件数が混ざる。
- 却下の理由: 表示用の件数で、判断が「ツール名ごとの件数だけを出す」としている。長い名前が先頭 59 文字まで同じになる状況は実用上まれで、全文を保存すると HTML に長い文字列が載る。

## B-075 / simplify / `shared/flow/usage.py:sum_tools`

- 指摘: ツール名の合算を `collections.Counter` で書けば、`_add_line` と `sum_tools` の 3 か所の「キーごとに数える」処理を減らせる。
- 却下の理由: 同数のときに名前順で並べる処理が `Counter.most_common` では足りず、結局 `sorted` が残る。減る行数は少なく、具体的な不具合も示せない。

## B-075 / simplify / `shared/flow/timeline.py:enrich`

- 指摘: JS 側の `allTools`（本体とサブエージェントの合算）は、`build_view` が合算済みの `tools` を出せば要らない。サブエージェントのいない訪問では `tools` と同じ値になる。
- 却下の理由: 訪問自身の `tools` とサブエージェントごとの `sub_tools` は、層ごとのツールチップに別々に必要。合算は表示側の関心で、数行の処理であり、不具合にはならない。

## B-075 / altitude / `shared/flow/usage.py:Turn`

- 指摘: `tool_calls` と `tools` が重複した情報になっている。`tool_calls` を `tools` から導くか、名前のない呼び出しを `"?"` として数えるべき。
- 却下の理由: `Bucket` と `sum_turns` が `tool_calls` を使い、保存済みの `usage.json` の形にも入っているため、変更が項目の範囲を超える。名前のない呼び出しも `tool_calls` には数える現在の動きに問題はない。

## B-075 / simplify / `shared/flow/timeline.py:fmtTools`

- 指摘: 表示するツール名を最大 6 件に絞り「+N more」と出すのは、仕様にない動き。全部出せば 2 行減る。
- 却下の理由: ツールチップの最大幅が 260px で、ツールが多いと画面からはみ出る。件数順の上位だけ出す方が読める。

## B-076 / simplify / `shared/flow/usage.py:read_waits`

- 指摘: `read_waits` が `read_turns` と同じログを 2 回読む。1 回の読み取りにまとめるべき（reuse・simplify・altitude の 3 観点）。
- 却下の理由: 1 回にまとめるには `read_turns` の戻り値と呼び出し側の変更が要り、この項目の範囲を超える。2 回目の読み取りは、待ちの呼び出しが保留中のときだけ `tool_result` をパースするよう絞ったので、コストは小さい（reuse のレビューも「まとめなくてよい」と判断した）。

## B-076 / altitude / `shared/flow/timeline.py:build_view`

- 指摘: 訪問内の待ちを、`build_view` で作業と待ちの 2 つの訪問に分け、gate の訪問として出せば、JS の新しい処理（`ww`・`wdw`・`innerWaits`）が要らない。
- 却下の理由: 訪問が 1 ステート 1 件でなくなり、`#n` のラベル、表の行、サブエージェントの時刻（訪問全体の中での位置）を見直す必要がある。表示を変えずに内部だけ変える案の効果が、変更の大きさに見合わない。

## B-076 / simplify / `shared/flow/timeline.py:innerWaits`

- 指摘: `innerWaits` の斜線の列は gate の枝とほぼ同じコードで、ツールチップの添字 `r.vs.length + i` も紛らわしい。ヘルパーにまとめるべき。
- 却下の理由: 2 か所だけで、ラベルとツールチップの文言が異なる。ヘルパーにしても行数は大きく減らず、具体的な不具合を示せない。

## B-076 / simplify / `shared/flow/timeline.py:build_view`

- 指摘: `inner = 0.0 if gate else …` と `wait += sec if gate else inner` が、同じ gate の分岐を 2 回書いている。
- 却下の理由: 2 行の分岐で、読みやすさも変わらない。

## B-076 / code-review / `shared/flow/timeline.py:359`

- 指摘: サブエージェントのある訪問は分割せず（`ww = 0`）、棒の高さと表の速度が待ちを作業時間に含める。README の「棒の高さは作業時間だけ」と食い違う。
- 却下の理由: サブエージェントの時刻は訪問全体の中の位置で決まるため、分割するとずれる。README に「サブエージェントのある箱は分割せず、ツールチップに待ちだけ出す」と書いてあり、実際の動きと一致している。

## B-076 / code-review / `shared/flow/timeline.py:446`

- 指摘: 待ちの列を分けた訪問では、作業の棒のツールチップが作業時間（`act`）を、表の行が全体の時間（`sec`）を出すので、同じ訪問の時間が 2 つ見える。
- 却下の理由: ツールチップに「N 秒 waiting for a person」を併記し、表の行にも「(N waiting)」を付けている。作業時間と待ち時間の合計が全体の時間になる。

## B-076 / code-review / `shared/flow/usage.py:142`

- 指摘: `read_waits` は主体のログだけを読むので、サブエージェント内の質問は待ちとして数えられない。
- 却下の理由: サブエージェントがユーザに質問を出すことはほとんどない。この範囲を README に明記した。

## B-085 / simplify / `plugins/deskil/skills/flow-author/writing.md:6`

- 指摘: ルール2に要件が詰まっている。分岐の文は入力の要件にまとめられる。
- 却下の理由: 分岐ごとの入力の取得は B-084 で見つかった不足（`pick`）に対応する別の確認点で、まとめると読み落としやすい。文体の好みの範囲。

## B-085 / simplify / `plugins/deskil/skills/flow-author/writing.md:7`

- 指摘: ルール3の後半（プロンプト内の条件と "a small change" の例）は削れる。
- 却下の理由: 項目はプロンプトの条件を具体的にすることを含み、削ると範囲が欠ける。

## B-085 / simplify / `tests/test_deskil_plugin.py:180`

- 指摘: テストが例文の文言に強く依存する。
- 却下の理由: このファイルのスキル文書のテストは文言の有無で確認する書き方で揃っている。緩いと指摘された "end state" の確認は、文言の修正で置き換えた。

## B-085 / simplify / `plugins/deskil/skills/flow-review/SKILL.md`

- 指摘: 手順2の「プロンプトが自己完結しているか」が新しいルール2と一部重なる。
- 却下の理由: 手順2は dry-run の出力に対する確認で観点が別。壊れる例を示せない。

## B-085 / simplify / `plugins/deskil/skills/flow-convert/flow.toml:96`

- 指摘: 生成したフローを基準に照らして確認する後段のステートがない。
- 却下の理由: 項目の判断（`writing.md` の追記）の範囲外。B-091 に追加済み。

## B-085 / simplify / `plugins/deskil/skills/flow-convert/flow.toml:74`

- 指摘: 変換フロー自身の `when` に主観の語（"reads wrongly" など）が残る。
- 却下の理由: 項目の判断の範囲外。B-091 に追加済み。

## B-078 / code-review / `shared/flow/flow.py:2645`

- 指摘: 実行ファイルの `current` の型が壊れていると、`graph --run` が `error:` でなくトレースバックで落ちる。
- 却下の理由: エンジンはそのようなファイルを書かず、手で壊した場合に限られる。型の検査がないのは `load_run` の既存の動きで、この項目の範囲外。

## B-078 / code-review・simplify / `shared/flow/flow.py:2639`

- 指摘: `graph --run` は警告と描画で定義を別々に読み込むため、間に定義が変わると食い違う。一度だけ読み込むべき。
- 却下の理由: 1 回の短いコマンドの途中で定義が編集される場合だけで、現実的な失敗にならない。`--usage` の分岐も同じ形で読み込んでいる。

## B-078 / code-review / `shared/flow/flow.py:2697`

- 指摘: `graph_mermaid` は `usage_agg` と `run_position` の併用を docstring で禁じているが、関数は両方を受け付ける。
- 却下の理由: 呼び出し元は CLI だけで、引数の排他グループが併用を防いでいる。起こせる失敗がない。

## B-087 / code-review / `plugins/deskil-panel/hooks/register.tsx:80`

- 指摘: `applied` を書き込みの前に進めるため、新しい取得の状態の書き込みが失敗すると、後から届く古い結果も捨てられる。
- 却下の理由: 状態の書き込みが失敗する場合に限られ、そのときは古い結果の書き込みも期待できない。次の取得で回復する。

## B-087 / code-review / `plugins/deskil-panel/hooks/register.tsx:85`

- 指摘: 追い越された取得が、表示していないデータをもとにペインを自動で開くことがある。
- 却下の理由: 状態の書き込み 1 回の間に、別の取得が最初から最後まで終わる場合に限られる。開いても内容は最新で、閉じれば再び開かない。

## B-087 / code-review / `plugins/deskil-panel/hooks/register.tsx:79`

- 指摘: 新しい `start` の取得が先に終わると、捨てられた `flow` の取得のきっかけが失われ、エラー表示が自動で開かないことがある。
- 却下の理由: flow コマンドの直後の取得中に `/clear` などが重なり、かつ取得がエラーになる場合に限られる。次の flow コマンドか `/deskil-panel` で開く。

## B-087 / code-review / `plugins/deskil-panel/hooks/register.tsx:81`

- 指摘: `clockNow` の書き込みには順序の再確認がなく、重なった取得で古い時刻が一時的に反映されることがある。
- 却下の理由: ずれは取得の重なりの幅だけで、実行中は次の tick で直る。終了した実行の経過時間は時刻に依存しない。

## B-088 / code-review / `plugins/deskil-dev/skills/triage-rejected/flow.toml:36`

- 指摘: `apply` が `backlog.py` をパスなしで書いているため、コマンドが見つからない可能性がある。
- 却下の理由: 誤検知。`SKILL.md` が「ステート内の `backlog.py <args>` は `uv run ${CLAUDE_PLUGIN_ROOT}/scripts/backlog.py <args>`」と定義していて、他のステートも同じ書き方をしている。

## B-088 / simplify / `plugins/deskil-dev/skills/triage-rejected/flow.toml:38`

- 指摘: 欄の一覧が `docs/BACKLOG.md` の冒頭の書式や `add` の `write` と重複している。
- 却下の理由: 項目の判断が直接追記する案を選び、既定値（todo、P2、今日の日付、背景、概要）を `apply` に書くと決めている。重複は承知のうえで、具体的な不具合はない。

## B-091 / flow-review / `plugins/deskil/skills/flow-convert/flow.toml:64`

- 指摘: `dry_run.ok` の `when` の「元のスキルが終わるステート」は、元のスキルにステート ID がないので読みにくい。
- 却下の理由: 主観の語は除けており、dry-run で終了先を比べる条件として判定できる。具体的な不具合を示せず、言い回しの好みの範囲。

## B-091 / flow-review / `plugins/deskil/skills/flow-convert/flow.toml:53`

- 指摘: `fix` の戻り元が 4 つに増え、`max_visits = 3` を共有するので、上限に早く達しうる。
- 却下の理由: 項目の判断が「`fix` の上限は 3 のまま」と決めている。

## B-093 / code-review / `shared/flow/flow.py:335`

- 指摘: `INCLUDE_SEP in sid` で部品由来の state を判定しているため、ルートの state id に `__` を含むと本文が検査されない。
- 却下の理由: 同じ判定は `_check_merged_arg_refs` が既に使っており、この項目で始まった問題ではない。`__` を含む id をルートに付けるのは稀で、検査が漏れても警告が出ないだけ。

## B-093 / code-review / `shared/flow/flow.py:329`

- 指摘: 部品の state id を最後の `__` 以降に切り詰めるため、ルートに無い名前（入れ子の `c` など）まで既知になる。
- 却下の理由: 既知の名前が増えるだけで、誤検出ではなく見逃しの側に倒れる。項目の判断は誤検出を少なくすることを優先している。

## B-093 / code-review / `shared/flow/flow.py:308`

- 指摘: 小文字のスネークケースと `[id]` だけが対象で、`_` を含まない id や大文字の id の旧名は拾えない。
- 却下の理由: 項目の判断が「`_` を含まない状態名の旧名は拾えないが、許容する」と決めている。

## B-092 / code-review / `shared/flow/flow.py:1496`

- 指摘: 省略の表示 `(same as above)` が、項目の例 `(notes.always: same as above)` と文言が違い、どの notes を省いたか分からない。
- 却下の理由: 項目の概要は「のように」と例を挙げただけで文言は固定していない。`notes.always` と `notes.common` の両方を同じ行で省くので、出所を名指しない短い文言のほうが正確。

## B-092 / code-review / `shared/flow/flow.py:2582`

- 指摘: 巡回する dry-run では、同じ状態に 2 回目に来たときも notes が省かれ、その状態だけを単独で読むと notes が見えない。
- 却下の理由: 項目の判断が「2 回目以降の同一の notes を省く」と決めている。通しの出力を上から読む用途で、単独の状態を読むときは `--results` なしの dry-run か本番の run を使う。

## B-094 / code-review / `shared/flow/flow.py:366`

- 指摘: コマンド名の一覧が大文字小文字を区別し、8 個だけで、`make`・`task`・`go` などを拾えない。
- 却下の理由: 項目の判断が「既知のコマンド名（`git`、`gh` など）」で、info の誤検出を抑えるため狭く始めると決めている。`task` や `make` は英語の普通の語と衝突して誤検出が増える。一覧は後から足せる。

## B-094 / code-review / `shared/flow/flow.py:391`

- 指摘: 部品（include）由来の state を検査せず、部品の中の単一 choice の state に info が出ない。
- 却下の理由: `_check_state_mentions` と同じ扱いで、部品の中の文は部品自身を lint したときに検査される。出ないだけで害はない。

## B-094 / code-review / `shared/flow/flow.py:1263`

- 指摘: JSON 出力に新しい `info` レベルが出るため、「`error` 以外は警告」とみなす既存のスクリプトが壊れる恐れがあり、JSON 形式のテストもない。
- 却下の理由: `level` は元から文字列で、出力の形は変わらない。info は項目の判断が決めた新しいレベルで、SKILL.md の表に載せた。仮定のスクリプトの話で、具体的な不具合を示せない。

## B-094 / code-review / `shared/flow/flow.py:389`

- 指摘: `run` を持つ state でも検査するため、決定的なコマンドの state で誤検出する。
- 却下の理由: 判断は「choices が 1 つの state」で、`run` の有無で分けていない。誤検出しても info で害が小さいと項目が許容している。`run` の失敗の扱いは別の仕組みで、ここで前提にしない。

## B-094 / code-review / `shared/flow/flow.py:315`

- 指摘: `_load_text` を直接確かめるテストがない。
- 却下の理由: 既存の `test_text_in_a_file_is_checked` と今回の prompt ファイルのテストが、キャッシュ経由の読み込みを通して確かめている。内部ヘルパーの切り出しで動きは変わっていない。
