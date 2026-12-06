import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PANEL = ROOT / "plugins" / "deskil-panel"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_marketplace_lists_deskil_panel():
    market = load(ROOT / ".claude-plugin" / "marketplace.json")
    entry = next(p for p in market["plugins"] if p["name"] == "deskil-panel")
    assert entry["source"] == "./plugins/deskil-panel"
    assert entry["description"]


def test_plugin_json_names_deskil_panel():
    data = load(PANEL / ".claude-plugin" / "plugin.json")
    assert data["name"] == "deskil-panel" and data["license"] and data["description"]
    # version is omitted on purpose: the commit SHA is used as the version
    assert "version" not in data


def test_hooks_module_exists():
    hooks = PANEL / "hooks"
    modules = load(hooks / "hooks.json")["modules"]
    assert modules and all((hooks / name).is_file() for name in modules)
