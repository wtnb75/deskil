# solo:verify 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** たまった `(manual)` 条件を、仕分けてまとめて確認し、結果を項目に残す `solo:verify` スキルを追加する。

**Architecture:** `plugins/solo/skills/verify/` に `SKILL.md` と `flow.toml` を置く。CLI は変えない。`deskil solo pending` / `show` / `check` / `new` / `lint` を使い、記録は項目の本文に Edit で追記する。

**Tech Stack:** deskil flow の定義（TOML）、pytest

**Spec:** `docs/superpowers/specs/2026-12-25-solo-verify-design.md`

## Global Constraints

- `SKILL.md` と `flow.toml` は英語。`docs/` は日本語。
- `allowed-tools` は `Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)`。
- flow は `run` と `delegate` を使わない。特定の言語・ビルドツール・環境名（opencode など）を前提にしない。
- 配布するスキルに、このリポジトリの項目 ID を書かない。
- 記録の節は `## 確認記録`（`docs.language` が `en` なら `## Verification log`）。1 行は `- <日付> #<番号> <合格|不合格 → <ID>|不要|あとで>: <方法（環境・版）> → <観察した結果>`。チェックボックスは書かない。
- 印を付けるのは「合格」と「不要」だけ。

## Review Focus

- `archive/` にある項目: 記録は、そのファイルに追記する。
- 記録の節がすでにある項目: 節を増やさず、末尾に行を足す。
- 不合格で起票した項目が `done` でない: 「修正待ち」として案内せず、`done` なら再確認する。
- グループの一部の条件だけに返事があった: 返事のない条件は、合格にしない。
- 1 項目に条件が複数ある: `check` の番号は `pending` が出した番号を使う。

いずれも Task 1 の `test_verify_prompts_cover_the_edge_cases` で固定する。

---

### Task 1: スキルと flow

**Files:**
- Create: `plugins/solo/skills/verify/SKILL.md`
- Create: `plugins/solo/skills/verify/flow.toml`
- Test: `tests/test_solo_skills.py`

**Interfaces:**
- Produces: flow の引数 `ids`（既定 `""`、空なら全件）と、次の状態。

| 状態 | gate | 選択肢（この順） → 行き先 | やること |
|---|---|---|---|
| `load` | | `found` → `triage`、`none` → `report_none` | `pending`（`{{arg.ids}}` があれば絞る）と各項目の `show`。過去の記録を読み、修正待ちを外す。手元が `origin` のデフォルトブランチより古ければ伝える |
| `triage` | | goto `confirm`、`max_visits = 3` → `report_unchanged` | 必要なコードと文書を読み、A / B / C に分け、B を環境と操作でグループにする |
| `confirm` | ○ | `approved` → `auto`、`revise` → `triage` | 表を見せる。範囲も絞れる |
| `auto` | | `some` → `confirm_auto`、`nothing` → `next_group` | A を実行して証拠を集める。C の理由をまとめる。確認できないものは B へ |
| `confirm_auto` | ○ | goto `record_auto` | 証拠、C の理由、不合格の起票案を見せる。「no」も普通の返事 |
| `record_auto` | | goto `next_group` | 承認されたものだけ記録、`check`、起票 |
| `next_group` | | `group` → `guide`、`none` → `lint`、`max_visits = 200` → `lint` | 次の B グループを 1 つ選ぶ |
| `guide` | ○ | `failed` → `confirm_failed`、`answered` → `record`、`max_visits = 200` → `lint` | 版の事前確認、準備、操作、見る場所、条件ごとの期待する結果を出し、返事を待つ |
| `confirm_failed` | ○ | goto `record` | 不合格の起票案（タイトル）を見せる |
| `record` | | `stop` → `lint`、`continue` → `next_group` | 記録、`check`、承認された起票（`deskil solo new` と本文） |
| `lint` | | `ok` → `report`、`errors` → `fix` | `deskil solo lint` |
| `fix` | | goto `lint`、`max_visits = 2` → `report_fail` | lint の指摘を直す |
| `report` / `report_none` / `report_unchanged` / `report_fail` | | end | 合格・不合格・不要・残りの報告。未 commit で、反映は `deskil solo publish`（PR を作って merge する） |

`guide` の `failed` と `record` の `stop` を先頭に置くのは、`--results` なしの `dry-run` が全部の gate を通って終わるようにするため。

`[notes] always` に入れること（仕様の「記録の形式」と「守ること」）:
- Global Constraints の記録の形式。記録先は項目のファイル（バックログのディレクトリか、その `archive/`）。節があれば末尾に追記する。本文のほかの部分は変えない。
- 合格は、マージ済みの版で実際に観察した場合だけ。fake やテストの成功は証拠にしない。
- 手順は記録と現在のコードから毎回組み立てる。
- 料金がかかる操作、実際のリポジトリに PR や merge を作る操作は、先に承認を得る。設定を試すときは一時ディレクトリや分けた `HOME` を使う。
- `cd` しない。`publish` は利用者が頼むまで実行しない（`triage` の notes と同じ文）。

- [ ] **Step 1: 失敗するテストを書く**

`SKILLS` に `"verify"` を足し、`test_skills_say_publish_merges` の対象にも足し、`APPROVAL_GATES` に `"solo:verify": ["confirm", "confirm_auto", "guide", "confirm_failed"]` を足す。次を追加する。

```python
VERIFY = pytest.mark.skipif("verify" not in PRESENT, reason="verify is not written yet")


@VERIFY
def test_verify_happy_path(tmp_path):
    results = [
        "found",
        "approved",
        "some",
        "group",
        "answered",
        "continue",
        "none",
        "ok",
    ]
    assert path_of("verify", results, tmp_path) == [
        "load",
        "triage",
        "confirm",
        "auto",
        "confirm_auto",
        "record_auto",
        "next_group",
        "guide",
        "record",
        "next_group",
        "lint",
        "report",
    ]


@VERIFY
def test_verify_failure_files_after_approval_and_can_stop(tmp_path):
    results = ["found", "approved", "nothing", "group", "failed", "stop", "ok"]
    assert path_of("verify", results, tmp_path) == [
        "load",
        "triage",
        "confirm",
        "auto",
        "next_group",
        "guide",
        "confirm_failed",
        "record",
        "lint",
        "report",
    ]


@VERIFY
def test_verify_ends_without_changes(tmp_path):
    assert path_of("verify", ["none"], tmp_path) == ["load", "report_none"]
    out = path_of("verify", ["found", "revise", "revise", "revise"], tmp_path)
    assert out[-1] == "report_unchanged" and "auto" not in out


@VERIFY
def test_verify_lint_failures_end_in_report_fail(tmp_path):
    results = ["found", "approved", "nothing", "none", "errors", "errors", "errors"]
    assert path_of("verify", results, tmp_path)[-1] == "report_fail"


@VERIFY
def test_verify_prompts_cover_the_edge_cases():
    text = " ".join(flow_path("verify").read_text(encoding="utf-8").split())
    for needle in (
        "`archive/`",
        "never add a second section",
        "waiting for a fix",
        "not answered",
        "the number that `deskil solo pending` printed",
        "## Verification log",
        "## 確認記録",
        "fake",
    ):
        assert needle in text, needle
```

あわせて、記録の節を足しても条件の番号が変わらないことを固定する。

```python
def test_verification_log_does_not_change_the_criteria():
    import solo_items

    body = '+++\ntitle = "t"\nstatus = "done"\n+++\n## Acceptance\n- [ ] (manual) a\n'
    log = "\n## 確認記録\n- 2026-01-01 #1 あとで: x → y\n"
    for text in (body, body + log):
        item = solo_items.parse_item(Path("B-001.md"), text)
        assert [c.index for c in solo_items.criteria(item)] == [1]
```

- [ ] **Step 2: 失敗を確かめる**

Run: `uv run pytest tests/test_solo_skills.py -q`
Expected: `verify` のテストは skip、`APPROVAL_GATES` の `solo:verify` が FAIL（ファイルがない）

- [ ] **Step 3: `SKILL.md` と `flow.toml` を書く**

`SKILL.md` は `triage/SKILL.md` と同じ構成。`name: verify`、description は「Check the unchecked (manual) criteria of done items: verify what the agent can, guide the user through the rest in batches, and record the results in the items」。利用者が項目 ID を指定したら `--arg ids="<IDs>"` を付ける（`full-review/SKILL.md` の `paths` と同じ書き方）。

- [ ] **Step 4: テストを通す**

Run: `uv run pytest tests/test_solo_skills.py tests/test_opencode_plugin.py -q`
Expected: すべて PASS（opencode では `solo-verify` が自動で登録される）

- [ ] **Step 5: Commit**

`git commit -m "feat: add the solo:verify skill"`

### Task 2: 文書

**Files:**
- Modify: `README.md`（solo のスキル表）
- Modify: `docs/opencode.md`（「スキルごとの判定」の表）
- Modify: `docs/superpowers/specs/2026-12-08-solo-design.md`（ゴール 1、自動でマージしないスキルの列挙、`### triage` の後）
- Test: `tests/test_solo_plugin.py`

- [ ] **Step 1: 失敗するテストを書く**

`test_readme_documents_publish_and_all_skills` のスキルの並びに `"verify"` を足す。

Run: `uv run pytest tests/test_solo_plugin.py -q`
Expected: FAIL

- [ ] **Step 2: 文書を直す**

- `README.md`: 表の `triage` の次に ``| `verify` | Work through the unchecked `(manual)` criteria and record the results. |``
- `docs/opencode.md`: ``| solo: `verify` | あり | 対応済み（実機は未確認） | `<base directory>` と `gate` の手順文は `triage` と同じ |``。表の前後にスキルの数があれば合わせる。
- solo の設計書: 「10 個」を「11 個」にして `verify` を足し、自動でマージしない列挙に `verify` を足し、`### verify` の節を 3 行ほどで書いて新しい設計書を参照する。

- [ ] **Step 3: 全体を確かめる**

Run: `task test`
Expected: PASS

Run: `task lint`
Expected: 指摘なし

- [ ] **Step 4: Commit**

`git commit -m "docs: describe the solo:verify skill"`

## 実装後の確認（利用者と）

`claude --plugin-dir plugins/solo` でこのブランチのプラグインを読み込み、`/solo:verify` を今の未確認の条件に対して実行する。
