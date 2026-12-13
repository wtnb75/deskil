"""`solo browse`: pick an item title with fzf, show the item with a Markdown viewer."""

import subprocess

import solo
from test_solo_read import make


class Fake:
    """Replaces shutil.which and subprocess.run in the solo module."""

    def __init__(self, tools, pick=None):
        self.tools = tools
        self.pick = pick
        self.calls = []

    def which(self, name):
        return f"/bin/{name}" if name in self.tools else None

    def run(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if argv[0].endswith("fzf"):
            if self.pick is None:
                return subprocess.CompletedProcess(argv, 130, stdout="")
            return subprocess.CompletedProcess(argv, 0, stdout=self.pick)
        return subprocess.CompletedProcess(argv, 0)


def install(monkeypatch, fake):
    monkeypatch.setattr(solo.shutil, "which", fake.which)
    monkeypatch.setattr(solo.subprocess, "run", fake.run)


def test_browse_passes_the_chosen_item_to_the_viewer(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    fake = Fake({"fzf", "treemd", "less"}, pick="B-003\ttodo\tP3\ta todo\n")
    install(monkeypatch, fake)
    assert solo.main(["browse"]) == 0
    fzf_argv, fzf_kwargs = fake.calls[0]
    assert fzf_argv[0].endswith("fzf")
    assert fake.calls[1][0] == [
        "/bin/treemd",
        str(tmp_path / "docs" / "backlog" / "B-003.md"),
    ]
    # the default list: todo and ready, ordered by priority then id
    assert fzf_kwargs["input"].splitlines() == [
        "B-002\tready\tP1\tfirst ready",
        "B-006\ttodo\tP1\tblocked todo",
        "B-001\tready\tP2\tsecond ready",
        "B-003\ttodo\tP3\ta todo",
    ]


def test_browse_status_narrows_the_list(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    fake = Fake({"fzf", "less"}, pick=None)
    install(monkeypatch, fake)
    assert solo.main(["browse", "--status", "done", "--status", "todo"]) == 0
    assert fake.calls[0][1]["input"].splitlines() == [
        "B-006\ttodo\tP1\tblocked todo",
        "B-003\ttodo\tP3\ta todo",
        "B-004\tdone\t-\tfinished",
    ]
    assert len(fake.calls) == 1  # nothing chosen: no viewer


def test_browse_without_fzf_lists_and_fails(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    fake = Fake({"less"})
    install(monkeypatch, fake)
    assert solo.main(["browse"]) != 0
    captured = capsys.readouterr()
    assert "fzf" in captured.err
    assert captured.out.splitlines() == [
        "B-002\tready\tP1\tfirst ready",
        "B-001\tready\tP2\tsecond ready",
        "B-006\ttodo\tP1\tblocked todo",
        "B-003\ttodo\tP3\ta todo",
    ]
    assert fake.calls == []


def test_browse_viewer_falls_back_to_less(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    fake = Fake({"fzf", "less"}, pick="B-001\tready\tP2\tsecond ready")
    install(monkeypatch, fake)
    assert solo.main(["browse"]) == 0
    assert fake.calls[1][0][0] == "/bin/less"


def test_browse_viewer_falls_back_to_plain_output(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    fake = Fake({"fzf"}, pick="B-001\tready\tP2\tsecond ready")
    install(monkeypatch, fake)
    assert solo.main(["browse"]) == 0
    assert len(fake.calls) == 1
    assert 'title = "second ready"' in capsys.readouterr().out


def test_browse_is_in_help(capsys):
    assert solo.main(["--help"]) == 0
    assert "browse" in capsys.readouterr().out
