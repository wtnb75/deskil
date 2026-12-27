"""`solo lint`: item and config checks."""

import subprocess
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_items as si
import solo_lint

GOOD = """+++
title = "CSV"
status = "ready"
priority = "P2"
created = 2026-12-08
+++

## Acceptance
- [ ] it works
"""


def project(tmp_path, files: dict[str, str], config: str = ""):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(config, encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    d.mkdir(parents=True)
    for name, text in files.items():
        p = d / name
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(text.encode())
    return tmp_path


def run_lint(root) -> list[str]:
    cfg = sc.load_config(root)
    return solo_lint.lint(root, cfg, si.load_items(cfg.backlog_dir, cfg.id_prefix))


def one(tmp_path, text: str, name="B-001.md", extra=None) -> list[str]:
    return run_lint(project(tmp_path, {name: text, **(extra or {})}))


def test_clean_backlog(tmp_path):
    assert one(tmp_path, GOOD) == []


def test_missing_priority_on_ready(tmp_path):
    out = one(tmp_path, GOOD.replace('priority = "P2"\n', ""))
    assert len(out) == 1 and "priority is required" in out[0]
    assert out[0].startswith("docs/backlog/B-001.md:")


def test_closed_on_todo(tmp_path):
    out = one(
        tmp_path,
        GOOD.replace('"ready"', '"todo"').replace(
            "+++\n\n", "closed = 2026-12-09\n+++\n\n", 1
        ),
    )
    assert len(out) == 1 and "closed" in out[0] and ":6:" in out[0]


def test_done_without_closed(tmp_path):
    out = one(tmp_path, GOOD.replace('"ready"', '"done"'))
    assert len(out) == 1 and "closed is required" in out[0]


def test_unknown_status(tmp_path):
    out = one(tmp_path, GOOD.replace('"ready"', '"wip"'))
    assert any("status" in m and ":3:" in m for m in out)


def test_filename_mismatch(tmp_path):
    out = one(tmp_path, GOOD, name="B-1.md")
    assert len(out) == 1 and "B-NNN.md" in out[0]
    assert out[0].startswith("docs/backlog/B-1.md: ")


def test_dangling_dependency(tmp_path):
    out = one(tmp_path, GOOD.replace("+++\n\n", 'depends = ["B-009"]\n+++\n\n', 1))
    assert len(out) == 1 and "B-009" in out[0] and "does not exist" in out[0]


def test_self_dependency(tmp_path):
    out = one(tmp_path, GOOD.replace("+++\n\n", 'depends = ["B-001"]\n+++\n\n', 1))
    assert any("itself" in m for m in out)


def test_dependency_cycle_names_all_members(tmp_path):
    def dep(to):
        return GOOD.replace("+++\n\n", f'depends = ["{to}"]\n+++\n\n', 1)

    out = one(
        tmp_path,
        dep("B-002"),
        extra={"B-002.md": dep("B-003"), "B-003.md": dep("B-001")},
    )
    cycle = [m for m in out if "cycle" in m]
    assert len(cycle) == 1
    assert all(i in cycle[0] for i in ("B-001", "B-002", "B-003"))


def test_ready_without_acceptance_checkbox(tmp_path):
    out = one(tmp_path, GOOD.replace("- [ ] it works", "nothing"))
    assert len(out) == 1 and "Acceptance" in out[0]


def test_acceptance_heading_variant_is_reported(tmp_path):
    out = one(tmp_path, GOOD.replace("## Acceptance", "## 受け入れ条件"))
    assert any("## Acceptance" in m for m in out)


def test_front_matter_problem_is_reported_with_line(tmp_path):
    out = one(tmp_path, GOOD.replace('status = "ready"', "status = ready"))
    assert any(":3:" in m for m in out)


def test_config_problem_is_reported(tmp_path):
    root = project(tmp_path, {"B-001.md": GOOD}, config="[nope]\nx = 1\n")
    out = solo_lint.config_lint(root)
    assert len(out) == 1 and out[0].startswith(".solo/config.toml: ")


def test_invalid_security_pattern_regex_is_a_lint_error(tmp_path):
    root = project(
        tmp_path, {"B-001.md": GOOD}, config='[security.patterns.go]\nstrong = ["("]\n'
    )
    out = solo_lint.config_lint(root)
    assert len(out) == 1 and "invalid regex" in out[0]


def test_crlf_item_has_no_false_positive(tmp_path):
    assert one(tmp_path, GOOD.replace("\n", "\r\n")) == []


def test_rejected_directory_is_not_linted(tmp_path):
    assert one(tmp_path, GOOD, extra={"rejected/B-001.md": "garbage"}) == []


def test_cli_exit_codes(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, {"B-001.md": GOOD})
    monkeypatch.chdir(root)
    assert solo.main(["lint"]) == 0
    assert capsys.readouterr().out == ""
    (root / "docs/backlog/B-001.md").write_text(
        GOOD.replace('"ready"', '"wip"'), encoding="utf-8"
    )
    assert solo.main(["lint"]) == 1
    assert "docs/backlog/B-001.md:3:" in capsys.readouterr().out


def test_this_repositorys_own_backlog_is_clean():
    root = Path(__file__).resolve().parent.parent
    assert (root / ".solo" / "config.toml").is_file()
    cfg = sc.load_config(root)
    items = si.load_items(cfg.backlog_dir, cfg.id_prefix)
    assert items and solo_lint.lint(root, cfg, items) == []


def track(root, *files: str) -> None:
    """Create the files (with a parent directory) and add them to a fresh git repository."""
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for f in files:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text("", encoding="utf-8")
    subprocess.run(["git", "add", "-A", "--", *files], cwd=root, check=True)


def test_glob_that_matches_nothing_is_warned(tmp_path):
    root = project(
        tmp_path,
        {"B-001.md": GOOD},
        config='[security]\nsensitive_paths = ["src/", "nope/*.py"]\n',
    )
    track(root, "src/a.py")
    out = run_lint(root)
    assert len(out) == 1
    assert out[0].startswith(".solo/config.toml: ") and "nope/*.py" in out[0]


def test_existing_paths_give_no_warning(tmp_path):
    root = project(
        tmp_path,
        {"B-001.md": GOOD},
        config='[security]\nsensitive_paths = ["src/", "tools/*.py", "a/*/hooks/"]\n',
    )
    track(root, "src/a.py", "tools/x.py", "a/p/hooks/h.ts")
    assert run_lint(root) == []


def test_lint_uses_matches_glob_not_pathlib_glob(tmp_path):
    # `*` crosses `/` in matches_glob, so `a/*.ts` hits `a/b/c.ts`; root.glob does not.
    root = project(
        tmp_path,
        {"B-001.md": GOOD},
        config='[security]\nsensitive_paths = ["a/*.ts"]\n',
    )
    track(root, "a/b/c.ts")
    assert not list(root.glob("a/*.ts"))
    assert run_lint(root) == []


def test_untracked_file_does_not_satisfy_a_glob(tmp_path):
    root = project(
        tmp_path,
        {"B-001.md": GOOD},
        config='[security]\nsensitive_paths = ["src/"]\n',
    )
    track(root, "other.txt")
    (root / "src").mkdir()
    (root / "src" / "new.py").write_text("", encoding="utf-8")
    out = run_lint(root)
    assert len(out) == 1 and "'src/'" in out[0]


def test_bad_glob_is_warned_not_raised(tmp_path):
    root = project(
        tmp_path,
        {"B-001.md": GOOD},
        config='[security]\nsensitive_paths = ["/etc/passwd", ""]\n',
    )
    track(root, "x.txt")
    assert len(run_lint(root)) == 2


def protected_lint(tmp_path, entry: str, tracked=("Taskfile.yml", "ci/scripts/run.sh")):
    root = project(tmp_path, {}, f'[security]\nprotected_paths = ["{entry}"]\n')
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name in tracked:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", *tracked], check=True)
    (root / "untracked.sh").write_text("x\n", encoding="utf-8")
    return run_lint(root)


@pytest.mark.parametrize(
    "entry", ["Taskfle.yml", "untracked.sh", "ci/script/", "./nope"]
)
def test_protected_path_that_matches_no_tracked_file_is_reported(tmp_path, entry):
    assert protected_lint(tmp_path, entry) == [
        (
            ".solo/config.toml: security.protected_paths: no file matches "
            f"{entry.removeprefix('./')!r}"
        )
    ]


@pytest.mark.parametrize(
    "entry",
    [
        "Taskfile.yml",
        "ci",
        "ci/",
        "ci/scripts/",
        "taskfile.YML",
        "CI/Scripts/",
        "./Taskfile.yml",
    ],
)
def test_protected_path_matched_as_merge_matches_is_not_reported(tmp_path, entry):
    assert protected_lint(tmp_path, entry) == []
