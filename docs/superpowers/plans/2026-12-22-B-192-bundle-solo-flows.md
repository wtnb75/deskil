# B-192: solo の flow 定義を deskil に同梱する

## 方針

- `pyproject.toml` の `package-dir` で `plugins/solo` を `deskil_solo_plugin` パッケージに対応付け、`package-data` で次だけを wheel に入れる。複製したファイルは commit しない。
  - `.claude-plugin/plugin.json`
  - `skills/*/flow.toml`
  - `skills/*/prompts/*.md`
- `shared/flow/solo_skills.py` の `find_skills_dir` は、今の候補の最後に、モジュールと同じ場所の `deskil_solo_plugin` を足す。
- `plugins/feature-a` と `feature-b` の `hello` は、`<base directory>/../../scripts/common.sh` を指す。`allowed-tools` は狭く書けないので外し、実行時に許可を求める。
- `README.md` と `docs/opencode.md` を合わせて直す。

## テスト

- 単体: ほかに候補がないときは同梱の定義を使う。env、プロジェクト、キャッシュのプラグインがあればそちらを使う。
- wheel: `uv build` した wheel を別の環境に入れ、`deskil solo lint` が存在しないスキル名と状態名を報告する。wheel の中身は `plugins/solo/skills` の定義と参照ファイルを漏れなく含む。
- `hello` が指す `common.sh` が存在し、`CLAUDE_PLUGIN_ROOT` がない。
