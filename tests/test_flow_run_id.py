"""`{{run.id}}` in step texts, and loop records found by the id of the flow run (B-249)."""

import datetime
import re
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_loop as sl
from solo_helpers import git, make_repo
from test_solo_merge import PR_URL, merge_calls, setup

LOOP_FLOW = Path(__file__).parents[1] / "plugins/solo/skills/loop/flow.toml"
NOW = datetime.datetime(2026, 12, 13, 9, 0, 0)
LATER = NOW + datetime.timedelta(hours=1)
FLOW_RUN = "20261213-0900-abc"

DEF = """\
schema = 1
start = "a"

[args.word]
default = ""

[notes]
always = ["note {{run.id}}"]

[states.a]
prompt = "prompt {{run.id}} word={{arg.word}}"

[[states.a.choices]]
label = "go"
when = "when {{run.id}}"
goto = "e"

[states.e]
prompt = "end {{run.id}}"
end = true
"""


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))


def rid_of(out: str) -> str:
    return re.search(r"\(run: ([^)]+)\)", out).group(1)


# --- the flow engine ---


def test_steps_show_the_id_of_the_flow_run(flow, write_def, tmp_path):
    path = write_def(tmp_path, DEF)
    runs = tmp_path / "runs"
    out = flow.start_run(path, runs)
    rid = rid_of(out)
    for text in (f"prompt {rid}", f"- note {rid}", f"when {rid}"):
        assert text in out
    assert "{{run.id}}" not in out
    assert flow.show_step(rid, runs) == out
    assert f"end {rid}" in flow.next_step(rid, "go", runs)


def test_an_argument_value_is_not_expanded(flow, write_def, tmp_path):
    path = write_def(tmp_path, DEF)
    out = flow.start_run(path, tmp_path / "runs", args={"word": "{{run.id}}"})
    assert "word={{run.id}}" in out


def test_lint_and_dry_run_accept_the_run_id(flow, write_def, tmp_path, capsys):
    path = write_def(tmp_path, DEF)
    assert [i for i in flow.lint(path) if i.level == "error"] == []
    assert flow.main(["lint", str(path)]) == 0
    capsys.readouterr()
    assert flow.main(["dry-run", str(path)]) == 0
    assert "prompt dry-run" in capsys.readouterr().out


@pytest.mark.parametrize("lang", ["en", "ja"])
def test_export_says_that_the_run_id_is_not_filled_in(flow, write_def, tmp_path, lang):
    body, dropped = flow.export_skill(write_def(tmp_path, DEF), lang)
    assert any("{{run.id}}" in line for line in dropped)
    told = flow.EXPORT_WORDS[lang]["run_id"].format(ref="{{run.id}}")
    assert "`{{run.id}}`" in told
    assert body.index(told) < body.index("## a")

    plain = write_def(tmp_path, DEF.replace("{{run.id}}", "x"))
    body, dropped = flow.export_skill(plain, lang)
    assert "{{run.id}}" not in body and dropped == []


def test_the_loop_flow_passes_the_flow_run_id(flow, tmp_path):
    out = flow.start_run(LOOP_FLOW, tmp_path / "runs")
    rid = rid_of(out)
    assert f"deskil solo loop start --flow-run {rid}" in out
    assert "{{run." not in out

    text = LOOP_FLOW.read_text(encoding="utf-8")
    assert "<record id>" not in text and "record id" not in text
    for command in re.findall(r"--run [^\s`]+", text):
        assert command == "--run {{run.id}}"


# --- the loop record ---


@pytest.fixture
def repo(tmp_path, monkeypatch, fake_gh):
    made = make_repo(tmp_path)
    git(made.work, "config", "user.name", "t")
    git(made.work, "config", "user.email", "t@example.invalid")
    monkeypatch.chdir(made.work)
    fake_gh.on("pr list", stdout="[]")
    return made


def two_runs(cfg, flow_run: str = FLOW_RUN) -> tuple[str, str]:
    """The run of `flow_run`, and a newer unrelated one that must stay untouched."""
    mine = sl.start_run(cfg, NOW, flow_run=flow_run)
    other = sl.start_run(cfg, LATER)
    return mine.id, other.id


def out_of(capsys, argv: list[str], code: int = 0) -> str:
    capsys.readouterr()
    assert solo.main(argv) == code
    return capsys.readouterr().out


def test_cli_start_binds_the_flow_run(repo, capsys):
    out = out_of(capsys, ["loop", "start", "--flow-run", FLOW_RUN, "max_items=3"])
    record = out.split()[1]
    cfg = sc.load_config(repo.work)
    assert sl.load_run(cfg, FLOW_RUN).id == record
    assert sl.load_run(cfg, record).overrides == {"max_items": 3}


def test_a_flow_run_has_only_one_record(repo, capsys):
    out_of(capsys, ["loop", "start", "--flow-run", FLOW_RUN])
    assert solo.main(["loop", "start", "--flow-run", FLOW_RUN]) == 1
    assert "already" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["", "{{run.id}}", "../x", "a/b"])
def test_start_rejects_a_bad_flow_run_id(repo, capsys, bad):
    assert solo.main(["loop", "start", "--flow-run", bad]) == 1
    assert not list((sl.state_dir(sc.load_config(repo.work)) / "loop").glob("*.json"))


def test_the_subcommands_use_the_record_of_the_flow_run(repo, tmp_path, capsys):
    cfg = sc.load_config(repo.work)
    mine, other = two_runs(cfg)
    untouched = sl.load_run(cfg, other)
    # a mode that differs from the newer record shows which record `mode` reads
    record = sl.load_run(cfg, mine)
    record.merge_mode = "handoff"
    sl.save_run(cfg, record)
    assert untouched.merge_mode == "merge"
    by_flow = ["--run", FLOW_RUN]

    assert out_of(capsys, ["loop", "next", *by_flow]).startswith(("next ", "stop "))
    assert out_of(capsys, ["loop", "mode", *by_flow]) == "handoff\n"
    note = repo.work / ".solo/cache/note.txt"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("seen", encoding="utf-8")
    out_of(
        capsys,
        ["loop", "note", "B-001", "--kind", "limit", "--file", str(note), *by_flow],
    )
    out_of(capsys, ["loop", "fail", "B-001", "--reason", "broke", *by_flow])
    report = out_of(capsys, ["loop", "report", *by_flow])
    assert mine in report and "broke" in report and "seen" in report

    record = sl.load_run(cfg, mine)
    assert [f["id"] for f in record.failed] == ["B-001"]
    assert sl.load_run(cfg, other) == untouched


@pytest.mark.parametrize(("add_by", "remove_by"), [("flow", "id"), ("id", "flow")])
def test_worktrees_are_under_the_record_id(repo, capsys, add_by, remove_by):
    cfg = sc.load_config(repo.work)
    mine, _other = two_runs(cfg)
    ids = {"flow": FLOW_RUN, "id": mine}
    out = out_of(capsys, ["loop", "worktree", "add", "B-001", "--run", ids[add_by]])
    path = Path(out.strip().removeprefix("worktree: "))
    assert path == repo.work.resolve() / ".solo/cache/loop" / mine / "B-001"
    argv = ["loop", "worktree", "remove", "B-001", "--run", ids[remove_by]]
    assert out_of(capsys, argv).startswith("removed: ")
    assert not path.exists()


def test_a_record_with_a_path_as_its_id_makes_no_worktree(repo, capsys):
    cfg = sc.load_config(repo.work)
    mine, _other = two_runs(cfg)
    record = sl.state_dir(cfg) / "loop" / f"{mine}.json"
    text = record.read_text(encoding="utf-8").replace(f'"{mine}"', '"../../escape"')
    record.write_text(text, encoding="utf-8")
    argv = ["loop", "worktree", "add", "B-001", "--run", FLOW_RUN]
    assert solo.main(argv) == 1
    assert "not a valid run id" in capsys.readouterr().err
    assert not (repo.work / ".solo/escape").exists()


def test_review_signals_uses_the_record_of_the_flow_run(repo, capsys):
    cfg = sc.load_config(repo.work)
    sl.start_run(cfg, NOW, ["review_min_lines=1"], flow_run=FLOW_RUN)
    mine = sl.load_run(cfg, FLOW_RUN).id
    sl.start_run(cfg, LATER)  # newer, without the override
    out = out_of(capsys, ["loop", "worktree", "add", "B-001", "--run", mine])
    wt = out.strip().removeprefix("worktree: ")
    Path(wt, "new.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    git(Path(wt), "add", "new.py")

    signals = ["-C", wt, "review-signals"]
    plain = out_of(capsys, signals).splitlines()[-1]
    by_record = out_of(capsys, [*signals, "--run", mine]).splitlines()[-1]
    by_flow = out_of(capsys, [*signals, "--run", FLOW_RUN]).splitlines()[-1]
    assert plain.startswith("skip: ")
    assert by_flow == by_record and by_flow.startswith("run: ")


@pytest.mark.parametrize("unknown", ["20261213-0900-zzz", ""])
@pytest.mark.parametrize(
    "argv",
    [
        ["loop", "next"],
        ["loop", "mode"],
        ["loop", "report"],
        ["loop", "fail", "B-001", "--reason", "x"],
        ["loop", "worktree", "add", "B-001"],
        ["loop", "worktree", "remove", "B-001"],
        ["loop", "review-state", "B-001"],
        ["review-signals"],
    ],
)
def test_an_unknown_id_is_an_error(repo, capsys, argv, unknown):
    cfg = sc.load_config(repo.work)
    mine, other = two_runs(cfg)
    before = [sl.load_run(cfg, mine), sl.load_run(cfg, other)]
    assert solo.main([*argv, "--run", unknown]) == 1
    assert "run" in capsys.readouterr().err
    assert [sl.load_run(cfg, mine), sl.load_run(cfg, other)] == before


def test_a_corrupt_unrelated_record_does_not_break_the_lookup(repo):
    cfg = sc.load_config(repo.work)
    mine, _other = two_runs(cfg)
    runs = sl.state_dir(cfg) / "loop"
    (runs / "broken.json").write_text("{not json", encoding="utf-8")
    (runs / "list.json").write_text("[]", encoding="utf-8")
    assert sl.load_run(cfg, FLOW_RUN).id == mine


# --- merge ---


@pytest.mark.parametrize("check_only", [False, True])
def test_merge_uses_the_record_of_the_flow_run(
    tmp_path, fake_gh, monkeypatch, capsys, check_only
):
    repo, cfg = setup(tmp_path, fake_gh)
    monkeypatch.chdir(repo.work)
    mine, other = two_runs(cfg)
    sl.record_review(cfg, "B-012", "reviewed", mine)
    argv = ["merge", "B-012", "--run", FLOW_RUN]
    out = out_of(capsys, argv + (["--check-only"] if check_only else []))
    assert PR_URL in out
    record = sl.load_run(cfg, mine)
    if check_only:
        assert [h["id"] for h in record.handed_over] == ["B-012"]
        assert merge_calls(fake_gh) == []
    else:
        assert record.merged == ["B-012"]
    assert sl.load_run(cfg, other).processed == 0


def test_a_merge_refusal_goes_to_the_record_of_the_flow_run(
    tmp_path, fake_gh, monkeypatch, capsys
):
    repo, cfg = setup(tmp_path, fake_gh, mark=" ")
    monkeypatch.chdir(repo.work)
    mine, other = two_runs(cfg)
    out_of(capsys, ["merge", "B-012", "--run", FLOW_RUN], code=1)
    assert "B-012" in sl.load_run(cfg, mine).refusals
    assert sl.load_run(cfg, other).refusals == {}


def test_merge_with_an_unknown_id_is_refused(tmp_path, fake_gh, monkeypatch, capsys):
    repo, cfg = setup(tmp_path, fake_gh)
    monkeypatch.chdir(repo.work)
    mine, other = two_runs(cfg)
    out = out_of(capsys, ["merge", "B-012", "--run", "20261213-0900-zzz"], code=1)
    assert out.startswith("refused: ")
    assert merge_calls(fake_gh) == []
    assert sl.load_run(cfg, mine).processed == sl.load_run(cfg, other).processed == 0
