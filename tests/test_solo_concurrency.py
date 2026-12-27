"""Commands that rewrite a backlog item must not lose each other's changes."""

import subprocess
import threading

import pytest
import solo
import solo_items as si

ITEM = """+++
title = "CSV"
status = "ready"
priority = "P2"
created = 2026-12-08
+++

## Acceptance
- [ ] first
- [ ] second
- [ ] third
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    d.mkdir(parents=True)
    (d / "B-001.md").write_text(ITEM, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return d / "B-001.md"


def run_together(monkeypatch, *commands):
    """Run the commands in threads that each wait, after reading, for the others to have read.

    Without a lock all of them read the same text and the last writer wins. With a lock the
    others cannot read, so the barrier times out and the commands run one after another.
    """
    barrier = threading.Barrier(len(commands))
    real = si.load_items

    def load_items(*args, **kwargs):
        items = real(*args, **kwargs)
        try:
            barrier.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass
        return items

    monkeypatch.setattr(si, "load_items", load_items)
    codes = []
    threads = [
        threading.Thread(target=lambda c=c: codes.append(solo.main(c)))
        for c in commands
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [0] * len(commands)


def test_concurrent_checks_keep_every_mark(project, monkeypatch):
    run_together(monkeypatch, *(["check", "B-001", str(n)] for n in (1, 2, 3)))
    assert project.read_text(encoding="utf-8").count("- [x]") == 3


def test_concurrent_set_and_check_keep_both_changes(project, monkeypatch):
    run_together(
        monkeypatch, ["set", "B-001", "priority", "P1"], ["check", "B-001", "1"]
    )
    text = project.read_text(encoding="utf-8")
    assert 'priority = "P1"' in text and "- [x] first" in text


def test_check_takes_several_numbers(project, capsys):
    assert solo.main(["check", "B-001", "1", "3"]) == 0
    text = project.read_text(encoding="utf-8")
    assert "- [x] first" in text and "- [ ] second" in text and "- [x] third" in text
    assert capsys.readouterr().out == "B-001: criterion 1, 3 checked\n"


def test_check_with_one_bad_number_changes_nothing(project):
    before = project.read_bytes()
    assert solo.main(["check", "B-001", "1", "9"]) == 1
    assert project.read_bytes() == before
