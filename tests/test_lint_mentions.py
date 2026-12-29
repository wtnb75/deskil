"""lint: unknown-state-mention (a state id in prose that no state has)."""


def mentions(flow, write_def, tmp_path, a_prompt):
    text = (
        'schema = 1\nstart = "a"\n'
        f'[states.a]\nprompt = """{a_prompt}"""\ngoto = "check_impl"\n'
        '[states.check_impl]\nprompt = "p"\nend = true\n'
    )
    p = write_def(tmp_path, text)
    return [i for i in flow.lint(p) if i.code == "unknown-state-mention"]


def test_unknown_snake_case_id_warns(flow, write_def, tmp_path):
    issues = mentions(flow, write_def, tmp_path, "go back to old_check")
    assert [(i.level, i.where) for i in issues] == [("warning", "states.a.prompt")]
    assert "old_check" in issues[0].message


def test_unknown_bracket_id_warns(flow, write_def, tmp_path):
    issues = mentions(flow, write_def, tmp_path, "see [oldstate] output")
    assert len(issues) == 1 and "oldstate" in issues[0].message


def test_bracket_alone_in_a_code_span_warns(flow, write_def, tmp_path):
    issues = mentions(flow, write_def, tmp_path, "see `[oldstate]` output")
    assert len(issues) == 1 and "oldstate" in issues[0].message


def test_bracket_inside_a_longer_code_span_is_skipped(flow, write_def, tmp_path):
    # a TOML table in quoted config, not a state id
    assert not mentions(flow, write_def, tmp_path, "keep `[loop] parallel` at 1")


def test_bracket_between_code_spans_still_warns(flow, write_def, tmp_path):
    issues = mentions(flow, write_def, tmp_path, "`a b` see [oldstate] `c d`")
    assert len(issues) == 1 and "oldstate" in issues[0].message


def test_existing_ids_are_not_reported(flow, write_def, tmp_path):
    assert not mentions(
        flow, write_def, tmp_path, "after `check_impl` or [check_impl]."
    )


def test_function_call_and_path_forms_are_skipped(flow, write_def, tmp_path):
    prompt = "run my_script.py in a_b/c with --not_started and read_text(x), max_visits"
    assert not mentions(flow, write_def, tmp_path, prompt)


def test_arg_reference_is_not_reported(flow, write_def, tmp_path):
    text = (
        'schema = 1\nstart = "a"\n[args.my_arg]\nrequired = false\n'
        '[states.a]\nprompt = "use {{arg.my_arg}}"\nend = true\n'
    )
    p = write_def(tmp_path, text)
    assert not [i for i in flow.lint(p) if i.code == "unknown-state-mention"]


def test_choice_when_is_checked_and_each_word_once(flow, write_def, tmp_path):
    text = (
        'schema = 1\nstart = "a"\n'
        '[states.a]\nprompt = "p"\n'
        '[[states.a.choices]]\nlabel = "x"\nwhen = "gone_one gone_one"\ngoto = "b"\n'
        '[[states.a.choices]]\nlabel = "y"\nwhen = "w"\ngoto = "b"\n'
        '[states.b]\nprompt = "p"\nend = true\n'
    )
    p = write_def(tmp_path, text)
    issues = [i for i in flow.lint(p) if i.code == "unknown-state-mention"]
    assert [i.where for i in issues] == ["states.a.choices[0].when"]


def test_text_in_a_file_is_checked(flow, write_def, tmp_path):
    (tmp_path / "a.md").write_text("back to old_check\n", encoding="utf-8")
    text = (
        'schema = 1\nstart = "a"\n[states.a]\nprompt = { file = "a.md" }\nend = true\n'
    )
    p = write_def(tmp_path, text)
    issues = [i for i in flow.lint(p) if i.code == "unknown-state-mention"]
    assert len(issues) == 1
