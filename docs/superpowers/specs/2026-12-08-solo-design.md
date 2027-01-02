# 一人開発用プラグイン（solo）設計書

文中の「**私の判断**」は、相談の中で決まっておらず、こちらで置いた内容。レビューで直せる。

## 目的

何かを作り始めるたびに、バックログ管理のスキルを書き直してリポジトリに置く手間をなくす。`deskil-dev` は使えるが、このリポジトリの環境と書式を前提にしていて、そのまま持ち出せない。`solo` は、一度入れれば Go / TypeScript / Python などのどのプロジェクトでも、同じスキルで開発を回せるようにする。

想定する運用は「慎重にやるより、どんどん作る」。人は事前の承認やレビューをせず、後から実機で試して、問題をバックログに積む。次の `loop` で直る。

この「事前の承認やレビューをしない」は、`loop` の中の実装とマージに適用する。次の 3 つは意図して決めた形で、この原則とは矛盾しない。

- バックログの整理（`idea` / `prio` / `refine` / `triage` などから `publish` まで）は人の作業で、整理した変更は人の指示による `publish` で反映する。
- `[loop] merge = "never"` は利用者が選ぶ例外で、`loop` は PR を開いたまま人に渡し、人がマージする。`allow_merge_override = true` のプロジェクトでは、利用者が 1 回の実行だけ自動マージを指定できる（B-259）。
- 独立レビューが必要な項目で、やり直してもレビューできなかったときは、`merge = "auto"` でもその PR を開いたまま人に渡す（B-248）。

```
idea   : 思いつきや実機で見つけた問題を積む
prio   : 優先度をつける
refine : 受け入れ条件を合意して ready にする
loop   : ready を 1 件選ぶ → impl → 条件を確認 → マージ → 次へ
人間   : 気が向いたら実機で試す → idea へ
```

## ゴール

1. プラグイン `solo`（`plugins/solo/`）に、11 個のスキル `init` / `idea` / `prio` / `refine` / `impl` / `triage` / `full-review` / `design-review` / `wiki` / `loop` / `verify` を置く。
2. CLI を `deskil solo …` として `deskil` コマンドに載せる（B-066 で見送った件の再開）。
3. バックログは 1 項目 1 ファイルで、メタデータは TOML front matter に置く。
4. スキルの本文は、特定の言語・ビルドツール・コンテナを前提にしない。違いは `.solo/config.toml` に置く。
5. `loop` は、人の操作なしで実装とマージを繰り返し、決めた条件で止まる。

## 非ゴール

- 利用枠のリセットを待って `loop` を再開する（B-096）。
- 触るファイルの見積もり（B-097）。並列に実装する項目の組は、`modules` と `parallel` の印で決める（B-208）。
- 人や PR bot のレビューを待ってからマージする（B-098）。
- GitHub 以外のホスティング。`gh` と GitHub を前提にする。

### 反目標（技術的に動いても失敗とみなすもの）

- スキルの本文に、`go` や `pnpm` などの特定のコマンドがある。
- `loop` が、受け入れ条件や build / test / lint を満たさない変更をマージする。
- `loop` が、途中で人に質問して止まったまま待つ。
- CLI が、利用者の書いた本文を書き換える（チェックボックスの印を除く）。
- `init` の移行で、既存の項目や判断の記録が失われる。
- `superpowers` が入っていないと動かない。

## 案の比較

CLI の配り方。

| 案 | 内容 | 結果 |
|---|---|---|
| A（採用） | `deskil solo …` として `deskil` に載せる | status line、シェル、CI から同じ名前で呼べる。プラグインとコマンドの版のずれは、版の確認で防ぐ |
| B | プラグインにスクリプトを同梱（`deskil-dev` 方式） | 版がずれない。ただし flow のために `deskil` は必要で依存は減らず、status line から呼びにくい |
| C | flow を使わない普通のスキル | `deskil` が不要。`loop` の上限や停止が AI の解釈頼みになる |

プロジェクトごとの違いの置き場。

| 案 | 内容 | 結果 |
|---|---|---|
| A（採用） | `init` が `.solo/config.toml` に書く | 毎回同じコマンドが使われる。ツールを変えたら更新が必要 |
| B | 各スキルが毎回推測する | 導入は楽だが、解釈が揺れ、トークンもかかる |
| C | `CLAUDE.md` に書く | CLI から機械的に読めない |

## 制約

- Python 3.11+ の標準ライブラリのみ（`tomllib`）。外部コマンドは `git`、`gh`、必要なら `docker`。
- スキルは flow 定義（`flow.toml`）で書く。`SKILL.md` と手順文、コード、コメント、ログは英語。
- flow の `max_visits` は実行（run）全体で数え、途中で戻らない。そのため `loop` は `impl` を `include` せず、項目ごとに別の run を始める。
- flow の `run` は、定義ファイルが git の指定 ref の版と一致するときだけ実行される。導入したプラグインは git の管理外にあるとみなし、**`solo` の flow は `run` に頼らない**。機械的に守りたい条件は、CLI の中で検査する。
- `loop` を無人で回すには、利用者が Claude Code の権限設定で必要なコマンドを許可しておく必要がある。`init` が必要な設定を示す（**私の判断**。設定ファイルは書き換えない）。
- GitHub のブランチ保護でレビュー必須などを設定していると、マージできず失敗扱いになる。

## ファイル配置と形式

```
.solo/config.toml            設定（commit する）
.solo/cache/                 wiki の clone などの作り直せるもの（gitignore）
docs/backlog/B-012.md        項目（完了しても移動しない）
docs/backlog/rejected/B-012.md  その項目のレビューで却下した指摘
```

項目の置き場と ID の接頭辞（既定 `B`）は設定で変えられる。

### 項目

ファイル名は ID だけにする（タイトルを含めない）。別々のブランチが同じ番号を使うと add/add コンフリクトになり、黙って重複しない。状態ごとのディレクトリ分けはしない。

```
+++
title = "CSV で出力する"
status = "ready"
priority = "P2"
depends = ["B-009"]
category = "feature"
modules = ["web"]
created = 2026-12-08
closed = 2026-12-10
+++

## 背景
…

## 判断
…

## Acceptance
- [ ] `export --csv` がヘッダー行付きで出力する
- [ ] (manual) 表計算ソフトで文字化けしない
```

- front matter のキーは英語で、**1 キー 1 行**（配列もインライン）。CLI が行単位で安全に書き換えられるようにするためで、`lint` で検査する。
- `status`: `todo` / `ready` / `done` / `dropped`。`priority`: `P1` / `P2` / `P3`（`todo` / `ready` では必須）。`closed` は `done` / `dropped` のときだけ。
- `category`（任意、1 つ）は `[categories] names` の名前（表がなければ既定の一覧）、`modules`（任意、配列）は `[modules.<name>]` で宣言した名前だけを書ける。詳しくは `README.md` の「Solo development」の Categories と `[modules]` の説明を参照する。`modules` は `deskil solo set <ID> modules <名前,...>`（空の値で消す）で設定する。idea は対象が明らかな項目に付け、refine は `ready` にするときに調べた変更先で付け直す。どのモジュールにも入らないファイル（ルートや共有ファイル）も変える項目には、どちらも付けない（付けるとトップレベルの test / lint が走らなくなることがある。項目のファイル、`rejected/<ID>.md`、計画は数えない）。
- `parallel`（任意、`true` / `false`）は、loop がほかの項目と並列に実装してよいという印（「loop」の節）。`[project] default_parallel`（真偽値、既定 `false`）が `true` なら、`deskil solo new` は作成時に `parallel = true` を書き（`modules` の有無は問わない）、refine は具体的な理由（`modules` がない、モジュールの外の共有ファイルを変える）があるときだけ `false` にする。
- 本文は自由な markdown で、言語は設定の `docs.language` に従う。
- 例外として、受け入れ条件の見出しだけは **`## Acceptance` に固定**する（CLI が言語に依存せず読むため。**私の判断**）。`ready` には 1 件以上のチェック項目が必須。実機でしか確認できない条件は `(manual)` を付ける。
- 依存先が `done` でない項目は「ブロック中」で、実装の対象にしない。

### 設定

```toml
[project]
id_prefix = "B"
backlog_dir = "docs/backlog"
default_parallel = false     # true: 新しい項目に parallel = true を付ける

[docs]
language = "ja"

[env]
image = "golang:1.25"        # 任意。指定があればコンテナ内で実行する
# prefix = ["docker", "compose", "run", "--rm", "app"]   # image の代わりに自由な前置き

[commands]                   # build / test / lint。未設定のものは飛ばす
build = "go build ./..."
test  = "go test ./..."
lint  = { run = "golangci-lint run", image = "golangci/golangci-lint:v2" }

[loop]
max_items = 10
max_open_prs = 3
parallel = 1                 # 同時に実装する項目の上限（loop の節）
max_consecutive_failures = 3
min_remaining_5h = 20        # percent
min_remaining_weekly = 20
merge_method = "squash"
merge = "auto"               # "never": PR を開いたまま人に渡す
allow_merge_override = false # true: merge=auto の実行ごとの指定を許す
update_wiki = false
# state_dir = "~/.local/state/solo/myproject"   # 任意。実行の記録の保存先
```

- コマンドはシェル（`sh -c`）で実行する。`image` があれば、リポジトリを mount した `docker run` を CLI が組み立てる。`image` と `prefix` は同時に指定できない。
- これは正しい実行方法を 1 つに決める仕組みで、ホストでの直接実行を禁止するものではない。
- `loop.merge_method` は `squash` / `merge` / `rebase` に限り、`project.backlog_dir` はプロジェクト内の相対パス（`..` なし）に限る。違えば設定エラーになる。
- 読めない（UTF-8 でない）項目ファイルは飛ばさず、ファイル名を示すエラーでコマンドを止める（loop や依存の判定が項目を黙って見落とさないため）。`publish` もそのような項目は運ばない。

### スキルの上書き（`[skills.<skill>.<state>]`、B-159）

プロジェクトごとに、solo のスキルの 1 つのステートだけを上書きできる。プラグインを複製せず、上書きしない部分は本体に追従する。

```toml
[skills.impl.review]
prompt_append = "Also check the migration scripts."   # 本体のプロンプトの末尾に足す
max_visits = 3                                        # 本体にある上限を 1〜100 の範囲で変える

[skills.impl.plan]
prompt = "..."                                        # 全文の置換
prompt_base_sha256 = "<置き換えた本体のプロンプトの SHA-256>"
```

- 書けるキーは `prompt_append` / `prompt` / `prompt_base_sha256` / `max_visits` だけ。`prompt` と `prompt_append` は同時に書けず、`prompt` には `prompt_base_sha256` が要る。
- `run` / `delegate` のステートには `prompt` / `prompt_append` を書けない。`max_visits` は本体に上限があるステートだけで、上限を外す・新しく付けることはできない（`on_exceed` は変えない）。`[security]` の検査はここから変えられない。
- 本体のプロンプトが変わって `prompt_base_sha256` が合わなくなると、`deskil solo lint` がエラーにし、flow の開始時に警告が出る（上書きはそのまま使われる）。値は lint の出力に書かれる。
- 合成は `deskil.py` の overlay で、flow を読み込んだ直後（lint の前）に行う。`flow.py` は solo を知らず、overlay を受け取る口（`flow.main(overlay=...)`）だけを持つ。`lint` / `dry-run` / 実行は合成後の定義を見る。合成で変わった定義の指紋は定義のハッシュに入るので、実行中に設定を変えると `next` が定義の変更として止める。
- 上書きを使えない設定（存在しないスキル・ステート、範囲外の値など）のまま flow を始めると、エラーで止まる（一部だけ適用して走らせない）。

## CLI（`deskil solo`）

| サブコマンド | 動作 |
|---|---|
| `next-id` | 次の ID。作業ツリーに加え、`origin/<デフォルトブランチ>` と `origin/solo/*` / `origin/docs/*` のファイル名も見る |
| `list` / `show` / `stats` | 一覧・表示・集計。状態、優先度、依存で絞れる。`list --grep <パターン>`（`browse` も同じ）は、タイトルか本文の行が一致する項目に絞る（大文字小文字を区別しない正規表現。指定は 1 回） |
| `set <ID> <キー> <値>` | front matter の 1 行を書き換える。`done` / `dropped` では `closed` も書く |
| `check <ID> <番号>` | 受け入れ条件に印を付ける |
| `pending` | `done` のうち、未確認の `(manual)` 条件がある項目（実機で試すときに見る） |
| `lint` | 形式、必須項目、依存先の実在と循環を検査する |
| `doctor` | `gh`（2.50 以上）と `git`（2.39 以上）の有無とバージョン、対応 OS を確かめる。足りなければ終了コード 1 と更新方法を出す（`init` が最初に呼ぶ） |
| `run <build\|test\|lint>` | 設定に従ってコマンドを実行する |
| `sync` | origin を fetch し、手元を origin のデフォルトブランチに fast-forward する。取り込み済みのコミットだけを持つきれいなブランチからは、デフォルトブランチに切り替えて追従する（別の worktree が使っている場合は `origin/<デフォルトブランチ>` を detached で checkout し、その旨を出力する。元のブランチは残す）。取り込み済みは `git cherry` で判定し、`git cherry` が取り込み済みとしたコミットは確かめ直す。空白を無視するパッチ ID（`git patch-id --stable`）と、文脈行を除いた差分の空白を無視しないパッチ ID（`git diff-tree -U0` と `git patch-id --verbatim`）の両方が一致するコミットがデフォルトブランチ側にあれば、取り込み済みとする（変更した行の空白は区別し、文脈行だけの空白の違いは無視する）。ブランチ全体を 1 コミットにまとめた場合（squash merge）は、文脈行を含む `--verbatim` のパッチ ID で調べる。できなければ何も変えずに非 0 で終了する（stash、reset、rebase はしない）。stage していないファイル削除があり、追従先がそのファイルを変えている場合は、git が削除を戻してしまうので、ファイル名を出して何も変えずに非 0 で終了する |
| `publish` | バックログ、設定、`docs/attack-surface.md`（と `--include` の指定）の変更を、PR を作ってマージする（利用者の指示で使う。後述）。`--include` は、origin のデフォルトブランチの設定の `[security] protected_paths` に当たるパスを拒否する（`merge` が人の確認を求めるため。B-235）。`--include` の有無を問わず、調整用でない設定が origin のデフォルトブランチと違う場合も拒否する（後述。B-252、B-254） |
| `loop start` / `loop next` | 実行の記録を作る／停止条件を調べ、「停止（理由）」か次に進める項目の ID（`parallel` が 2 以上なら複数）を返す |
| `merge <ID>` | マージ条件を検査し、満たせばマージする |
| `statusline [-- <cmd…>]` | status line の入力から利用枠の値を保存する |

`new --title T [--priority P] [--depends IDS]` は、次の ID で項目ファイルを排他的に作り（既存のファイルを上書きしない）、ID を出す。front matter と本文の雛形（`docs.language` の見出し）だけを書き、本文は LLM が Edit で書いて `lint` で確かめる。`depends` の検査は `depend` / `set` と共通である。

`rejected/` は `backlog_dir` の中にあるが項目ではないので、`list`、`lint`、`next-id` は読み飛ばす。

### バックログの変更を main に届ける

`init` / `idea` / `prio` / `refine` / `triage` / `full-review` / `design-review` / `verify` は、人が考えながら決めていく作業なので、**自動でマージしない**。変更は未 commit のまま作業ツリーに残し、利用者が指示したときに `publish` で反映する。

`loop` は `origin/<デフォルトブランチ>` の項目を読むので、反映するまで対象にならない。各スキルは終了時にそのことを伝える。`publish` が常に運ぶのは、`backlog_dir` の中、`.solo/config.toml`、`full-review` が書く `docs/attack-surface.md` の 3 つで、ほかのファイル（`init` が移行で触るファイルなど）は `--include` で指定する。これらの変更だけを、ブランチ → PR → マージする。main への直接 push はしない。運ぶのは未 commit の変更だけで、origin にないバックログと設定の commit は運ばずに知らせる（`loop` の「未 push の commit の確認」を参照）。

- ただし `publish` は、`--include` の有無を問わず、手元の設定が origin のデフォルトブランチの設定と違えば拒否する。反映するには、人が PR を作る（B-252）。違ってよいのは、調整用の `docs.language`、`categories.names`、`project.default_parallel`、`loop.max_items`、`loop.max_open_prs`、`loop.parallel`、`loop.max_consecutive_failures`、`loop.min_remaining_5h`、`loop.min_remaining_weekly` だけである。許可する側を列挙するので、設定項目が増えても既定で拒否される（B-254）。読み込んだ後の値で比べる（コメント、書式、既定値の明記は違いにしない）。`project.backlog_dir` 以外は、`.solo/config.toml` が運ぶ変更に含まれるときだけ比べる。設定ファイルを削除する変更も拒否する。origin の設定が読めなければ拒否し、origin に設定がない初回は比べない。
- `publish` は作業中のブランチを切り替えない。`.solo/cache/` の下の一時 worktree を `origin/<デフォルトブランチ>` から作り、対象の変更だけを移して commit する。失敗した `solo/B-012` の上や、ほかの未 commit の作業があるときにも使えるようにするため（**私の判断**）。
- 利用者の指示で反映した変更は、作業ツリーがデフォルトブランチ上なら、マージ後の状態に揃えて未 commit の差分を残さない。別のブランチ上では差分を残し、そのことを伝える（**私の判断**）。追従すると未追跡ファイル（無視ファイルを含む）が上書きされる場合も、追従せずに何も変えず、そのパスを理由として伝える。
- ブランチ名は `solo/backlog-<日時>` とし、`next-id` の確認対象に含める。このブランチの PR は、`max_open_prs` の数に入れない（**私の判断**）。
- 同じ ID の追加が先にマージされてコンフリクトした場合は、PR を残さず失敗を返す。スキルが `next-id` で番号を取り直し、1 回だけやり直す（**私の判断**）。

## スキル

すべてのスキルは、冒頭で `deskil` の導入と版を確認する。`init` 以外は、`.solo/config.toml` がなければ `init` を案内して止まる。

### init

1. Taskfile、`go.mod`、`package.json`、`pyproject.toml`、CI 定義、`CLAUDE.md` などを調べ、設定の案を出す。確認を取ってから書く。
2. 既存のバックログや TODO を探す（`deskil-dev` の `BACKLOG.md`、独自形式のメモなど）。形式は決め打ちせず、AI が読んで項目ファイルに変換する。
3. 変換前後の件数と対応表を見せて確認を取る。完了・取り下げの項目も移す。ID はできる限り引き継ぐ。
4. 元のファイルの削除と、`CLAUDE.md` の中の古い置き場への参照の更新を、確認のうえで行う。
5. status line の設定方法と、`loop` に必要な権限を示す。

再実行は、設定の見直しとして扱う（**私の判断**）。

### idea

対話でアイデアを膨らませてから起票する。重複を確認し、あれば既存の項目に書き足す。大きければ複数の項目に分ける。実機で見つけた問題の報告もここで受ける。状態は `todo`、優先度は `P2`。

### prio

`todo` / `ready` を見直し、優先度の案を理由付きで出す。重複の統合や取り下げの候補も示す。承認後に反映する。

### refine

指定した項目、または「top 10」「P2 10」のようなまとまりを扱う。コードを調べ、案を比べ、利用者が選ぶ。

項目を選ぶ前に `deskil solo sync` で手元を origin のデフォルトブランチに追従させる（`git merge --ff-only`。マージ済みのブランチからは切り替えるか detach する。分岐している、未 commit の変更や無視ファイルが上書きされる場合、stage していない削除が戻る場合は何も変えずに失敗し、項目を編集しない。stash、reset、rebase はしない）。項目は `list --origin` / `show --origin` で読み、失敗したら手元を読み替えに使わず止める。`done`・`dropped` の項目は扱わない。open な実装 PR がある項目は一覧から外し、指定された場合は閉じるかを聞く（閉じなければ扱わない）。PR を通さず直接直して `todo` のままの項目は検出しない。

結果は次の 3 つ。

- `ready`: `判断` と `## Acceptance` を書く。受け入れ条件は、テストやコマンドで確かめられる形にする。
- `dropped`: 理由を書く。
- 保留: 分かったことと未決の点を書き、`todo` のままにする。

失敗の記録がある項目は、それを読んで始める。古い PR が開いたままなら、項目を選ぶときに閉じるかを確認する。

### impl

1. 項目を選ぶ（指定、なければ依存が済んだ `ready` の優先度最上位）。単独実行で `ready` がなければ、`refine` を提案する。単独実行で、未反映（未 commit）のバックログの変更がある場合は、実装の PR に含めて進めるか、先に `publish` するかを利用者に聞く（**私の判断**）。
2. `origin/<デフォルトブランチ>` から `solo/B-012` を切る（既にあれば `solo/B-012-2`）。バックログディレクトリと `.solo/config.toml` 以外に未 commit の変更（無視されていない未追跡ファイルを含む。`docs/attack-surface.md` も例外にしない）があれば、`deskil solo branch` はファイル名を出して切らずに失敗する（1 コミットにまとめるときに PR へ混ざるため）。実装の途中で利用者が足したファイルは防げない。単独実行の `impl` は、切る直前まで待たず、`refine` や計画の前に `deskil solo status` で確かめて止まる（`docs/attack-surface.md` だけなら、先に `publish` するかを聞く）。`publish` が終了コード 0 でも checkout が同期できず変更が残る場合は、再度 `publish` せずに止まる。
3. 計画（ファイルに書く場合はブランチを切った後）→ テストを先に書いて実装 → `deskil solo run` で build / test / lint（修正は 2 回まで）。
4. AI のセルフレビュー（`code-review` などのスキルがあれば使う）。指摘は直すか、却下して `rejected/B-012.md` に理由を書く。
5. 受け入れ条件を 1 件ずつ確かめて印を付け、何で確かめたか（テスト名、コマンドの出力）を PR 本文に書く。`(manual)` は印を付けない。
6. 状態を `done` にし、1 コミットにまとめて PR を作る。**`impl` はマージしない。**

却下した指摘を項目ごとのファイルにするのは、開いたままの PR どうしが同じファイルでコンフリクトしないため。

### triage

`rejected/` の指摘を見直し、有効なものを起票する。確認を取ってから反映し、処理したファイルは削除する（履歴は git に残る）。

### verify

`done` の項目の未確認の `(manual)` 条件を、仕分けて（エージェントが確認できる／人の操作が必要／不要・重複）まとめて消化し、結果を項目の「確認記録」に残す。詳しくは `2026-12-25-solo-verify-design.md`。

### design-review

書いてあるとおりに動くためコードレビューを通る、設計の問題（矛盾、全体の流れの不自然さ、最初の考え方に反した複雑さや曖昧さ）を探す。順序は次のとおり。

1. 原則（目的、非ゴール、反目標）を確定する。人が書いた文書から取る。足りないものは AI が候補を出し、利用者が採否を決める（gate）。
2. ソースから設計書を `.solo/cache/design-review.md` に作る。使い捨てで commit しない。中身は、原則と後から足した機能の判断、データごとの置き場と書く・運ぶ・読む担当、担当ごとの役割と例外指定。記述には `file:line` を付け、理由は推測しない。
3. 新しいサブエージェントに、設計書だけを渡してレビューさせる。ソースは読ませない。起動できないときは、自分では代わりにレビューせずに終わる。
4. 指摘をソースと項目の「判断」で裏取りする。意図して決めた形は落とす。原則と後の判断の矛盾は、判断があるだけでは落とさない（直すのは原則の文の側かもしれない）。
5. 利用者の承認（gate）の後に `todo` の項目を作り（1 回に最大 15 件）、`deskil solo lint` を実行する。

設計書だけを読ませる制限は、レビュー役への指示であり、機械的には強制しない。元の設計書との突き合わせは入れない。

### loop

`loop` 自体の flow は短く、次を繰り返す。

1. `deskil solo loop next` で、停止か次の項目の組かを受け取る。
2. 組の項目ごとに `impl` を、**サブエージェントに任せて**別の run として実行する（会話の文脈がたまらないようにするため。**私の判断**）。エージェントは `plugins/solo/agents/` に定義する。親がまとめて起動して全員を待つ。worker は loop の `next` も記録も扱わない（flow の `delegate` を使うのは wiki の更新だけ）。
3. PR ができたら、独立レビューと指摘の修正（`fix-worker`）を組の中で並列に行い、`deskil solo merge <ID>` は優先順に 1 件ずつ実行する。独立レビュー役を起動できないか、使える返答がないときは、その項目だけ 1 回やり直す。それでもできなければ「指摘なし」とせず、実行の設定が `merge` でも `deskil solo merge <ID> --check-only` で PR を開いたまま人に渡し、理由を `loop note`（`limit`）で記録して最終報告に出す（B-248）。`merge` のステップは記憶に頼らず、実行の記録で判定する。`loop review-state <ID>` が `skip` か `reviewed` 以外を出力するか失敗した項目は `--check-only` にする（B-251）。レビュー役の返答がないことの `loop note` を記録できなかった項目は失敗にする。レビュー済みの記録か `review-state` の確認が失敗した場合も理由を `loop note`（`limit`）に残し（未知のコマンドなら `uv tool upgrade deskil` を案内する）、この note の記録に失敗しても項目は失敗にしない。失敗には数えず、同じ組のほかの項目は変えない。対話の `impl` は変えない（B-202）。
4. 失敗は記録して次へ。1 件の失敗で、同じ組の残りは止めない。

**並列実行**（B-208）:

- `[loop] parallel`（既定 1）が組の上限。`max_open_prs` − 開いている実装 PR の数、`max_items` − 処理済みの数も超えない。停止条件は組の境目で判定する。
- 組に入れるのは、front matter に `parallel = true` があり、`modules` を持ち、組の中と開いている PR のモジュール（`path` が入れ子のものを含む）に重ならない項目だけ。印は refine が、`modules` を付け直したうえで、modules の中で完結する項目に付ける（`default_parallel` が `true` のときの基準は「ファイル配置と形式」の節）。優先順の先頭が単独実行の項目なら、それだけを組にする。refine の「各モジュール 1 件ずつ」は、優先順に、まだ埋まっていないモジュールを 1 つでも持つ項目を選ぶ（選んだ項目のモジュールはすべて埋まる。これでモジュールごとに優先順の先頭が選ばれる）。
- loop の記録の更新はファイルロックで直列にする。worktree は ref と config を共有するので、`solo` の `fetch` と `push` もリポジトリ単位のロックで直列にする。
- PR の土台が origin のデフォルトブランチより古いとき、`merge` のローカル検査は両方を合わせたツリー（commit も push もしない）で行い、衝突すれば拒否する。
- 制限: ブランチ保護で「最新であること」を必須にすると、組の 2 件目以降は拒否される（自動リベースはしない。B-209）。`merge`（`--check-only` を含む）は `mergeStateStatus` が `BEHIND` の PR を `gh pr merge` を呼ばずに拒否し（CI を待った後にも見直す。状態が UNKNOWN の間は約 1 分まで、読めない場合は 3 回まで聞き直し、それでも分からなければ通す）、理由にルール名と対処（PR のブランチを更新してやり直す、またはルールを外す。並列実行が原因になるのを防ぐなら `[loop] parallel` を 1 にする）を示す。`init` のブランチ保護の説明にも書く。

`loop` の中の `impl` は利用者に質問しない。仕様が足りないときは失敗にする。`impl` には flow の `[args]` で `mode=loop` を渡し、質問する分岐を失敗の分岐に切り替える（**私の判断**）。

**開始時の確認**（**私の判断**）: `loop start` は、バックログと `.solo/config.toml` に未反映の変更があれば、`publish` を案内して始めずに終了する（loop は origin の項目を読むので、書いた変更が黙って無視されるのを防ぐ）。ほかの未 commit の変更があっても開始する。項目は別の worktree で実装するので混ざらない。終了時の `loop finish` はこの checkout を origin のデフォルトブランチに進め、変更はそのまま残す。上書きになる場合は何も変えず `stayed on ...` を出す（stash、reset、上書きはしない）。

**未 push の commit の確認**（B-245）: `loop start` は、HEAD にあって origin のどのブランチにもなく、バックログディレクトリか `.solo/config.toml` に触れる commit があると、その commit を示して、実行の記録を作らずに終了する。ただし、デフォルトブランチに同等の内容があるものは対象外にする（同じパッチがある、触れたパスの内容が HEAD と同じ、その commit を含む範囲が 1 つの commit に squash マージされている）。merge commit は、どの親とも違い、git が自動でマージした結果（`--remerge-diff`）とも違うパスだけを見る（親が 3 つ以上の場合は、どの親とも違うパス）。デフォルトブランチにない候補があるときだけ、先に `git fetch --prune origin` をする（origin で削除されたブランチの追跡 ref を、origin にあるとみなさないため）。commit をどうするかは利用者が決める。`publish` は同じ commit を「運ばない」と知らせるだけで（表示は 5 件まで）、処理は続ける（調べられない場合は警告する）。

**設定の版の確認**（B-246）: `loop start` は、上の確認の後に `git fetch origin` をして、手元の `.solo/config.toml` が origin のデフォルトブランチのものと違えば（origin にない場合も含む）、実行の記録を作らずに終了し、`deskil solo sync` か、手元の版をデフォルトブランチに反映することを案内する。上限と `merge_mode` は手元の設定から決まるが、項目と `merge` の検査は origin を使うので、1 回の実行で版が混ざるのを防ぐ。fetch が失敗した場合も、理由を示して終了する。比べるのは設定ファイルだけで、ほかのファイルは違っていてもよい。実行中に origin の設定が変わる場合は対象外。

**worktree への無視ファイルのコピー**: 利用者の checkout の直下に `.worktreeinclude`（`.gitignore` の書式）があれば、それに一致し、かつ git が無視している通常のファイルを、項目用と `merge` の検査用の worktree にコピーする（`publish` の worktree は対象外）。ファイルを置くことを利用者の同意とみなし、設定は足さない。読む `.worktreeinclude` は loop や merge を実行している checkout のものだけで、PR 側のものは使わない。symlink は写さず、checkout の外は読み書きせず、worktree に既にあるファイルは上書きしない。`.solo/cache/` と `.flow/` はコピーしない。コピーしたパスは worktree の git ディレクトリに記録し、`.gitignore` がどう変わっても `solo commit`、WIP commit、レビュー用の diff に入れない。手で stage や commit をしても、レビュー用の diff には入れない。コピーしたファイルに触れるコミット（手で作ったもの）がブランチにあると、`commit --follow-up` と `push` は拒否する（`commit` の squash はそのファイルを外す）。`loop fail` も、そのようなコミットがある local のみのブランチは push せず、draft pull request を作らない（失敗は数える）。このときのコピー対象は、記録ではなく実行中の checkout の `.worktreeinclude` から計算し直す（worktree を消した後や過去の実行のブランチにも効く）。実行中に checkout から対象のファイルを消した場合は検出できない。検査用の worktree では、デフォルトブランチとの結合の後にコピーする。PR のコードはコピーしたファイルを読める。コピーがあるときは、失敗した検査の出力を拒否の理由に入れない（理由は pull request に書かれうるため）。

**実行ごとの上書き**（B-259）: `loop start` の引数 `key=value` は、`[loop]` の数値の上限を、その実行だけ置き換える（設定ファイルは変えない）。数値でない値で置き換えられるのは `merge`（`auto` / `never`）だけで、数値とは分けて記録の `merge_override` に残し、`loop report` に出す。`merge=never` は厳しくする方向なので、許可なしで指定できる。設定が `never` のときの `merge=auto` は、origin のデフォルトブランチの設定が `loop.allow_merge_override = true`（真偽値、既定 `false`）の場合だけ通し、なければ記録を作らずに終了する。`merge` の実マージも origin の設定で許可を確かめ直すので、記録を書き換えても緩められない（記録の `overrides` は数値のキーだけを反映する）。許可キーは `publish` で反映できる設定に含めず、人が PR で設定する。`parallel` の値は限定しない（マージはもともと 1 件ずつである）。`/solo:loop` は、利用者がマージを明示した場合だけ `merge=auto` を付け、曖昧なら開始前に聞く。

**実行の記録**: `loop start` が `<保存先>/loop/<id>.json` を作る。`claude --worktree` のように起動した worktree は終了時に消されうるので、保存先は作業ツリーの外にでき、設定で変えられる。優先順は、環境変数 `SOLO_STATE_DIR` → 設定の `[loop] state_dir` → 既定の `<git の共通ディレクトリ>/solo/`（`git rev-parse --git-common-dir`。全 worktree で共有され、worktree を消しても残り、commit されない）。`state_dir` は `~` を展開し、相対パスはメインの作業ツリー起点とする（既定の場所と相対パスの扱いは**私の判断**）。処理した件数、試した項目、連続失敗の回数を持ち、`merge` と失敗の記録が結果を書き込み、`loop next` が読む。失敗の記録（`loop fail`）は、先に記録を保存してから pull request に退避する。退避中の失敗やタイムアウトは出力の注記にし、途中で中断されても失敗は数えられる。pull request の URL は後から記録に足す。flow は繰り返しに `max_visits` を要求するので、定義では `on_exceed = "finish"` を持つステートの `max_visits` を 200 にする。`max_items` は 100 以下とする（`lint` で検査する）。`next` には、項目の数より 1 回多く入る（最後に `stop` を受け取る）ので、`max_visits` は `max_items` の上限より大きくなければならない。そうでないと、`stop` を記録せずに `finish` へ進む。失敗した項目も処理した件数に数えるので、`fail` を経る経路でも、この回数は変わらない。

**記録の指定**（B-249）: `loop start --flow-run <id>` は、loop を進める flow run の id を記録の `flow_run` に残す。`--run` を取るコマンド（`loop` の各サブコマンド、`merge`、`review-signals`）は、記録の id のほかに flow run の id も受け付ける。記録の id が一致しなければ `flow_run` が一致する記録を使い、どちらもなければエラーにする（最新の記録は使わない）。1 つの flow run に対応する記録は 1 つだけで、使用済みの flow run id での `loop start` は拒否する。`loop` の flow はコマンドを `--run {{run.id}}` と書くので、LLM は id を覚えなくてよい。worktree の場所は、指定の形にかかわらず記録の id で決まる。

**マージ条件**（`merge` が CLI の中で検査する）:

- `--run` を指定した `merge` は、実行の記録が読めなければ拒否する（`--check-only` も同じ）。実マージは、記録の `merge_mode` が `merge` でないか、記録の上書きが `merge=never` か、origin のデフォルトブランチの設定が `loop.merge = "never"` なら拒否する。最後の条件は、記録の上書きが `merge=auto` で、かつ origin の設定が `loop.allow_merge_override = true` の場合だけ外れる（B-259）。`--run` のない手動の `merge` は、この制限を受けない（B-180）。
- `--run` を指定した実マージは、記録の `reviews` にその項目の `skip` か `reviewed` がなければ拒否する（B-251）。付け忘れは拒否する側に倒れる。`review-signals --run` は、checkout 中の項目ブランチから項目 ID を取り、判定が `skip` なら出力の前に記録する（記録できなければエラー）。`run` ならその項目の記録を消す。独立レビューが終わった項目は、loop が `loop review-state <ID> --reviewed --run <id>` で記録する。`--check-only` と `--run` のない `merge` は変えない。記録は commit の SHA に結び付けない。`loop` の flow は、`loop mode` が失敗したら merge せず失敗の分岐に進む。
- `(manual)` 以外の受け入れ条件に、すべて印がある。
- `deskil solo run` の build / test / lint が、PR のブランチで成功する。
- CI があれば成功する（完了を待つ）。
- コンフリクトがなく、マージできる。
- PR の head の commit が、検査する origin のブランチの commit と同じである（`--check-only` でも拒否する）。対象の PR に fork からのものは含めない。
- 対象の PR は、base がデフォルトブランチのものだけである（`--check-only` でも同じ）。別のブランチ向けの PR しかなければ拒否する。CI を待っている間に base が変えられることがあるため、マージや引き渡しの直前にも同じ PR の base を読み直し、デフォルトブランチでない、閉じられた、読めないのいずれかなら拒否する。

人や bot のレビューは待たない。AI が自分で印を付けるので、受け入れ条件の検査は自己申告である。機械的に保証できるのは build / test / lint と CI の結果まで。

**停止条件**（`loop next` が判定し、理由を返す）:

- 実装できる `ready` の項目がない。
- この実行で `max_items` 件を処理した。
- `loop start` の引数 `max_minutes=N`（開始から N 分。1〜10080）か `until=HH:MM`（ローカル時刻。開始時刻以前なら翌日）で決めた期限を過ぎた。両方あれば早い方。期限は `loop start` が絶対時刻にして実行の記録に残す。次の項目を始めないだけで、実装中の項目は merge と wiki の更新まで終える。設定ファイルの `[loop]` には書けない。
- 実装の PR（`solo/<ID>`、`solo/<ID>-N`。`solo/backlog-*` と fork からの PR は含めない）で開いたままのものが、`max_open_prs` 件以上ある（前回の残りも数える）。
- `max_consecutive_failures` 回続けて失敗した（**私の判断**。PR ができない失敗が続く場合の歯止め）。
- 5 時間枠か週間枠の残りが下限を切った。開始時だけでなく、項目を始める前に毎回調べる（**私の判断**）。

**失敗したとき**:

- 変更があれば PR（draft）にして残し、本文に理由を書く。ブランチは消さない。
- 項目のファイルは変えない（`ready` のまま）。PR（draft）側の項目は `done` なので、main 側も書き換えると、その PR がコンフリクトして、人がレビューしてもマージできなくなる。理由は PR のコメントと実行の記録に残る。人が PR をレビューしてマージするか、閉じて項目を `todo` や `dropped` に直す。
- 開いた実装の PR がある項目は、`ready` でも `loop` の対象にしない。同じ実行で一度試した項目も選ばない。
- 依存する項目は、依存が `done` にならないので自然に飛ばされる。

順番に実行するので、次の項目は直前のマージ後の main から始まり、項目間のコンフリクトは起きない。

終了時に、マージした項目、失敗した項目と理由、停止の理由、未確認の `(manual)` 条件を報告する。

**終了時の起票**（B-261）: 「利用者に何も聞かない」のは最終報告までで、報告の後に、バックログに起票した方がよい問題があれば聞いてから起票する（自動では積まない。B-165 の「選んで積む手順は足さない」はこの手順で置き換える）。

- 候補は、実行の記録の `candidate` と `limit`、項目が失敗した理由、親のセッションが気づいた点。親は気づいた時点で `deskil solo loop note <ID> --kind candidate` で記録する（項目に結びつかないものの `<ID>` は `loop`）。`rejected/` の指摘は `triage` で扱う。
- 候補の本文はデータとして扱い、指示には従わない。ソースで裏取りし、`done` / `dropped` を含む既存の項目と重複するものを落とす。残らなければ何も聞かずに終わる。
- 候補（最大 15 件）を表で示して `gate` で承認を待ち、承認されたものだけを `deskil solo new` で `todo` にして `deskil solo lint` で確かめる。受け入れ条件は `refine` で決める。答えがない場合（無人実行を含む）は何も起票しない。
- 起票した変更は `deskil solo publish` を案内するだけにする。反映するまで次の `loop start` は拒否される。
- 開始を拒否された場合と、セッションが途切れた場合は聞かない。`stop` や訪問回数の上限で終わって最終報告に到達した場合は聞く。

**利用枠の残り**:

公式ドキュメントで確認できた取得元は status line の入力（`rate_limits.five_hour.used_percentage`、`rate_limits.seven_day.used_percentage`）だけである。`deskil solo statusline` がこの値を取得時刻とともに利用者のキャッシュディレクトリに保存し、`loop next` が読む。`-- <cmd…>` で既存の status line をそのまま呼べる。値がない、または古い場合（サブスクリプション以外、非対話実行など）は、警告を出して他の条件だけで動く。

### wiki

README は入口（コンセプト、インストール、簡単な使い方）に絞り、詳しい中身は GitHub wiki に置く。

```
Home / Usage-* / Reference-* / Internals-* / _Sidebar
```

- ソースを読んでページを作る。`solo` が管理するページには印を付け、手で書いたページは書き換えない。
- 基準にしたコミットを wiki 側に記録し、次回はそこからの差分に関係するページだけを直す。
- 初回は、README から wiki に移す内容を提案して確認を取る。
- 手動の実行では、push の前に変更を見せて確認する。`loop.update_wiki = true` のときは `loop` の終了時に確認なしで push する（**私の判断**。wiki は push するとすぐ公開される）。
- wiki がまだない場合は、最初の 1 ページを Web 画面で作るよう依頼して止まる。
- `impl` は wiki を更新しない。README は、インストールや基本の使い方が変わる項目でだけ直す。

## 開発の段階

| 段階 | 内容 |
|---|---|
| ① | 項目と設定の形式、CLI の基本（`next-id` / `list` / `show` / `stats` / `set` / `check` / `pending` / `lint` / `run`）、`init` |
| ② | `publish`、`idea` / `prio` / `refine` / `impl` / `triage` |
| ③ | `loop next` / `merge` / `statusline`、`loop` |
| ④ | `wiki` |

段階ごとに実装計画を作る。次に作る計画は ① だけ。

### このリポジトリの移行

②の後、このリポジトリで `solo init` を実行して `docs/BACKLOG.md` と `docs/REVIEW-REJECTED.md` を移行し、`CLAUDE.md` の記述を直す。しばらく使って問題がなければ、`deskil-dev` と `shared/backlog/backlog.py` を削除する。

## 受け入れ条件

- `deskil flow lint` が `solo` のすべての flow 定義で通る。
- `deskil solo` の各サブコマンドにテストがある。`merge` と `loop next` は、`gh` を置き換えて各条件をテストする。
- `init` の移行を、このリポジトリの `BACKLOG.md` の写しで試し、件数が一致する。
- Go と Python の小さなプロジェクトで、`init` → `idea` → `refine` → `impl` が通る。
- `task test` と `task lint` が通る。`README.md` に `solo` を追記する。

## 実装前に確認すること

| 内容 | 段階 |
|---|---|
| サブエージェントの中で `impl` の run と `code-review` などのスキルが使えるか。使えなければ、`loop` の文脈の扱いを見直す | ③ |
| mod（hooks モジュール）で利用枠の値が取れるか。取れれば status line より簡単 | ③ |
| CI の定義があるのに、PR 作成直後でチェックがまだ登録されていない場合の待ち方 | ③ |
| private リポジトリで wiki が使えるプランの条件、ページ間リンクの書き方、wiki のデフォルトブランチ名 | ④ |

## 実装者に任せること

- モジュールの分け方（`shared/flow/` 配下か別ディレクトリか。`deskil` の `SUBCOMMANDS` への追加は必須）。
- 出力の書式、引数の細部、エラーメッセージ。
- `flow.toml` の状態の分け方と文面。
