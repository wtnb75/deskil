"""The `deskil solo` entry point."""

import solo


def test_no_args_is_a_usage_error(capsys):
    assert solo.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_unknown_command_is_a_usage_error():
    assert solo.main(["nope"]) == 2


def test_version(capsys):
    assert solo.main(["--version"]) == 0
    assert capsys.readouterr().out == "solo 1\n"
