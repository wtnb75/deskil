import json
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "plugins" / "deskil"
SKILLS = ["flow-author", "flow-review", "flow-convert", "flow-export", "flow-optimize"]
INSTALL = "uv tool install git+https://github.com/wtnb75/deskil"


def frontmatter(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---", f"{path} has no frontmatter"
    end = lines.index("---", 1)
    return dict(line.split(": ", 1) for line in lines[1:end])


def test_marketplace_lists_deskil():
    market = json.loads(
        (ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )
    entry = next(p for p in market["plugins"] if p["name"] == "deskil")
    assert entry["source"] == "./plugins/deskil"


def test_plugin_json_names_deskil():
    data = json.loads(
        (CORE / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert data["name"] == "deskil" and data["license"]
    # version is omitted on purpose: the commit SHA is used as the version
    assert "version" not in data


def test_no_bundled_engine():
    link = CORE / "scripts" / "flow.py"
    assert not link.exists() and not link.is_symlink()


@pytest.mark.parametrize("skill", SKILLS)
def test_skill_frontmatter(skill):
    fm = frontmatter(CORE / "skills" / skill / "SKILL.md")
    assert fm["name"] == skill
    assert fm["description"]
    assert fm["allowed-tools"] == "Bash(deskil --version), Bash(deskil flow:*)"


@pytest.mark.parametrize("skill", SKILLS)
def test_skills_check_the_install_first(skill):
    text = (CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    body = text.split("\n---\n", 1)[1]  # the frontmatter's description is prose
    assert "deskil --version" in body and INSTALL in body
    # the check comes before the first command of the skill
    assert body.index("deskil --version") < body.index("deskil flow ")


def test_no_engine_path_left():
    for path in CORE.rglob("*"):
        if path.suffix in (".md", ".toml"):
            assert "scripts/flow.py" not in path.read_text(encoding="utf-8"), path


def test_author_skill_covers_the_authoring_commands():
    text = (CORE / "skills" / "flow-author" / "SKILL.md").read_text(encoding="utf-8")
    for needle in (
        "deskil flow lint",
        "deskil flow dry-run",
        "deskil flow rename",
        "{ file =",
    ):
        assert needle in text


def test_author_wire_up_recommends_the_command_not_a_symlink():
    text = (CORE / "skills" / "flow-author" / "SKILL.md").read_text(encoding="utf-8")
    wire = text.split("## 5.", 1)[1]
    assert "Bash(deskil flow:*)" in wire and "Bash(deskil --version)" in wire
    assert "deskil --version`" in wire
    assert "symlink" not in wire


@pytest.mark.parametrize("skill", ["flow-convert", "flow-export"])
def test_flow_driven_skill_runs_its_definition(skill):
    text = (CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "deskil flow start <base directory>/flow.toml" in text
    assert "`Base directory for this skill:`" in text
    assert "Flow complete." in text
    assert (CORE / "skills" / skill / "flow.toml").is_file()


def test_convert_skill_covers_split_rule_and_verification():
    text = (CORE / "skills" / "flow-convert" / "flow.toml").read_text(encoding="utf-8")
    for needle in (
        "deskil flow lint",
        "deskil flow dry-run",
        "flow-author",
        "correspondence table",
    ):
        assert needle in text


def test_convert_assesses_suitability_before_reading():
    text = (CORE / "skills" / "flow-convert" / "flow.toml").read_text(encoding="utf-8")
    assert text.split("\n", 2)[1] == 'start = "assess"'
    assess = text.split("[states.assess]", 1)[1].split("[states.read]", 1)[0]
    assert 'goto = "read"' in assess
    assert 'goto = "report_unsuitable"' in assess


def test_convert_wire_up_recommends_the_command_not_a_symlink():
    text = (CORE / "skills" / "flow-convert" / "flow.toml").read_text(encoding="utf-8")
    wire = text.split("[states.rewrite]", 1)[1].split("[states.report]", 1)[0]
    assert "Bash(deskil flow:*)" in wire and "Bash(deskil --version)" in wire
    assert "deskil --version`" in wire
    assert "symlink" not in wire


def test_review_skill_covers_review_and_debug_commands():
    text = (CORE / "skills" / "flow-review" / "SKILL.md").read_text(encoding="utf-8")
    for needle in (
        "deskil flow lint",
        "deskil flow dry-run",
        "--results",
        "deskil flow status",
    ):
        assert needle in text


def test_optimize_skill_reads_usage_and_hands_edits_to_the_author():
    text = (CORE / "skills" / "flow-optimize" / "SKILL.md").read_text(encoding="utf-8")
    for needle in (
        "deskil flow usage",
        "--json",
        "deskil flow graph",
        "--usage",
        "deskil flow lint",
        "max_visits",
        "sub_total",
        "flow-author",
    ):
        assert needle in text
    # the skill only proposes changes; it never edits the definition itself
    assert "Do not edit" in text


def test_export_skill_covers_export_report_and_round_trip():
    text = (CORE / "skills" / "flow-export" / "flow.toml").read_text(encoding="utf-8")
    for needle in (
        "deskil flow export",
        "deskil flow lint",
        "deskil flow graph",
        "deskil flow dry-run",
        "dropped information",
        "max_visits",
        "delegate",
        "--lang",
    ):
        assert needle in text


def test_export_removes_the_deskil_entry_and_keeps_no_symlink_step():
    text = (CORE / "skills" / "flow-export" / "flow.toml").read_text(encoding="utf-8")
    write = text.split("[states.write_skill]", 1)[1].split("[states.report_lost]", 1)[0]
    assert "Bash(deskil flow:*)" in write and "allowed-tools" in write
    assert "symlink" not in write


GUIDE = "<base directory>/../flow-author/writing.md"
AUTHOR_GUIDE = "<base directory>/writing.md"


@pytest.mark.parametrize("skill", ["flow-author", "flow-convert", "flow-review"])
def test_skills_read_the_writing_guide(skill):
    assert (CORE / "skills" / "flow-author" / "writing.md").is_file()
    text = (CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert (AUTHOR_GUIDE if skill == "flow-author" else GUIDE) in text
    assert "`Base directory for this skill:`" in text


def test_writing_guide_asks_for_concrete_conditions():
    text = (CORE / "skills" / "flow-author" / "writing.md").read_text(encoding="utf-8")
    assert "which input it uses" in text
    assert "what must be true for the step to be done" in text
    assert "The linter output looks fine" in text
    assert "`ruff check` exited with 0" in text


def test_author_keeps_key_details_in_the_reference():
    base = CORE / "skills" / "flow-author"
    skill = (base / "SKILL.md").read_text(encoding="utf-8")
    ref = (base / "reference.md").read_text(encoding="utf-8")
    assert "<base directory>/reference.md" in skill
    for needle in (
        "delegate",
        "gate",
        "--approval",
        "timeout",
        "output_lines",
        "${DEF_DIR}",
        "--ref",
        "exits",
        "--allow-end",
    ):
        assert needle in ref
    assert "exactly as written" not in skill


def test_convert_follows_the_writing_guide_without_duplicates():
    base = CORE / "skills" / "flow-convert"
    raw = (base / "flow.toml").read_text(encoding="utf-8")
    flow = tomllib.loads(raw)
    for state in ("write", "rewrite"):
        prompt = flow["states"][state]["prompt"]
        assert "writing guide (`flow-author/writing.md`)" in prompt
        assert "named in SKILL.md" not in prompt
    assert "only restructure" not in raw
    skill = (base / "SKILL.md").read_text(encoding="utf-8")
    assert "## Which skills suit a flow" not in skill
    assert "## What moves and what stays" not in skill


def test_review_checks_prose_and_lists_runs_one_way():
    text = (CORE / "skills" / "flow-review" / "SKILL.md").read_text(encoding="utf-8")
    assert ".flow/runs" not in text and "deskil flow runs" in text
    review = text.split("## Review a definition", 1)[1].split("## Debug a run", 1)[0]
    assert "writing guide" in review and "SKILL.md" in review


@pytest.mark.parametrize("skill", ["flow-review", "flow-optimize"])
def test_placeholder_commands_are_not_called_exact(skill):
    text = (CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "exactly" not in text.split("## ", 1)[0]


def test_export_explains_only_what_was_dropped():
    flow = tomllib.loads(
        (CORE / "skills" / "flow-export" / "flow.toml").read_text(encoding="utf-8")
    )
    assert "For each item in it" in flow["states"]["report_lost"]["prompt"]


def test_generated_skills_name_the_flow_file_by_the_base_directory():
    # Not every agent expands variables, so generated skills anchor the path on the
    # base directory line that the agent adds when it loads a skill.
    base = CORE / "skills"
    ref = (base / "flow-author" / "reference.md").read_text(encoding="utf-8")
    assert "<base directory>/flow.toml" in ref
    assert "`Base directory for this skill:`" in ref
    assert "${CLAUDE_" not in ref
    flow = tomllib.loads(
        (base / "flow-convert" / "flow.toml").read_text(encoding="utf-8")
    )
    rewrite = flow["states"]["rewrite"]["prompt"]
    assert '"wire up" in `flow-author/reference.md`' in rewrite
    assert "CLAUDE_" not in rewrite
    author = (base / "flow-author" / "SKILL.md").read_text(encoding="utf-8")
    assert '"wire up" in the reference' in author.split("## 5.", 1)[1]


def test_convert_tells_the_converter_to_read_the_author_files():
    text = (CORE / "skills" / "flow-convert" / "SKILL.md").read_text(encoding="utf-8")
    intro = text.split("Run this skill", 1)[0]
    assert "Before writing anything, read these files" in intro
    for name in ("SKILL.md", "reference.md", "writing.md"):
        assert "<base directory>/../flow-author/" + name in intro


def test_review_walks_paths_with_placeholder_labels():
    text = (CORE / "skills" / "flow-review" / "SKILL.md").read_text(encoding="utf-8")
    assert "--results <label>,<label>,..." in text
    assert "fail,fail,fail" not in text
