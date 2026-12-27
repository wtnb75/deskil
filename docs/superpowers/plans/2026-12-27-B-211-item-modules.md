# B-211: 項目に `modules` を付ける手順と「各モジュール 1 件ずつ」の実装計画

仕様は `docs/backlog/B-211.md` の「判断」と「Acceptance」。テストを先に書いて失敗を見てから実装する。

1. `shared/flow/solo_items.py`: `SETTABLE_KEYS` に `modules` を足し、TOML の配列として書く。空なら行を消す `set_modules` を足す。
2. `shared/flow/solo.py` の `cmd_set`: カンマ区切りの名前を受け、`[modules.<name>]` にない名前は拒否して何も書かない。空の値で `modules` を消す。`set` の help を更新する。
3. `plugins/solo/skills/idea/flow.toml` の `write`: 対象が明らかな項目に `deskil solo set <ID> modules` を付ける。分からなければ付けない。
4. `plugins/solo/skills/refine/flow.toml` の `write_ready`: 調べた変更先で `modules` を付け直し、そのあと `parallel` を判断する。
5. 同じ flow の `pick`: 「各モジュール 1 件ずつ」の選び方を書く。`list` はモジュールを出さないので、`list --module <名前>` で調べる。何も選べないときは `none`（`report_none` も合わせる）。
6. 設計書 `docs/superpowers/specs/2026-12-08-solo-design.md`: `modules` を付けるスキルと方法を書く。

テストは `tests/test_solo_write.py`（CLI）と `tests/test_solo_skills.py`（flow の指示）に足す。
