"""lint: no-failure-exit (an info hint for a command prompt whose only choice is success)."""


def hints(flow, write_def, tmp_path, prompt, extra_choice=False):
    text = (
        'schema = 1\nstart = "a"\n'
        f'[states.a]\nprompt = """{prompt}"""\n'
        '[[states.a.choices]]\nlabel = "ok"\nwhen = "it worked"\ngoto = "b"\n'
    )
    if extra_choice:
        text += '[[states.a.choices]]\nlabel = "ng"\nwhen = "it failed"\ngoto = "b"\n'
    text += '[states.b]\nprompt = "p"\nend = true\n'
    p = write_def(tmp_path, text)
    return [i for i in flow.lint(p) if i.code == "no-failure-exit"]


def test_command_with_a_single_choice_gets_an_info(flow, write_def, tmp_path):
    issues = hints(flow, write_def, tmp_path, "Run `git push origin main`.")
    assert [(i.level, i.where) for i in issues] == [("info", "states.a")]
    assert "git" in issues[0].message


def test_gh_command_is_recognised(flow, write_def, tmp_path):
    assert hints(flow, write_def, tmp_path, "Open it with gh pr create.")


def test_command_next_to_japanese_text_is_recognised(flow, write_def, tmp_path):
    assert hints(flow, write_def, tmp_path, "手順: gitで push してから、ghを使う。")


def test_two_choices_are_not_reported(flow, write_def, tmp_path):
    assert not hints(flow, write_def, tmp_path, "Run git push.", extra_choice=True)


def test_prompt_without_a_command_is_not_reported(flow, write_def, tmp_path):
    assert not hints(flow, write_def, tmp_path, "Think about the design.")


def test_command_as_part_of_a_word_or_path_is_not_reported(flow, write_def, tmp_path):
    prompt = "Edit github.md, ghost/x, my-git, .git/config and digit."
    assert not hints(flow, write_def, tmp_path, prompt)


def test_command_in_a_prompt_file_is_found(flow, write_def, tmp_path):
    (tmp_path / "a.md").write_text("run docker build .\n", encoding="utf-8")
    text = (
        'schema = 1\nstart = "a"\n[states.a]\nprompt = { file = "a.md" }\n'
        '[[states.a.choices]]\nlabel = "ok"\nwhen = "w"\ngoto = "b"\n'
        '[states.b]\nprompt = "p"\nend = true\n'
    )
    p = write_def(tmp_path, text)
    assert [i for i in flow.lint(p) if i.code == "no-failure-exit"]


def test_info_does_not_fail_the_lint(flow, write_def, tmp_path, capsys):
    text = (
        'schema = 1\nstart = "a"\n[states.a]\nprompt = "git push"\n'
        '[[states.a.choices]]\nlabel = "ok"\nwhen = "w"\ngoto = "b"\n'
        '[states.b]\nprompt = "p"\nend = true\n'
    )
    p = write_def(tmp_path, text)
    assert flow.main(["lint", str(p)], prog="flow") == 0
    assert "info[no-failure-exit] states.a:" in capsys.readouterr().out
    flow.main(["lint", str(p), "--format", "github"], prog="flow")
    assert f"::notice file={p}::[no-failure-exit] states.a: " in capsys.readouterr().out
