# B-254: publish で調整用でない設定の差異をすべて拒否する

## 方針

B-252 の「保護キーを列挙して拒否する」を、「調整用のキーを列挙して許可し、それ以外の違いは拒否する」に置き換える。

- `shared/flow/solo_publish.py`: `Config` の全フィールドから設定を名前付きで取り出し（`commands`、`loop`、`modules` は項目ごと）、`PUBLISHABLE_SETTINGS` にないものの違いを拒否する。比べる時点（`backlog_dir` は常に、ほかは設定ファイルを運ぶときだけ）、初回の扱い、削除の拒否は変えない。
- 判断にある `project.categories` は、実在するキーの `categories.names` を指すものとする。
- テスト: 設定項目の一覧（`KNOWN_KEYS`、`MODULE_KEYS`、`skills`）から、許可の一覧にないものがすべて拒否されることを確かめる。
- 案内: `README.md`、`init` の flow、`publish` の help、設計書、`docs/attack-surface.md`。
