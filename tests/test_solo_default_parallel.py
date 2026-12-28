"""`[project] default_parallel`: the `parallel` mark of a new item."""

import pytest
import solo
import solo_config as sc


def project(tmp_path, monkeypatch, config):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(config, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "docs" / "backlog" / "B-001.md"


def test_new_marks_the_item_when_default_parallel_is_true(tmp_path, monkeypatch):
    path = project(tmp_path, monkeypatch, "[project]\ndefault_parallel = true\n")
    assert solo.main(["new", "--title", "x"]) == 0
    assert "parallel = true" in path.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("config", ["", "[project]\ndefault_parallel = false\n"])
def test_new_writes_no_parallel_line_by_default(tmp_path, monkeypatch, config):
    path = project(tmp_path, monkeypatch, config)
    assert solo.main(["new", "--title", "x"]) == 0
    assert "parallel" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("value", ['"true"', "1", "[true]"])
def test_a_non_boolean_default_parallel_is_a_config_error(tmp_path, monkeypatch, value):
    path = project(tmp_path, monkeypatch, f"[project]\ndefault_parallel = {value}\n")
    with pytest.raises(sc.SoloError, match="project.default_parallel"):
        sc.load_config(tmp_path)
    assert solo.main(["new", "--title", "x"]) == 1
    assert not path.exists()
