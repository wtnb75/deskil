import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    assert lines and lines[0] == "---"
    end = lines.index("---", 1)
    return dict(line.split(": ", 1) for line in lines[1:end] if ": " in line)


def run_plugin():
    script = r"""
import plugin from './server/index.mjs';
const added = [];
const ctx = {
  skill: {
    transform(fn) {
      const draft = { add(item) { added.push(item); } };
      fn(draft);
    }
  }
};
await plugin.setup(ctx);
console.log(JSON.stringify(added));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def expected_skill_files():
    files = []
    for base in ("plugins/deskil/skills", "plugins/solo/skills"):
        for skill_dir in sorted((ROOT / base).iterdir()):
            if not skill_dir.is_dir():
                continue
            name = skill_dir.name
            if name in {"flow-optimize", "loop"}:
                continue
            files.append(skill_dir / "SKILL.md")
    return files


def test_package_exports_server():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert pkg["type"] == "module"
    # The server entry is exported as ./server.
    exports = pkg.get("exports", {})
    assert exports.get("./server") == "./server/index.mjs"
    # Also expose as main/module-friendly default entry.
    assert pkg.get("main") in {"./server/index.mjs", "server/index.mjs"}


def test_plugin_registers_expected_skills():
    added = run_plugin()
    by_name = {item["name"]: item for item in added}

    expected = expected_skill_files()
    assert len(added) == len(expected)
    assert set(by_name) == {p.parent.name for p in expected}
    assert "flow-optimize" not in by_name
    assert "loop" not in by_name

    for skill_md in expected:
        name = skill_md.parent.name
        item = by_name[name]
        fm = frontmatter(skill_md.read_text(encoding="utf-8"))
        assert item["id"] == name
        assert item["name"] == fm["name"]
        assert item["description"] == fm["description"]
        assert Path(item["path"]) == skill_md.resolve()
        assert Path(item["path"]).is_file()
        # content should be the SKILL.md body/content as registered
        assert fm["name"] in item["content"]
