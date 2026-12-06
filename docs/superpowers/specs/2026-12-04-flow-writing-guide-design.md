# flow スキルの書き方の基準（短い設計）

状態: 承認（2026-12-06）、実装済み。基準に足す観点はなし。効果は下の「効果の確認」。

## 意図と理由

flow-xxx スキルのプロンプトは、簡潔で明瞭である必要がある。対象は 2 つある。

- 既存の `deskil` の 5 スキル（`flow-author`、`flow-convert`、`flow-export`、`flow-optimize`、`flow-review`）。
- `flow-author` と `flow-convert` が作るスキル。

どちらにも、この観点の基準がない。PR、バックログ、却下した指摘、設計書を調べた範囲では、この観点のレビューの記録もない（過去の会話は調べていない）。

## ゴール

- 書き方の基準を 1 か所に定め、`flow-author`、`flow-convert`、`flow-review` が使う。
- 既存の 5 スキルの `SKILL.md` と `flow.toml` を、同じ基準で直す。
- 実装は、この設計書と同じ PR に追加して、1 つの PR にまとめる。

## 非ゴール

- エンジン（`flow.py`）と `lint` の変更（B-082）。
- `deskil` 以外のプラグインのスキルの見直し（B-083）。

## 現状の問題

### 生成するスキル

- `flow-author` の「Rules」は、主に定義の文法とエンジンの機能の説明で、文章の基準はほとんどない。
- `flow-convert` は「構成だけ変える」と指示するため、冗長な文章が引き継がれやすい。
- `flow-convert` は「定義の書き方は `flow-author` に従う」と言うだけで、読み込む手順がない。
- `lint`、`dry-run`、対応表は、文章の簡潔さを確認しない。
- `flow-review` はプロンプトの自己完結と `when` の明確さを見るが、簡潔さと `SKILL.md` の本文は見ない。

### 既存のスキル（読んで気づいた分。全体のレビューは実装で行う）

- `flow-convert`: `SKILL.md` の 2 つの表が、`assess` と `read` のプロンプトと重複している。
- `flow-author`: 「Rules」の `run`、`include`、`gate` の項目に事実が詰め込まれ、指示とエンジンの仕組みの説明が混ざっている。
- `flow-author`、`flow-review`、`flow-optimize`: コマンドは書かれたとおりに実行するとあるが、`<flow.toml>` などの置き換え箇所がある。
- `flow-review`: run の一覧の調べ方が、`.flow/runs/` を見る方法と `deskil flow runs` の 2 つある。

## アプローチ（基準の置き場所）

| 案 | 内容 | 得失 |
|---|---|---|
| 1. 基準ファイルを 1 つ（採用） | `plugins/deskil/skills/flow-author/writing.md` に書き、使うスキルに読ませる | 正は 1 か所。読む手間が 1 回増える |
| 2. 各所に直接書く | 3 スキルの本文や手順にそれぞれ書く | 確実に目に入るが、重複して食い違う |
| 3. `{ file }` で取り込む | flow のプロンプトとして基準を埋め込む | 定義の外のファイルは参照できず、symlink かコピーが要る。flow でないスキルには効かない |

案 1 を採用した（2026-12-04）。

## 設計

### 基準（`writing.md`、英語で書く）

次はたたき台である。

1. 1 ステートの仕事は 1 つ。
2. プロンプトには、することと終わりの条件を書く。理由や背景は、判断に必要なものだけ残す。
3. `when` は、結果を見て判定できる条件にする。
4. 同じ内容は、`SKILL.md` か `flow.toml` の片方だけに書く。
5. 変換では動作を保つ。言い回しは短く書き直してよい。

### 読ませ方

- `flow-author`、`flow-convert`、`flow-review` の `SKILL.md` に、`${CLAUDE_PLUGIN_ROOT}/skills/flow-author/writing.md` を読むと書く。
- `flow.toml` のプロンプトでは `${CLAUDE_PLUGIN_ROOT}` が展開されない。`flow-convert` の `write` と `rewrite` のプロンプトは、パスを書かず、flow-convert スキルが示す `flow-author/writing.md` を読むと指示する。
- `run = ["cat", "${DEF_DIR}/../flow-author/writing.md"]` は使わない。`run` は定義が git の ref と一致する場合だけ実行され、インストールしたプラグインで実行されるかは未確認のため。

### スキルごとの変更

| 対象 | 変更 |
|---|---|
| `flow-author` | 基準を読む手順を足す。「Rules」を短くする（詳細を別ファイルに分けるかは実装で決める）。置き換え箇所と矛盾する一文を直す |
| `flow-convert` | 基準を読ませる。`notes.always` と `write` の「構成だけ変える」を、基準 5 に合わせる。`SKILL.md` とプロンプトの重複をなくす |
| `flow-review` | 基準を確認項目にし、`SKILL.md` の本文も対象にする。run の一覧の調べ方を `deskil flow runs` にそろえる |
| `flow-export`、`flow-optimize` | 基準で見直し、反する箇所を直す |

### 保つ必要があるもの（テストが確認している）

- `deskil` を呼ぶ各 `SKILL.md` の、導入確認の文と `allowed-tools`。
- `flow-author/SKILL.md` の `## 5.` 以降にある `Bash(deskil --version)`。節の番号を変える場合はテストも直す。
- `flow-convert/flow.toml` の `[states.rewrite]` 以降にある `Bash(deskil --version)`。
- `SKILL.md` と `flow.toml` では、エンジンのコマンドを `deskil flow …` と書く（`writing.md` も合わせる）。

## 効果の確認（2026-12-06）

架空の `release` スキル 1 つを、変更前（`origin/main`）と変更後の `flow-convert` で、サブエージェントに各 5 回変換させた。flow は起動せず、定義を読んで順に実行させた。数値は 5 回の平均（文字数）。

| 項目 | 変更前 | 変更後 |
|---|---|---|
| プロンプトの合計 | 1420 | 1330 |
| `when` の合計 | 229 | 240 |
| notes の合計 | 122 | 30 |
| `SKILL.md` の本文 | 923 | 936 |
| `SKILL.md` と flow で重なる 5 語の並び | 4（2 回で発生） | 0 |

- プロンプト、`when`、notes の合計は約 1 割減った。重複と、「手順を飛ばさない」のような notes は減った。1 つのサンプルで 5 回ずつなので、効果は小さく、一般化はできない。元のスキルが短いことも影響する。
- 手順、分岐、テストの 3 回の上限、確認待ち、force push の禁止は、10 回とも残った。
- 比較は変更全体の前後で、基準のファイルだけの効果は分けていない。
- 問題を 1 つ見つけた。変更後の 5 回はすべて、生成した `SKILL.md` の flow のパスを固定値か置き換え箇所にした（変更前は 5 回とも `${CLAUDE_SKILL_DIR}`）。原因は未確認である。追加した「`<...>` は置き換える」の一文が一因と推定しているが、比較の準備で、実際には展開されないファイル（`flow.toml`、`flow-author/SKILL.md` など）の `${CLAUDE_PLUGIN_ROOT}` も絶対パスに置き換えており、その影響の可能性もある。対策として、`reference.md` の「wire up」にパスの書き方を明記し、`flow-convert` の `rewrite` はそこを読むよう指示した。この修正後の再変換はしていない。

### 再測定（2026-12-06、指摘の修正後）

比較の準備を直し（`${CLAUDE_PLUGIN_ROOT}` を展開するのは `flow-convert/SKILL.md` だけ）、修正後の版（`6a2244a`）で同じサンプルを 5 回変換した。

| 項目 | 変更前 | 修正前の変更後 | 修正後 |
|---|---|---|---|
| プロンプトの合計 | 1420 | 1330 | 1423 |
| `when` の合計 | 229 | 240 | 248 |
| notes の合計 | 122 | 30 | 41 |
| `SKILL.md` の本文 | 923 | 936 | 868 |
| 重なる 5 語の並び | 4 | 0 | 0 |

- 5 回とも、flow のパスは `${CLAUDE_SKILL_DIR}/flow.toml` になった。5 回とも `lint` を通り、手順、分岐、テストの 3 回の上限、確認待ち、force push の禁止は残った。
- プロンプトの短縮は再現しなかった。上の「約 1 割減」は、効果として扱わない。再現したのは、notes の減少と、`SKILL.md` と flow の重複がないことである。
- 変更前と修正前の版は、変数をすべて展開した準備で測っているため、修正後とは条件がそろっていない。パスの問題の原因は、文面の修正と準備の修正を同時に行ったため、切り分けていない。

## 実装者に任せること

- `writing.md` の英語の文面と例。
- `flow-author` の「Rules」の分け方。

## 次の手順

このブランチの PR をレビューする。
