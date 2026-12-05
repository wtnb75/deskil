# flow スキルの書き方の基準 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `deskil` の flow スキルと、そこから作るスキルのプロンプトを簡潔で明瞭にする。

**Architecture:** 書き方の基準を `flow-author/writing.md` の 1 か所に置き、`flow-author`・`flow-convert`・`flow-review` の `SKILL.md` から `${CLAUDE_PLUGIN_ROOT}` のパスで読ませる。既存の 5 スキルは同じ基準で直す。

**Tech Stack:** Markdown、flow 定義（TOML）、pytest

**Spec:** `docs/superpowers/specs/2026-12-04-flow-writing-guide-design.md`

## Global Constraints

- `plugins/` の中は英語で書く。
- `shared/flow/flow.py` と `lint` は変えない（B-082）。`deskil` 以外のプラグインは変えない（B-083）。
- 各スキルの `allowed-tools` は `Bash(deskil --version), Bash(deskil flow:*)` のまま。導入確認の文は、最初の `deskil flow ` より前に残す。
- `flow-author/SKILL.md` の `## 5.` の見出しと、その後ろの導入確認と `allowed-tools` の指示を残す。
- エンジンのコマンドは `deskil flow …` と書く。
- `flow.toml` のプロンプトに `${CLAUDE_PLUGIN_ROOT}` を書かない（展開されない）。
- 変更するのは文章と構成だけで、flow のステートと遷移は変えない。

## Review Focus

- `flow-author` の「Rules」を移すときに制約が落ちる。作った定義が `lint` で通らない、または `run` が実行されない（タスク 2 のテストで固定する）。
- 短く書き直して、ステップの動作が変わる。対応する `when` と禁止事項（gate、確認待ち、`Do not edit`）は残る（差分を読んで確かめる）。
- インストールしたプラグインで `writing.md` が読めない。パスは `${CLAUDE_PLUGIN_ROOT}` から書く（タスク 1 のテスト）。
- `flow-convert` の中で基準が読まれない。`write` と `rewrite` の両方が指す（タスク 3 のテスト）。
- 変更前に始めた `flow-convert` / `flow-export` の実行は、定義が変わるため `next` が止まる。想定どおりで、対応はしない（PR の説明に書く）。

テストは `tests/test_deskil_plugin.py` に足す。各タスクの確認は `task test` と `task lint` がどちらも成功すること。

---

### Task 1: 書き方の基準

**Files:** Create `plugins/deskil/skills/flow-author/writing.md`。Modify `flow-author`・`flow-convert`・`flow-review` の `SKILL.md`、テスト。

**Produces:** 基準ファイル `${CLAUDE_PLUGIN_ROOT}/skills/flow-author/writing.md`。ほかのタスクは「the writing guide」と呼ぶ。

- [ ] テストを足し、失敗を確認する

```python
GUIDE = "${CLAUDE_PLUGIN_ROOT}/skills/flow-author/writing.md"


@pytest.mark.parametrize("skill", ["flow-author", "flow-convert", "flow-review"])
def test_skills_read_the_writing_guide(skill):
    assert (CORE / "skills" / "flow-author" / "writing.md").is_file()
    assert GUIDE in (CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
```

- [ ] `writing.md` を次の内容で作る

```markdown
# Writing guide for flow skills

Apply this to every prompt, `when` and `SKILL.md` you write or review.

1. One state does one job.
2. A prompt says what to do and when the step is done. Keep a reason or background only if the reader needs it to decide something.
3. A `when` is a condition that can be judged from the result of the step.
4. Say each thing in one place: in `SKILL.md` or in the flow, not both.
5. When converting a skill, keep what each step does. Rewording and shortening are fine.
```

- [ ] 3 つの `SKILL.md` に、パスと「読んでから書く（レビューする）」の 1 文を足す
- [ ] テストの成功を確認して commit する

### Task 2: `flow-author` を短くする

**Files:** Create `plugins/deskil/skills/flow-author/reference.md`。Modify `flow-author/SKILL.md`、テスト。

- [ ] テストを足し、失敗を確認する

```python
def test_author_keeps_key_details_in_the_reference():
    base = CORE / "skills" / "flow-author"
    skill = (base / "SKILL.md").read_text(encoding="utf-8")
    ref = (base / "reference.md").read_text(encoding="utf-8")
    assert "${CLAUDE_PLUGIN_ROOT}/skills/flow-author/reference.md" in skill
    for needle in (
        "delegate",
        "gate",
        "--approval",
        "timeout",
        "output_lines",
        "${DEF_DIR}",
        "--ref",
        "exits",
        "--allow-end",
    ):
        assert needle in ref
    assert "exactly as written" not in skill
```

- [ ] 「Rules」を分ける。`SKILL.md` に残すのは、id と label の形式、`goto` / `choices` / `end` はちょうど 1 つ、長い文は `{ file = ... }`、そして `delegate`・`gate`・`run`・`include` を各 1 行（何に使うか）と「使う前に reference を読む」。詳細の制約は項目ごとの箇条書きにして `reference.md` に移し、事実は落とさない。エンジン内部の理由は、書き手の判断に要るものだけ残す
- [ ] 「Rename states」の `--allow-end` の詳細も `reference.md` に移し、`SKILL.md` は「手で改名せず `deskil flow rename` を使う」と参照だけにする
- [ ] 「Every command below is run exactly as written.」を「Run the commands below as written, replacing each `<...>` placeholder.」にする
- [ ] 残りの本文を基準で見直し、テストの成功を確認して commit する

### Task 3: `flow-convert`

**Files:** Modify `flow-convert/SKILL.md`、`flow-convert/flow.toml`、テスト。

- [ ] テストを足し、失敗を確認する

```python
def test_convert_follows_the_writing_guide_without_duplicates():
    base = CORE / "skills" / "flow-convert"
    flow = tomllib.loads((base / "flow.toml").read_text(encoding="utf-8"))
    for state in ("write", "rewrite"):
        assert "writing guide named in SKILL.md" in flow["states"][state]["prompt"]
    assert "only restructure" not in (base / "flow.toml").read_text(encoding="utf-8")
    skill = (base / "SKILL.md").read_text(encoding="utf-8")
    assert "## Which skills suit a flow" not in skill
    assert "## What moves and what stays" not in skill
```

- [ ] `SKILL.md` から 2 つの表を節ごと消す（正は `assess` と `read`）
- [ ] `notes.always` と `write` の「構成だけ変える」を、基準 5（動作を保つ。言い回しは短くしてよい）にする。`write` と `rewrite` は「Read the writing guide named in SKILL.md」で始める
- [ ] `table` の note 列の指示に、書き直しで意味が変わりうる箇所を印すことを足す
- [ ] 残りのプロンプトを基準で見直す。`deskil flow fmt` と `deskil flow lint` を通し、テストの成功を確認して commit する

### Task 4: `flow-review`・`flow-export`・`flow-optimize`

**Files:** Modify 3 スキルの `SKILL.md`、`flow-export/flow.toml`、テスト。

- [ ] テストを足し、失敗を確認する

```python
def test_review_checks_prose_and_lists_runs_one_way():
    text = (CORE / "skills" / "flow-review" / "SKILL.md").read_text(encoding="utf-8")
    assert ".flow/runs" not in text and "deskil flow runs" in text
    review = text.split("## Review a definition", 1)[1].split("## Debug a run", 1)[0]
    assert "writing guide" in review and "SKILL.md" in review


@pytest.mark.parametrize("skill", ["flow-review", "flow-optimize"])
def test_placeholder_commands_are_not_called_exact(skill):
    text = (CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "exactly" not in text.split("## ", 1)[0]
```

- [ ] `flow-review`: 「Review a definition」に、定義と呼び出し元の `SKILL.md` を基準で確かめる手順を足す。「Debug a run」の手順 1 は `deskil flow runs` にし、手順 4 との重複を整理する
- [ ] `flow-review`・`flow-optimize`: 置き換え箇所の一文をタスク 2 と同じ文にする
- [ ] `flow-optimize`: 同じ指示の繰り返し（数字が示さない提案をしない、の重複など）を 1 つにする。`Do not edit` は残す
- [ ] `flow-export`: `report_lost` は、出力された `dropped information` の各項目だけを説明する形にする（項目ごとの説明は残す）
- [ ] `deskil flow fmt` と `lint` を通し、テストの成功を確認して commit する

### Task 5: 仕上げ

- [ ] `git diff origin/main -- plugins` を読み、落ちた制約と変わった動作がないか確かめる
- [ ] 設計書の「状態」と「未決事項」を結果に合わせる
- [ ] 効果の確認（承認された場合のみ）: ブランチのある 1 つのサンプルスキルを、基準あり・なしで各 5 回変換し、プロンプトの文字数、重複、動作の欠落を読んで比べる。しない場合は PR に未測定と書く
- [ ] push し、PR #93 の説明を実装の内容に直す。マージはしない
