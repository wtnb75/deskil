# B-117 実装計画: publish の追従と loop の終わりの detach

項目: `docs/backlog/B-117.md`（決定と受け入れ条件はそちら）。

## 変更するファイル

1. `shared/flow/solo_publish.py`
   - `_sync_working_tree` を、デフォルトブランチ限定でなく、「HEAD が `origin/<デフォルト>` の祖先」を条件にする。
   - 順序: `fetch` → 祖先の確認 → （祖先なら）公開した変更を戻す → `merge --ff-only`。祖先でないときは、何も戻さず、理由を返す。
   - 戻り値を `(synced: bool, reason: str)` にし、`PublishResult` に `sync_note: str` を足す。
2. `shared/flow/solo.py`
   - `cmd_publish`: 追従しなかったとき、`note: your working tree still shows the published changes (<reason>)` と理由を出す。
   - `loop finish` のサブパーサと、`cmd_loop` の分岐を足す（`--run` は取らない）。
3. `shared/flow/solo_loop.py`
   - `finish(cfg) -> str` を足す。作業ツリーがきれい（`solo_branch.status_lines` が `clean`）で、現在のブランチが `solo/B-NNN[-N]` のとき、`fetch` して `git switch --detach origin/<デフォルト>` する。それ以外は、何も変えず理由を返す（終了コードは 0）。
4. `plugins/solo/skills/loop/flow.toml`
   - 状態 `finish`（`deskil solo loop finish` を実行し、出力をレポートに添える）を足し、`wiki_check` の `no` と `update_wiki` の行き先を `finish` にする。`finish` の次は `report`。
5. `README.md`: `publish` の追従の条件と `loop finish` を 1、2 行で説明する。

## テスト（先に書く）

- `tests/test_solo_publish.py`: デフォルト以外のブランチ（祖先）で publish → 追従し、続けて publish しても衝突しない / 祖先でないとき（未マージのコミット）→ 追従せず理由が出る。
- `tests/test_solo_loop.py`（なければ既存の loop のテストファイル）: `finish` が、きれいな `solo/<ID>` で detach し、worktree でデフォルトを別のチェックアウトが使っていても通る / 変更があるとき、`solo/<ID>` でないときは何も変えず理由を出す。
- `tests/test_solo_skills.py`: loop の経路に `finish` が入る（`... "no", "finish", "report"`）。`deskil flow lint` が通る。

## 手順

1. 失敗するテストを書く → 実装 → 通す、を (1) publish、(2) finish、(3) flow、(4) README の順に行う。
2. `deskil solo run test` と `deskil solo run lint`。
3. 受け入れ条件を `deskil solo check B-117 <n>` で付ける。

## 範囲外

- `impl` を単独で実行したときの振る舞い（B-064）は変えない。
- マージ済みの項目ブランチは消さない。
