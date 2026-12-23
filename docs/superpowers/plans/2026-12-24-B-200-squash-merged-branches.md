# squash merge 済みブランチの判定共通化（B-200）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** squash merge 済みのブランチを「未マージ」と誤判定していた `sync`・`publish` の追従・`create_pr`・`_find_branch` を、`git cherry` を使う共通ヘルパーで直す。

**Architecture:** `shared/flow/solo_publish.py` に `unmerged_commits(cfg, base, ref)` を置き、`git cherry <base> <ref>` の `+` のコミット一覧を返す。空なら ref の全コミットが base にパッチ同等で取り込み済みとみなす。`sync_default` はデフォルトブランチへ切り替えて fast-forward、`_sync_working_tree` は `reset --keep`、`create_pr` は `no commits` 拒否、`_find_branch` は候補から除外する。

**Tech Stack:** Python 3.11+、git（`git cherry` / `merge-base` / `reset --keep` / `switch`）、pytest。

**Spec:** `docs/backlog/B-200.md`

## Global Constraints

- 未コミットの変更や未取り込みのコミットがあるときは、何も変えずにエラーにする。
- `sync` はデフォルトブランチに切り替えて fast-forward する（デフォルトブランチ自身が分岐している場合は従来どおりエラー）。publish の追従はブランチ名を保つ。
- `create_pr` で `gh` を呼ぶ前、`_find_branch` の候補選択で共通ヘルパーを使う。
- 複数コミットが 1 つの squash commit になった場合は `git cherry` で検出できない制限として残す。

## Review Focus

- `sync` でデフォルトブランチへ切り替えたあと `merge --ff-only` が失敗した場合に、元のブランチへ戻さず中途半端に切り替わらないこと（事前に切り替え先が fast-forward 可能か確認する）。
- 未コミットの変更がある squash merge 済みブランチで `sync` が何も変えないこと。
- 別の worktree がデフォルトブランチを使用中で `git switch` が失敗したとき、ブランチ・HEAD・作業ツリーが変わらないこと。
- `publish` の `reset --keep` が、公開した変更を戻したあとの無関係な未コミット変更を消さないこと。
- 未取り込みのコミットがあるブランチでは、各操作が従来の結果（エラー・追従しない・PR 作成）のままであること。

---

### Task 1: `unmerged_commits` と `sync_default`

**Files:**
- Modify: `shared/flow/solo_publish.py`
- Modify: `shared/flow/solo_branch.py`
- Test: `tests/test_solo_publish.py`, `tests/test_solo_sync.py`

**Interfaces:**
- Produces: `solo_publish.unmerged_commits(cfg: Config, base: str, ref: str) -> list[str]`。`git cherry <base> <ref>` を実行し、`+` で始まる行のコミット SHA を返す。git が失敗すれば `SoloError`。
- Consumes: `sync_default` の既存の `is_ancestor`。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_solo_publish.py`:
- 単一コミットのブランチの変更と同じ変更を origin/main に入れたとき `unmerged_commits(cfg, "origin/main", "solo/B-009") == []`。
- 未取り込みのコミットがあるときはその SHA を含む一覧を返す。

`tests/test_solo_sync.py`:
- squash merge 済みの項目ブランチできれいな作業ツリーのとき `sync` が成功し、`main` に切り替わり `HEAD == origin/main`、出力に `switched to main` と `fast-forwarded` が含まれる。
- 未コミットの変更がある squash merge 済みブランチでは非 0 で、ブランチ・HEAD・作業ツリーが変わらない。
- デフォルトブランチを別の worktree が使用中なら非 0 で、ブランチ・HEAD・作業ツリーが変わらない。
- 既存の分岐（未マージのコミット）テストは従来どおり `diverged` で失敗する。

- [ ] **Step 2: テストを実行して失敗を確認する**

Run: `uv run --with pytest pytest tests/test_solo_publish.py tests/test_solo_sync.py -q`
Expected: 追加テストが失敗する。

- [ ] **Step 3: 実装する**

- `solo_publish.py`: `unmerged_commits(cfg, base, ref)` を追加（`git(cfg.root, "cherry", base, ref)`）。
- `solo_branch.py` の `sync_default`: 分岐時に現在ブランチがデフォルトでなく、`dirty_entries(cfg)` が空で、`unmerged_commits(cfg, base, "HEAD")` が空なら、ローカルデフォルトブランチが存在する場合は `is_ancestor(f"refs/heads/{default}", base)` を確認してから `git switch <default>` → `git merge --ff-only --no-overwrite-ignore base` し、`switched to <default> and fast-forwarded to <sha> (<base>)` を返す。条件を満たさないときは従来どおり `SoloError`。

- [ ] **Step 4: テストを実行して成功を確認する**

Run: `uv run --with pytest pytest tests/test_solo_publish.py tests/test_solo_sync.py -q`
Expected: PASS。

### Task 2: `_sync_working_tree` の追従

**Files:**
- Modify: `shared/flow/solo_publish.py`
- Test: `tests/test_solo_publish.py`

**Interfaces:**
- Consumes: `unmerged_commits`。
- Produces: `_sync_working_tree` が squash merge 済み（祖先でないが `unmerged_commits` が空）のとき、変更を戻したあと `git reset --keep <base>` で現在のブランチを base に進める。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_solo_publish.py`:
- squash merge 済みの非デフォルトブランチで publish すると `result.synced` が True、ブランチ名はそのまま、`HEAD == origin/main`、`note:` が出ない。
- 無関係な未コミット変更が reset 後も残る。
- 未マージのコミットがあるブランチでは従来どおり `synced` が False で `not on origin/main` の理由が付く。

- [ ] **Step 2: テストを実行して失敗を確認する**

Run: `uv run --with pytest pytest tests/test_solo_publish.py -q`
Expected: 追加テストが失敗する。

- [ ] **Step 3: 実装する**

`_sync_working_tree`: `merge-base --is-ancestor HEAD base` が失敗したとき `unmerged_commits(cfg, base, "HEAD")` が空なら equivalent とみなし、変更の undo 後に `git reset --keep base`。空でなければ従来の `(False, reason)`。

- [ ] **Step 4: テストを実行して成功を確認する**

Run: `uv run --with pytest pytest tests/test_solo_publish.py -q`
Expected: PASS。

### Task 3: `create_pr` と `_find_branch`

**Files:**
- Modify: `shared/flow/solo_branch.py`
- Modify: `shared/flow/solo_loop.py`
- Test: `tests/test_solo_branch.py`, `tests/test_solo_loop.py`

**Interfaces:**
- Consumes: `solo_publish.unmerged_commits`。
- Produces: `create_pr` が `unmerged_commits(cfg, base, "HEAD")` 空なら `no commits beyond` で拒否。`_find_branch` は `unmerged_commits(cfg, base, ref)` が空でないブランチだけを返す。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_solo_branch.py`:
- squash merge 済みの残骸ブランチで `create_pr` が `no commits` で拒否され、`gh pr create` を呼ばない。
- 未マージのコミットがあるブランチでは従来どおり PR を作る（既存テストが通る）。

`tests/test_solo_loop.py`:
- `_find_branch`（または `fail_item`）が squash merge 済みの古い `solo/<ID>` ブランチを拾わない。
- 未マージのコミットがあるブランチは従来どおり拾う。

- [ ] **Step 2: テストを実行して失敗を確認する**

Run: `uv run --with pytest pytest tests/test_solo_branch.py tests/test_solo_loop.py -q`
Expected: 追加テストが失敗する。

- [ ] **Step 3: 実装する**

`create_pr`: `rev-list --count origin/{default}..HEAD` の判定を `solo_publish.unmerged_commits(cfg, f"origin/{default}", "HEAD")` が空かどうかに置き換える。
`_find_branch`: `rev-list --count origin/{default}..{ref}` の判定を `solo_publish.unmerged_commits(cfg, f"origin/{default}", ref)` が空でないことに置き換える。

- [ ] **Step 4: テストを実行して成功を確認する**

Run: `uv run --with pytest pytest tests/test_solo_branch.py tests/test_solo_loop.py -q`
Expected: PASS。

### Task 4: 全体確認

- [ ] **Step 1: 3 コマンドを実行する**

Run: `deskil solo run build`（未設定ならスキップ）、`deskil solo run test`、`deskil solo run lint`
Expected: build はスキップまたは成功、test と lint は exit 0。
