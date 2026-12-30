"""Locating and validating .solo/config.toml."""

from pathlib import Path

import pytest
import solo_config as sc


def write_config(root: Path, text: str) -> None:
    (root / ".solo").mkdir(exist_ok=True)
    (root / ".solo" / "config.toml").write_text(text, encoding="utf-8")


def test_find_root_walks_up(tmp_path):
    write_config(tmp_path, "")
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    assert sc.find_root(sub) == tmp_path


def test_find_root_missing_message(tmp_path):
    with pytest.raises(sc.SoloError, match="not initialized"):
        sc.find_root(tmp_path)


def test_config_defaults(tmp_path):
    write_config(tmp_path, "")
    cfg = sc.load_config(tmp_path)
    assert cfg.id_prefix == "B"
    assert cfg.backlog_dir == tmp_path / "docs/backlog"
    assert cfg.language == "ja"
    assert cfg.commands == {}
    assert cfg.image is None and cfg.prefix is None
    assert cfg.loop["max_items"] == 10


def test_config_commands_both_forms(tmp_path):
    write_config(
        tmp_path,
        '[env]\nimage = "golang:1.25"\n[commands]\nbuild = "go build ./..."\n'
        'lint = { run = "golangci-lint run", image = "golangci/golangci-lint:v2" }\n',
    )
    cfg = sc.load_config(tmp_path)
    assert cfg.image == "golang:1.25"
    assert cfg.commands["build"] == sc.Command("go build ./...", None)
    assert cfg.commands["lint"] == sc.Command(
        "golangci-lint run", "golangci/golangci-lint:v2"
    )


def test_image_and_prefix_together_is_an_error(tmp_path):
    write_config(tmp_path, '[env]\nimage = "x"\nprefix = ["docker", "run"]\n')
    assert any("image" in p for p in sc.config_problems(tmp_path))
    with pytest.raises(sc.SoloError):
        sc.load_config(tmp_path)


@pytest.mark.parametrize(
    "text",
    [
        "[nope]\nx = 1\n",
        '[project]\nid_prefix = "b1"\n',
        "[commands]\nbuild = 3\n",
        "[loop]\nmax_items = 'ten'\n",
        "[project\n",
    ],
)
def test_bad_config_is_reported(tmp_path, text):
    write_config(tmp_path, text)
    assert sc.config_problems(tmp_path)


def test_sensitive_paths_default_is_empty(tmp_path):
    write_config(tmp_path, "")
    assert sc.load_config(tmp_path).sensitive_paths == []


def test_sensitive_paths_are_read(tmp_path):
    write_config(tmp_path, '[security]\nsensitive_paths = ["a/", "b/*.py"]\n')
    assert sc.load_config(tmp_path).sensitive_paths == ["a/", "b/*.py"]


def test_loop_merge_defaults_to_auto_and_accepts_never(tmp_path):
    write_config(tmp_path, "")
    assert sc.load_config(tmp_path).loop["merge"] == "auto"
    write_config(tmp_path, '[loop]\nmerge = "never"\n')
    assert sc.config_problems(tmp_path) == []
    assert sc.load_config(tmp_path).loop["merge"] == "never"


@pytest.mark.parametrize("value", ['"always"', '"Never"', "true", "1"])
def test_loop_merge_rejects_other_values(tmp_path, value):
    write_config(tmp_path, f"[loop]\nmerge = {value}\n")
    assert any("loop.merge" in p for p in sc.config_problems(tmp_path))


def test_sensitive_paths_must_be_a_list_of_strings(tmp_path):
    write_config(tmp_path, "[security]\nsensitive_paths = [1]\n")
    assert any("sensitive_paths" in p for p in sc.config_problems(tmp_path))


def test_protected_paths_default_is_empty(tmp_path):
    write_config(tmp_path, "")
    assert sc.load_config(tmp_path).protected_paths == []


def test_protected_paths_are_read(tmp_path):
    write_config(tmp_path, '[security]\nprotected_paths = ["Taskfile.yml", "ci/"]\n')
    assert sc.config_problems(tmp_path) == []
    assert sc.load_config(tmp_path).protected_paths == ["Taskfile.yml", "ci/"]


def test_protected_paths_reject_globs(tmp_path):
    write_config(
        tmp_path, '[security]\nprotected_paths = ["plugins/*/hooks/", "ci/"]\n'
    )
    found = sc.config_problems(tmp_path)
    assert len(found) == 1
    assert "'plugins/*/hooks/' is a path prefix" in found[0]
    with pytest.raises(sc.SoloError):
        sc.load_config(tmp_path)


@pytest.mark.parametrize("value", ["[1]", '"Taskfile.yml"', '["a", 1]'])
def test_protected_paths_must_be_a_list_of_strings(tmp_path, value):
    write_config(tmp_path, f"[security]\nprotected_paths = {value}\n")
    assert any(
        "security.protected_paths must be a list of strings" in p
        for p in sc.config_problems(tmp_path)
    )


@pytest.mark.parametrize("method", ["squash", "merge", "rebase"])
def test_merge_method_accepts_the_three_methods(tmp_path, method):
    write_config(tmp_path, f'[loop]\nmerge_method = "{method}"\n')
    assert sc.load_config(tmp_path).loop["merge_method"] == method


@pytest.mark.parametrize("method", ["admin", "sqash", "Squash", ""])
def test_merge_method_rejects_other_values(tmp_path, method):
    write_config(tmp_path, f'[loop]\nmerge_method = "{method}"\n')
    with pytest.raises(sc.SoloError, match="loop.merge_method must be one of"):
        sc.load_config(tmp_path)


@pytest.mark.parametrize(
    "value", ["/tmp/backlog", "../backlog", "docs/../../backlog", "C:/backlog", ""]
)
def test_backlog_dir_outside_the_project_is_an_error(tmp_path, value):
    write_config(tmp_path, f'[project]\nbacklog_dir = "{value}"\n')
    with pytest.raises(sc.SoloError, match="project.backlog_dir"):
        sc.load_config(tmp_path)


def test_backlog_dir_inside_the_project_is_accepted(tmp_path):
    write_config(tmp_path, '[project]\nbacklog_dir = "./work/items"\n')
    assert sc.load_config(tmp_path).backlog_dir == tmp_path / "work/items"


def test_allow_merge_override_is_off_by_default_and_a_boolean(tmp_path):
    write_config(tmp_path, "")
    assert sc.load_config(tmp_path).loop["allow_merge_override"] is False
    write_config(tmp_path, "[loop]\nallow_merge_override = true\n")
    assert sc.config_problems(tmp_path) == []
    assert sc.load_config(tmp_path).loop["allow_merge_override"] is True


@pytest.mark.parametrize("value", ['"true"', "1", "[]"])
def test_allow_merge_override_of_another_type_is_a_problem(tmp_path, value):
    write_config(tmp_path, f"[loop]\nallow_merge_override = {value}\n")
    assert any("loop.allow_merge_override" in p for p in sc.config_problems(tmp_path))
