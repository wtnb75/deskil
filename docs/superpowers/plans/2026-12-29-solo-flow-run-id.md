# B-249: loop の record id を LLM に持ち回らせない

## 変更

1. `shared/flow/flow.py`: `render_step` が、手順の文面(`prompt`、`notes`、`when`)の `{{run.id}}` を flow run の id に置き換える。引数の値に書かれた `{{run.id}}` は展開しないよう、引数より先に置き換える。`run` の argv は展開しない。`export` は置き換えられないことを dropped に出す。
2. `shared/flow/solo_loop.py`: `LoopRun.flow_run` を追加する。`load_run` は record id の一致を先に見て、なければ `flow_run` が一致する記録を返す。どちらもなければエラー(最新の記録は使わない)。`_worktree_path` は解決後の record id でパスを作る。`start_run` は使用済みの flow run id を拒否する。
3. `shared/flow/solo.py`: `loop start --flow-run <id>`。`review-signals` は `--run ""` もエラーにする。
4. `plugins/solo/skills/loop/flow.toml` / `SKILL.md`: `--run {{run.id}}` を使い、record id を覚える指示を消す。古い deskil は `--flow-run` を拒否するので、その場合の案内を書く。
5. 設計書 2 件と `flow-author/reference.md` を更新する。

## テスト

`tests/test_flow_run_id.py` に、受け入れ条件ごとのテストを置く(新しい無関係の記録がある状態で flow run id を使う)。`tests/test_solo_skills.py` の `<record id>` を前提にした検査は新しい形に直す。
