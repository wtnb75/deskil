# opencode で flow とスキルを動かすための調査

調査日は 2026-12-20、対象は opencode v2.5.1（Homebrew 版、`opencode --version`）。直す作業は B-185、solo の loop と usage / timeline、画面表示は B-187 で扱う。

## B-185 の対応（実装後の状態）

「調査の方法」から「`CLAUDE_CODE_SESSION_ID` がないときの影響」までは対応前の調査の記録で、「スキルごとの判定」と「手で確かめること」は対応後の状態である。次の点は B-185 で直した。

- `SKILL.md` は、`Base directory for this skill:` の後のパスを `<base directory>` として `flow.toml` などを指す。`hello` のサンプルも B-192 で同じ指定にした（solo の `loop` は B-194 で直した）。
- `gate` の手順文は `AskUserQuestion` と `question` の両方を挙げ、質問を表示できないときは先へ進まないと指示する。
- `delegate` の手順文は、Agent ツールの `subagent_type` と `subagent` ツールの `agent` の両方を示す。
- 導入の手順、権限、エージェント定義の置き場所は `README.md` の「opencode」にある。導入方法は `opencode.json` の `skills` の指定である。
- `init` は、`/api/command` の一覧では組み込みのコマンド（`AGENTS.md` の準備）だけで、スキルはコマンドの一覧に出ない。プラグイン経由では solo のスキル ID が `solo-init` なので、`@solo-init` と書くと solo の `init` スキルが呼ばれる（B-201 以前は `@init`）。`/init` と入力したときの動きは未確認である。

LLM を呼んで手順を通す確認は、まだしていない（「手で確かめること」）。

## 調査の方法

- 公式ドキュメントのページは取得していない。根拠は、実機で実行したコマンドとその結果である。参照先として、opencode の組み込みスキル `opencode` の本文に `https://opencode.ai/docs/` がある（中身は未確認）。
- 実機の確認は、利用者の設定に触れないように、`HOME` と `XDG_*` を空のディレクトリに向け、`OPENCODE_PASSWORD` を付けて、検証用のプロジェクトで `opencode serve --port <port>` を起動し、`opencode api get <path> --server http://127.0.0.1:<port>` で問い合わせた。起動直後の `/api/skill` は空を返すことがあるので、少し待ってから問い合わせた。
- 「バイナリの文字列」は `strings -n 6 /opt/homebrew/bin/opencode` の出力を `rg` で絞った結果である。動作ではなく実装の文字列なので、動作の確認より弱い根拠である。
- LLM を呼ぶ確認（`opencode run` や TUI でのスキル起動）はしていない。下の判定は、ここまでの確認からの見込みである。

## スキルの探し方と導入方法

### 探し方

検証用に次の場所へ `SKILL.md` を置き、`opencode api get /api/skill` で一覧を取った。

| 置いた場所 | 一覧に出たか |
|---|---|
| `<project>/.claude/skills/<name>/` | 出た |
| `<project>/.agents/skills/<name>/` | 出た |
| `<project>/.opencode/skills/<name>/` | 出た |
| `~/.claude/skills/<name>/` | 出た |
| `opencode.json` の `"skills": ["<dir>"]` に書いたディレクトリ | 出た（絶対パスと相対パス） |
| `<project>/plugins/<p>/skills/` と `.claude-plugin/marketplace.json` | 出ない |
| `~/.claude/plugins/cache/<m>/<p>/<version>/skills/` | 出ない |

- `.claude-plugin/` と marketplace の定義は使われない。Claude Code でプラグインを導入済みでも、opencode からは見えない。
- このリポジトリの `plugins/deskil/skills` と `plugins/solo/skills` を `skills` に指定すると、14 個すべてが一覧に出た。`SKILL.md` の形式は、そのまま読める。
- 一覧の項目は `id`、`name`、`description`、`path`、`content` で、`allowed-tools` は持たない。`content` は本文そのままで、変数は置換されない。
- `id` はディレクトリ名、`name` は front matter の `name`（`dir-name/SKILL.md` に `name: front-name` を書くと、`id=dir-name`、`name=front-name`）。
- プラグイン経由で登録すると、`plugins/solo/skills` のスキルの `id` は `solo-<ディレクトリ名>` になる（B-201。例: `idea` → `solo-idea`、`init` → `solo-init`、`loop` → `solo-loop`）。`name` は front matter のまま。`plugins/deskil/skills` のスキルの `id` はディレクトリ名のまま（`flow-optimize` は登録されない）。
- プラグイン名による名前空間（`solo:idea` の形）はない。同じ `id` が 2 つあると 1 つだけが残る（`skills` に並べた 2 つの `hello` は、後に書いたほうが残った）。`plugins/feature-a` と `plugins/feature-b` の `hello` はこれに当たる。
- 組み込みのコマンドに `init` がある（`GET /api/command` の結果は `init`、`review`、`goal`、`automation`）。プラグイン経由の solo の `init` スキルは ID が `solo-init` になるので、`@solo-init` で呼ぶ（`/init` は組み込みコマンドのまま）。B-201 以前は `@init` で呼ばれていた。`/init` の動きは未確認。
- バイナリの文字列には、`.claude` の読み込みを止める環境変数 `OPENCODE_DISABLE_CLAUDE_CODE` と `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS` がある。

### 導入方法

- プラグインとして導入できる。リポジトリ直下の `package.json` が `./server`（`server/index.mjs`）を公開し、プラグインは `ctx.skill.transform((draft) => draft.add(...))` で `plugins/deskil/skills` と `plugins/solo/skills` のスキルを登録する（`flow-optimize` は除く。solo のスキルは ID に `solo-` prefix が付く）。`ctx.agent.transform` で loop 用のエージェントも登録する（「solo の loop」）。導入コマンドは次のとおりで、グローバルの opencode 設定に追加される。

  ```
  opencode plugin add github:wtnb75/deskil
  ```

- `deskil` コマンドは別に導入する（`uv tool install git+https://github.com/wtnb75/deskil`）。
- 代わりに、`opencode.json` の `skills` にこのリポジトリの `plugins/*/skills` を書く方法と、スキルのディレクトリを `~/.claude/skills/` などに置く方法もある。
- `~/.claude/skills/` へのシンボリックリンクでの導入は未確認。

## `${CLAUDE_PLUGIN_ROOT}` の代わり

opencode は `${CLAUDE_PLUGIN_ROOT}` を設定しない。

- 検証用のセッションで `POST /api/session/{id}/shell` を使い、`echo "PLUGIN_ROOT=[${CLAUDE_PLUGIN_ROOT}]"` を実行すると、`PLUGIN_ROOT=[]` になった。
- スキルの本文は置換されない（`/api/skill` の `content` に `${CLAUDE_PLUGIN_ROOT}` がそのまま残る）。
- したがって `SKILL.md` の指示どおりに実行すると、`deskil flow dry-run /skills/idea/flow.toml` と同じ形になり、`error: /skills/idea/flow.toml: cannot read file (No such file or directory)` で失敗する。

代わりになるのは、スキルのディレクトリである。バイナリの文字列では、`skill` ツールは本文の後に次の 2 行を付ける。

```
Base directory for this skill: <dir>
Relative paths in this skill (e.g., scripts/, reference/) are relative to this base directory.
```

`flow.toml` は `SKILL.md` と同じディレクトリにあるので、「このスキルのディレクトリの `flow.toml`」と書けば解決できる見込みである（LLM を呼ぶ確認はしていない）。本文は置換されないので、`${CLAUDE_SKILL_DIR}` のような別の変数に替えても直らない見込みである（この変数そのものは未確認）。

対象は `rg -n 'CLAUDE_PLUGIN_ROOT' plugins/` で出る箇所で、各スキルの `flow.toml` の指定のほか、`flow-author`、`flow-convert`、`flow-review` が `flow-author` の `writing.md` などを指している。`flow-author/reference.md` は、利用者が書くスキルにもこの変数を勧めている。

## 質問・承認・サブエージェントの代わり

エンジンの手順文（`shared/flow/flow.py`）は、`gate` で「`AskUserQuestion` のような対話のツール」を、`delegate` で「Agent ツール、`subagent_type`」を名指しする（`rg -n 'AskUserQuestion|Agent tool' shared/flow/flow.py`）。

### 質問と承認

- opencode には `question` ツールがある。`opencode debug agents --standalone` の結果で、既定のエージェント `build` は `{"action": "question", "resource": "*", "effect": "allow"}` を持つ。
- 手順文は「`AskUserQuestion` のような」という例の形なので、`question` ツールに読み替えられる見込みである。
- 注意: バイナリの文字列に、質問を表示できないクライアントでは「回答なしで続け、妥当な仮定を置く」という内容のツール結果がある（`The question couldn't be shown to the user in this client. Continue without an answer: ...`）。`gate` は利用者の承認が前提なので、この場合に先へ進まない指示が手順文に必要である。`opencode run` がこの場合に当たるかは未確認。
- `allowed-tools` は読まれず、`build` の既定の権限は `*` が `allow` である。Claude Code でのツールの絞り込みは効かない。

### サブエージェント

- ツール名は `subagent` で、引数は `subagent_type` ではなく `agent` である（バイナリの文字列: ``The `subagent` tool takes `agent` instead of `subagent_type` ``）。
- エージェントの定義は `<project>/.opencode/agents/` のものは読まれ、`<project>/.claude/agents/` のものは読まれない（両方に置いて `GET /api/agent` で確認した）。プラグインの `agents/`（`solo:impl-worker`、`solo:wiki-worker`）も同じく別の場所なので、読まれない見込みである。
- 組み込みの `general` エージェントは、`question` と `subagent` が `deny` である（バイナリの文字列）。サブエージェントから質問や入れ子の委任はできない。
- 対象のスキルの flow で `delegate` を使うのは solo の loop だけである（`rg -n '^delegate' plugins/*/skills/*/flow.toml`）。loop は B-194 で対応した（「solo の loop」）。利用者が書く `delegate` 付きの flow には影響する。

## `CLAUDE_CODE_SESSION_ID` がないときの影響

対象のスキルで手順を進めるうえでは、困らない。

opencode は `CLAUDE_CODE_SESSION_ID` を設定しない。`CLAUDE` で始まる変数のない環境でサーバーを起動し、上の `/api/session/{id}/shell` で `env` を見ると、`CLAUDE` で始まる変数はなかった。Claude Code の中から opencode を起動すると親の環境を引き継ぐ可能性があるが、これは未確認。バイナリの文字列では、`shell` ツールは `OPENCODE_SESSION_ID` を設定する（`_e.env.OPENCODE_SESSION_ID=L.sessionID`）。上の利用者操作のシェルでは設定されなかった。

`CLAUDE` で始まる変数をすべて外して、空のプロジェクトで `deskil flow` を実行した結果は次のとおり（`FLOW_STATE_DIR` は設定したままで、run は利用者の共通の状態ディレクトリに置かれた）。

| コマンド | 結果 |
|---|---|
| `start` を続けて 2 回 | 別々の run id ができ、両方とも進められる |
| `runs` | 状態ディレクトリにある全部の run が出る（もともとセッションで絞らない） |
| `status <run id>` | 状態が出る |
| `next <run id>` | 次の手順に進む |
| `progress --session "" --json` | `{"schema": 1, "runs": []}` |
| `usage <run id>` | `error: no usage data for run <run id>: no session log and no saved usage.json` |

- run の特定は run id で行うので、再開と並行実行は変わらない。どちらの環境変数もないとき、run のファイルには `"session_id": ""` が記録される。
- 影響があるのは、セッションで絞る `progress`（画面表示）である。loop の費用と利用枠の上限（B-197）、`usage` と `timeline`（B-198）は `OPENCODE_SESSION_ID` から読むようにした（「solo の loop」「usage と timeline（opencode）」）。画面表示も B-199 で対応した（「画面表示（opencode）」）。
- どの run が今のセッションのものかは、記録からは分からない。会話をまたいで再開するときは、`deskil flow runs` の定義と更新時刻で選ぶ。

## スキルごとの判定

判定の意味は次のとおり。LLM を呼んで通して実行した確認はしていないので、どれも見込みである。

- 対応済み: B-185 で本文と手順文を直した。LLM を呼ぶ確認はしていない。
- そのまま動く: 読み込めて、本文の指示どおりに進められる。
- 直せば動く: 読み込めるが、本文か手順文を直す必要がある。
- 動かない: 本文を直しても、必要なデータや機能がない。

| スキル | flow | 判定 | 理由 |
|---|---|---|---|
| deskil: `flow-author` | なし | 対応済み | `<base directory>` を基準にした指定にした |
| deskil: `flow-convert` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した |
| deskil: `flow-export` | あり | 対応済み | `<base directory>` を基準にした指定にした |
| deskil: `flow-review` | なし | 対応済み | `<base directory>` を基準にした指定にした |
| deskil: `flow-optimize` | なし | 動かない | opencode のプラグインは登録しない（B-185）。usage 自体は B-198 で読めるようになった |
| feature-a: `review-loop`（flow で動くサンプル） | あり | 対応済み | `<base directory>` を基準にした指定にした |
| solo: `idea` | あり | 対応済み | `<base directory>` を基準にした指定にした |
| solo: `refine` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した |
| solo: `impl` | あり | 対応済み | `<base directory>` を基準にした指定にした |
| solo: `prio` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した |
| solo: `triage` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した |
| solo: `verify` | あり | 対応済み（実機は未確認） | `<base directory>` と `gate` の手順文は `triage` と同じ |
| solo: `init` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した。組み込みの `init` コマンドと同名 |
| solo: `full-review` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した |
| solo: `design-review` | あり | 対応済み（実機は未確認） | `<base directory>` を基準にした指定と `gate` の手順文は `full-review` と同じ。レビュー役は `general` のサブエージェント |
| solo: `wiki` | あり | 対応済み | `<base directory>` を基準にした指定にした。`gate` の手順文も直した |
| solo: `loop` | あり | 対応済み | B-194 で直した（「solo の loop」）。利用枠と費用の上限も B-197 で対応した（`opencode.db` と usage API から読む） |

`init`、`full-review`、`wiki` も B-185 で同じように直した。

opencode のプラグイン経由では、表の solo スキルの ID は `solo-` prefix 付き（`solo-idea`、`solo-loop` など）で、deskil スキルの ID はディレクトリ名のまま（`flow-author` など）。Claude Code では表の `solo:idea` などのままである。表示名（`name`）はどちらも front matter のまま。

## solo の loop

B-194 の実装後の状態である。B-197 で利用枠と費用の上限も対応した。B-187 に残るのは画面表示である（usage と timeline は B-198 で対応）。

- プラグインが `solo-loop`（primary）、`solo:impl-worker`、`solo:fix-worker`、`solo:wiki-worker` を登録する。ワーカーの定義は `plugins/solo/agents/*.md` を読む。`skills` の指定だけではエージェントが登録されない。
- 実行するときは `solo-loop` エージェントに切り替えて、`loop` スキルを呼ぶ。solo スキルの ID は `solo-loop`（B-201）になり、エージェント ID の `solo-loop` と同じ文字列になる。`@solo-loop` の呼び出しが衝突しないかは実機で未確認である。
- 4 つのエージェントは shell の `gh *` と `git *push*` を deny にし、ワーカーは `deskil solo merge*`、`deskil solo publish*`、`deskil solo loop*`、`question`、`subagent` も deny にする（マージと loop の操作は親だけ）。
- エンジンは、委譲ステートの `next` を実行済みのワーカーのセッションからの `next` を拒否する。loop で委譲ステートを使うのは wiki の更新だけで、実装の worker には loop の run id を渡さない。`deskil solo` の中の git と gh は shell ツールを通らない。

制限の限界:

- コマンド文字列の照合なので、完全な防御ではない。`git *push*` は、`git stash push` のように `push` を含むほかの git コマンドにも一致する見込みである。
- 利用者かプロジェクトの opencode 設定のルールは、プラグインのルールより後ろに並び、後のルールが勝つ。設定が shell を許可していると（`"bash": "allow"` など）、deny は打ち消される。実行前に設定を確かめる。
- ワーカー定義の `tools` は読まれない。上の deny 以外は、利用者の権限が許すツールをすべて使える。
- `build` など別のエージェントで実行すると、マージするセッションは制限されない。
- 独立レビューを行う組み込みの `general` エージェントには、この deny は付かない見込みである（サブエージェントは自分の定義の権限で動く）。

利用枠と費用の上限は、`CLAUDE_CODE_SESSION_ID` がなく `OPENCODE_SESSION_ID` があるときに、次のように読む（B-197）。

- 費用は `opencode.db`（`$XDG_DATA_HOME`、なければ `~/.local/share` の `opencode/opencode.db`）の `session_v2.cost` を、自分のセッションと `parent_id` の子孫セッションまで合計して読む。読めない、行がない、cost が 0 のときは警告を出して上限を無視する（無料モデルは 0 なので止めようがない）。
- 利用枠は `opencode api get /api/experimental/usage/limits --param location=<リポジトリのルート>` を呼び、`data.go.rolling.percent` を 5 時間、`data.go.weekly.percent` を週の使用率として、残りを `100 - percent` で計算する。`limited: true` の窓は残り 0 とする。
- この API は experimental であり、サインインしていない、Go プランでない（`go` が null）、コマンドが失敗するときは警告を出し、その回は上限を無視して続行する。Go プラン以外では利用枠の上限は効かない。

## usage と timeline（opencode）

B-198 の実装後の状態である。`usage.py` が `opencode.db` を読み取り専用で直接読み、既存の usage / timeline の計算に渡す。Claude の経路（`CLAUDE_CODE_SESSION_ID` と `~/.claude/projects`）は変えていない。

- `flow.py` は、`CLAUDE_CODE_SESSION_ID` がなければ `OPENCODE_SESSION_ID` をセッション ID として記録し、`session_kind = "opencode"` を残す（run と history の各エントリ）。
- `opencode.db` の場所は `$XDG_DATA_HOME`（なければ `~/.local/share`）の `opencode/opencode.db`（opencode v2.5.1 で確認）。
- 読むテーブルと列:
  - `session_v2`: `id`、`parent_id`、`agent`、`time_created`、`time_updated`。サブエージェントは `parent_id` の子孫セッションとして辿り、名前は `agent` から取る。
  - `session_message`: `session_id`、`type = 'assistant'`、`time_created`、`data`。`data` の `time.created` を turn の時刻、`tokens.input` → `input`、`tokens.cache.write` → `cache_create`、`tokens.cache.read` → `cache_read`、`tokens.output + tokens.reasoning` → `output` として数える。
  - `session_part`: `session_id`、`message_id`、`type = 'tool'`、`data`。`data.name` をツール名として数え、`data` に `run_id` を含むツール呼び出しを driver の判定に使う（`run_id` を含む呼び出しが最も多いセッションが driver。同数ならメインセッション）。
- driver のセッションの turn をメイン、driver の子孫セッションの turn を `sub = True` のサブエージェントとして扱う。サブエージェントの期間はセッション・メッセージ・ツールの時刻の最小から最大まで。
- 待ち時間は `question` ツールの `data.time.created` から `data.time.completed` までとする。実行中の run で完了していない `question` は、その開始から `now` までを待ち時間に含める。
- `opencode.db` のスキーマは opencode の内部形式であり、版で変わりうる（確認したのは v2.5.1）。変わったらこの節とアダプタを直す前提とする。

## 画面表示（opencode）

B-199 の実装後の状態である。RPC と TUI パートは公式ドキュメントをもとに実装し、TUI での動作は未確認である（「手で確かめること」）。

- パッケージに TUI パート（`./tui`）と RPC（`./rpc`）を追加した。`./rpc` は `deskil.progress` の定義で、`progress({sessionIDs})` が `{schema: 1, runs}` を返す。
- server パートが `ctx.rpc.register` で `deskil.progress` を登録し、受け取ったセッション ID ごとに `deskil flow progress --session <id> --json` を実行して、`run_id` で重複を除いてまとめる。セッション ID は `[A-Za-z0-9_-]+` だけを CLI に渡す。`deskil` の実行が失敗したときはエラーにする。
- TUI パートは `context.client.rpc(FlowProgress)` で呼び、`context.data.session.family` から現在のセッションと子セッションの ID を集める。
  - `sidebar.content` に、現在のセッションと子セッションの flow run を常時表示する。表示内容は `/deskil-panel` のパネルと同じで、`paneRows` の行（後述）を描く。描画入力に高さ（`bodyRows` か `height`）があれば現在地を中心に省略し、なければ全行を出す。loop は loop スキルの flow run なので同じ一覧に出る。loop の run レコード（`deskil solo loop`）は別に表示しない。
  - `/deskil-panel` の slash コマンドで `session.panel` を開く（名前は `deskil.panel`）。他の名前のパネルには描画しない。
  - パネルの内容は Claude Code の `deskil-panel` のペインと同じで、`plugins/deskil-panel/hooks/view.ts` の純粋なビュー模型 `paneRows` を `shared/panel/model.ts` 経由で使う。ヘッダー（定義名・status・経過時間）、定義の状態の注記、状態一覧（`✓` / `·` / `▶`、訪問回数、滞在時間、gate の `waiting for approval`）、現在地の下の遷移、group の折りたたみ、`other ends`、実行中が複数なら `also running` を描く。描画入力に高さ（`bodyRows` か `height`）があれば `paneRows` が現在地を中心に省略し、なければ全行を出す。エラーは RPC のメッセージを折り返し 1 行で出す（Claude Code のインストール・更新の案内文への言い換えはしない）。
  - サイドバーとパネルの文字色は `tone` を `context.theme` の色に対応させる（`current` は accent、`gate` は warning、`done` は success、`skipped` と `note` は muted、ほかは `text.base`。その色がなければ `text.base` に落とす）。
- 共有ビュー模型の入口は `shared/panel/model.ts` で、中身は `plugins/deskil-panel/hooks/view.ts` の再 export。Claude Code のプラグインは自分のフォルダーの外を import できないため実体はプラグイン側に置き、ほかのエージェントのアダプタは `shared/panel/model.ts` を読めば同じ表示内容を組み立てられる。
- `package.json` の peer 依存は `@opentui/core`、`@opentui/solid`、`solid-js`。TUI パートは `tui/index.tsx` で、Solid の JSX として書く（opencode が変換して読み込む）。
- RPC は、セッションのロケーション（`context.data.session.get(sessionID)?.location`、なければ `context.location`）を第 2 引数 `{ location }` で渡して呼ぶ。ロケーションを省くとサーバーの既定ロケーションで実行され、別のプロジェクトの cwd で `deskil flow progress` が動いて空の `runs` になる（B-203）。
- スロットの表示は store を読む Solid のリアクティブな子要素で描き、`refresh` の結果がサイドバーとパネルに反映されるようにする（B-203）。
- 利用枠の保存と表示は B-197 で扱い、この項目では扱わない。

## レビュー系スキル（opencode-power-pack）

`impl` のレビューの手順は、`code-review` / `simplify` / `security-review` というスキルがあれば使い、なければモデル自身がレビューする。opencode では、この 3 つはスキルとして使えない見込みである（組み込みの `/review` コマンドを flow の途中でモデルが呼べるかは未確認）。

スキルがない場合の候補として [opencode-power-pack](https://github.com/waybarrios/opencode-power-pack) がある。以下は 2026-12-20 にリポジトリの説明を読んだ時点の情報である。プラグインとしての導入は 2026-12-25 に隔離した環境の opencode v2.5.1 で確かめた（`npx` での導入と、導入後のスキルの動作は未確認）。

- `SKILL.md` 形式で `code-review`、`security-review` を含み、OpenCode 1.18.7 以降と 2.x に対応と書かれている。`simplify` に当たるスキルはないようなので、`simplify` の手順は自前の文で進める。
- 導入方法は 2 つある。
  - プラグインで全部入れる: `opencode plugin add "github:waybarrios/opencode-power-pack"`
  - 選んで `~/.agents/skills` にコピーする: `npx @waybarrios/opencode-power-pack@latest install code-review security-review`
- 更新が入るように、版は固定しない。プラグインは `opencode plugin update` で更新し、`npx` でコピーした場合は同じコマンドをもう一度実行する。`--profile recommended` には `security-review` が含まれないので、スキル名を指定する（2026-12-21 に `v0.6.0` の `skillsets.json` で確認）。
- 第三者のコードであり、opencode の既定の `build` エージェントは権限がほぼすべて許可なので、導入前と更新前に中身を確認する。
- `v0.6.0` の `security-review` は、基準のコミットの指定も PR も upstream もないと「未完了」で終わると書かれている。`solo` の項目のブランチは push するまで upstream がないので、`impl` の `security_review` の手順文で、`origin/<デフォルトブランチ>` との merge base を基準として渡すように指示している（動作は未確認）。
- `impl` の `review` で `code-review` が実際に呼ばれるかは、未確認である（「手で確かめること」の 7）。

## 手で確かめること

flow を使うスキル（例: `idea`）を opencode で起動し、次を確かめる。まだ実施していない。

1. `skills` に `plugins/solo/skills` を指定して、`idea` を呼び出せること。
2. `<base directory>` の指定で、`flow start` がスキルのディレクトリの `flow.toml` を使うこと。
3. `gate` のある手順で、`question` ツールで質問されること。
4. `solo-loop` で、項目 1 件が実装からマージまで進むこと。
5. `solo-loop` とワーカーで、`gh pr merge`、`git push`、`git -C . push` が拒否されること。2026-12-20 に確認済み（opencode v2.5.1）。
   - 使い捨てのリポジトリ（push 先はローカルの bare リポジトリ）で `opencode run --standalone --agent solo-loop` を実行し、ワーカーは `subagent` ツールで起動した。3 つのエージェントのすべてで、3 つのコマンドが `permission.rejected`（`Permission denied: shell`）になり、push 先は変わらなかった。
   - `XDG_CONFIG_HOME` を空のディレクトリに向けたので、利用者の設定がある状態は確かめていない。
   - グローバル設定に `github:wtnb75/deskil`（main 版）があると、プロジェクトの `plugins` に書いたローカル版のエージェントは登録されなかった。同じプラグイン ID が原因とみているが、未確認である。
6. 長いコマンド（`deskil solo run test`、`merge`）がタイムアウトしたとき、バックグラウンドに移って終了が通知され、同じコマンドが二重に起動されないこと。
7. `HOME` と `XDG_*` を別のディレクトリに分けた環境の opencode v2.5.1 に、中身を確認してから opencode-power-pack を導入し、`impl` の `review` で `code-review` が呼ばれ、`security_review` で `security-review` が呼ばれて「未完了」にならずに終わること。結果はこの文書に書き、呼ばれない場合は README と `init` の案内もその結果に合わせる。
8. opencode で `solo` の `refine` を 1 ステップ進め、サイドバーに flow の run と現在の状態が出ること。
9. opencode で `/deskil-panel` を実行し、flow の run の一覧がパネルで開くこと。
10. opencode の `solo-loop` で loop を開始し、サイドバーか `/deskil-panel` に loop の flow run の進み具合が出ること。
