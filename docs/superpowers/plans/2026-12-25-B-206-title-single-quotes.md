# B-206 タイトルの単一引用符化と `deskil solo new` の拒否 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `solo:idea` / `refine` / `triage` / `full-review` の flow が `deskil solo new --title` にタイトルを単一引用符で渡すようにし、`deskil solo new` 自体も単一引用符や改行を含むタイトルを拒否する。

**Architecture:** flow の手順文を `verify` と同じ表現に揃え、CLI の検証は `shared/flow/solo.py` の `cmd_new` の先頭に足す。テストは flow 側を `tests/test_solo_skills.py`、CLI 側を `tests/test_solo_new.py` に追加する。

**Tech Stack:** deskil flow 定義（TOML）、Python、pytest

**Spec:** `docs/backlog/B-206.md`

## Global Constraints

- `plugins/solo/skills/*/flow.toml` の手順文は英語。`docs/` は日本語。
- flow の `--title` は `'<title>'` と書き、`--title "` を残さない。
- 「タイトルに単一引用符と改行を入れてはならない」旨の表現は `no single quote and no newline` を含める（`verify` と同じ）。
- `deskil solo new` は単一引用符（`'`）または改行（`\n` / `\r`）を含むタイトルを `SoloError` で拒否し、終了コード 1 で、ファイルを作らない。
- 二重引用符やバックスラッシュを含むタイトルは従来どおり作成できる（`test_title_with_quotes_stays_valid` を壊さない）。
- 検証は `deskil solo run test` と `deskil flow lint <flow.toml>` で行う。

## Review Focus

- タイトルに単一引用符だけを含む: 拒否される。
- タイトルに改行（`\n` または `\r`）だけを含む: 拒否される。
- タイトルに二重引用符やバックスラッシュを含む: 従来どおり作成できる。
- 4 つの flow の `[notes] always` にある TOML エスケープ済み文字列: パース後の文字列でも `--title '<title>'` になっている。
- 4 つの flow のすべての `deskil solo new --title` 出現箇所（`idea` 1、`refine` 1、`triage` 2、`full-review` 2）: 漏れなく単一引用符になっている。

---

### Task 1: `deskil solo new` のタイトル検証

**Files:**
- Modify: `shared/flow/solo.py`
- Test: `tests/test_solo_new.py`

**Interfaces:**
- Consumes: 既存の `SoloError`（`main` が捕まえて終了コード 1 を返す）
- Produces: `cmd_new` が `args.title` に `'`、`\n`、`\r` のいずれかを含むとき `SoloError` を送出する

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_solo_new.py` の `test_title_with_quotes_stays_valid` の後に追加する:

```python
@pytest.mark.parametrize(
    "title", ["it's broken", "line one\nline two", "line one\rline two"]
)
def test_title_with_single_quote_or_newline_is_rejected(
    tmp_path, monkeypatch, capsys, title
):
    d = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert solo.main(["new", "--title", title]) == 1
    err = capsys.readouterr().err
    assert "title" in err and "single quote" in err and "newline" in err
    assert list(d.iterdir()) == []
```

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `pytest tests/test_solo_new.py -k single_quote -v`
Expected: FAIL（現在はタイトルが作成される）

- [ ] **Step 3: 実装する**

`shared/flow/solo.py` の `cmd_new` の先頭で `cfg = _config()` より前に検証を入れる:

```python
def cmd_new(args: argparse.Namespace) -> int:
    if "'" in args.title or "\n" in args.title or "\r" in args.title:
        raise SoloError(
            "title must not contain a single quote or a newline: "
            "rephrase it without them"
        )
    cfg = _config()
```

`new` の subparser の description の末尾に一文を足す:
`--title must not contain a single quote or a newline.`

- [ ] **Step 4: テストが通ることを確かめる**

Run: `pytest tests/test_solo_new.py -v`
Expected: PASS（既存の `test_title_with_quotes_stays_valid` も含む）

---

### Task 2: 4 つの flow の手順文と固定テスト

**Files:**
- Modify: `plugins/solo/skills/idea/flow.toml`
- Modify: `plugins/solo/skills/refine/flow.toml`
- Modify: `plugins/solo/skills/triage/flow.toml`
- Modify: `plugins/solo/skills/full-review/flow.toml`
- Test: `tests/test_solo_skills.py`

**Interfaces:**
- Consumes: なし
- Produces: 各 flow のすべての `deskil solo new --title` が `--title '<title>'` になり、同じ flow に `no single quote and no newline` を含む文がある

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_solo_skills.py` の `test_skills_say_publish_merges` の後に追加する:

```python
@pytest.mark.parametrize("skill", ["idea", "refine", "triage", "full-review"])
def test_solo_new_titles_are_in_single_quotes(skill):
    # a title may come from people or reviewed text: the shell must not expand it
    data = tomllib.loads(flow_path(skill).read_text(encoding="utf-8"))
    prompts = [st.get("prompt", "") for st in data["states"].values()]
    prompts += data.get("notes", {}).get("always", [])
    joined = "\n".join(prompts)
    assert joined.count("--title") == joined.count("--title '<title>'") >= 1
    assert '--title "' not in joined
    assert "no single quote and no newline" in joined
```

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `pytest tests/test_solo_skills.py -k single_quotes -v`
Expected: FAIL（4 skill すべてで `--title "` が残っている）

- [ ] **Step 3: flow を直す**

`plugins/solo/skills/idea/flow.toml` の `[states.write]`:

```toml
prompt = """For each new item, run `deskil solo new --title '<title>'` (keep the title in single quotes as shown, with no single quote and no newline inside it: rephrase it if needed; it prints the new id and creates `<ID>.md` in the backlog directory
with `status = "todo"`, `priority = "P2"`, `created` today and a body template; add `--priority` for another priority, and
`--depends <ID>,<ID>` only when the item cannot start before another item is done). Always give the item one category with
`--category <name>` (security, performance, feature, bugfix, refactor or docs by default; the category names declared in
`.solo/config.toml` when it declares them). Then fill the body of that file with Edit:
the background (why it matters, or why it is not done now), what to do, and what is still undecided."""
```

`plugins/solo/skills/refine/flow.toml` の `[states.write_deferred]` の 3 行目:

```toml
  `deskil solo new --title '<title>' --category <name>` (keep the title in single quotes as shown, with no single quote and no newline inside it: rephrase it if needed; it prints the new id and creates the file; the category is one of
```

`plugins/solo/skills/triage/flow.toml` の `[notes] always` の 2 番目の要素:

```toml
  "Items are created like idea does: with `deskil solo new --title '<title>'` (keep the title in single quotes as shown, with no single quote and no newline inside it: rephrase it if needed; one call for each item; it prints the id and creates the file with `status = \"todo\"`, `priority = \"P2\"`, `created` today and a body template in the language of the config's `docs.language`), then the body is written with Edit.",
```

同じく `[states.apply]`:

```toml
prompt = """Create each approved item with `deskil solo new --title '<title>' --category <name>` (keep the title in single quotes as shown, with no single quote and no newline inside it: rephrase it if needed; once per item; the category is one of security, performance, feature, bugfix, refactor or docs, or of the category names declared in `.solo/config.toml` when it declares them) and write its body with Edit. Then remove every processed file of the
`rejected` directory with `deskil solo rejected remove <ID>...` (its history stays in git; it removes only files of that directory).
Process a file only if every finding in it was either filed or judged invalid."""
```

`plugins/solo/skills/full-review/flow.toml` の `[notes] always` の 2 番目の要素:

```toml
  "Items are created like idea does: with `deskil solo new --title '<title>'` (keep the title in single quotes as shown, with no single quote and no newline inside it: rephrase it if needed; one call for each item; it prints the id and creates the file with `status = \"todo\"`, `priority = \"P2\"`, `created` today and a body template in the language of the config's `docs.language`; add `--priority P1|P3` for another priority). Never guess an id and never write the front matter by hand. Then the body is written with Edit.",
```

同じく `[states.create]`:

```toml
prompt = """For each approved candidate (at most 15 in total) run `deskil solo new --title '<title>'` (keep the title in single quotes as shown, with no single quote and no newline inside it: rephrase it if needed; add `--priority P1|P3` when it is not P2, and always `--category <name>`: the category that fits the review point the problem was
found in, such as security, performance or refactor; the category names declared in `.solo/config.toml` when it declares them) and write the
body of that file with Edit: the background (what is wrong, where, and why it matters), what to do, and what is still undecided.
Do not write acceptance criteria: `refine` does that."""
```

- [ ] **Step 4: テストが通ることを確かめる**

Run: `pytest tests/test_solo_skills.py -k "single_quotes or lint" -v`
Expected: PASS（4 skill のテストと既存の lint テスト）

- [ ] **Step 5: flow の lint を通す**

Run: `for s in idea refine triage full-review; do deskil flow lint plugins/solo/skills/$s/flow.toml; done`
Expected: 出力なしで終了コード 0

---

### Task 3: 全体の検証

- [ ] **Step 1: ビルド・テスト・lint を流す**

Run: `deskil solo run build && deskil solo run test && deskil solo run lint`
Expected: すべて終了コード 0
