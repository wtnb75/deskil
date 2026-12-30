# B-258: ワーカーに独立レビューの skip を記録させない（指示による禁止）

項目: `docs/backlog/B-258.md`。強制はしない（コード、フック、`server/index.mjs`、`loop` の flow は変えない）。

1. `tests/test_solo_skills.py` に先にテストを足し、失敗を確かめる。
   - 3 つのワーカー定義の `Rules:` に `deskil solo review-signals`（`-C` の有無を問わない）の禁止がある。
   - 3 つのワーカー定義の `Rules:` に `deskil solo loop` の禁止がある。
   - `loop` の `review_check` は、親が `review-signals --run` を実行する指示のまま。
2. `plugins/solo/agents/` の `impl-worker.md`、`fix-worker.md`、`wiki-worker.md` に禁止を書く。`wiki-worker` は、ループの step の `next`（`deskil flow next`）は今までどおり 1 回実行する。
3. `docs/attack-surface.md` に、Claude Code のワーカーへの制限は指示だけで強制されないことを書く。
