"""`solo statusline` and the rate limit cache."""

import io
import json
import sys

import pytest
import solo
import solo_loop as sl

STATUS = {
    "model": {"display_name": "x"},
    "rate_limits": {
        "five_hour": {"used_percentage": 12.5, "resets_at": "2026-12-13T12:00:00Z"},
        "seven_day": {"used_percentage": 40, "resets_at": "2026-12-18T00:00:00Z"},
    },
}


@pytest.fixture(autouse=True)
def cache(monkeypatch, tmp_path):
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    return tmp_path / "cache"


def test_default_cache_path_follows_xdg_then_home(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_CACHE_DIR")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert sl.rate_limits_path() == tmp_path / "xdg/deskil/solo/rate-limits.json"
    monkeypatch.delenv("XDG_CACHE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert (
        sl.rate_limits_path() == tmp_path / "home/.cache/deskil/solo/rate-limits.json"
    )


def test_save_and_read_roundtrip():
    assert sl.save_rate_limits(json.dumps(STATUS), now=1000.0) is True
    rem = sl.read_remaining(now=1100.0)
    assert rem.five_hour == 87.5 and rem.seven_day == 60.0
    assert rem.warning is None


def test_missing_file_warns_and_gives_none():
    rem = sl.read_remaining(now=1.0)
    assert rem.five_hour is None and rem.seven_day is None
    assert "no rate limit" in rem.warning


def test_stale_file_warns_and_gives_none():
    sl.save_rate_limits(json.dumps(STATUS), now=1000.0)
    rem = sl.read_remaining(now=1000.0 + 1801)
    assert rem.five_hour is None and "stale" in rem.warning


def test_corrupt_file_warns_and_gives_none(cache):
    cache.mkdir(parents=True)
    (cache / "rate-limits.json").write_text("{nope", encoding="utf-8")
    rem = sl.read_remaining(now=1.0)
    assert rem.five_hour is None and "unreadable" in rem.warning


def test_partial_values_warn_for_the_missing_window():
    partial = {"rate_limits": {"five_hour": {"used_percentage": 10}}}
    sl.save_rate_limits(json.dumps(partial), now=1000.0)
    rem = sl.read_remaining(now=1001.0)
    assert rem.five_hour == 90.0 and rem.seven_day is None
    assert "seven_day" in rem.warning


@pytest.mark.parametrize(
    "text", ["", "not json", "[]", '{"model": 1}', '{"rate_limits": 3}']
)
def test_bad_input_is_not_saved_and_does_not_raise(text, cache):
    assert sl.save_rate_limits(text, now=1.0) is False
    assert not (cache / "rate-limits.json").exists()


def feed(monkeypatch, text: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def test_statusline_passes_stdin_and_stdout_through_the_wrapped_command(
    monkeypatch, capfd
):
    feed(monkeypatch, json.dumps(STATUS))
    assert solo.main(["statusline", "--", "cat"]) == 0
    assert json.loads(capfd.readouterr().out) == STATUS
    assert sl.read_remaining(now=__import__("time").time()).five_hour == 87.5


def test_statusline_without_command_prints_nothing(monkeypatch, capsys):
    feed(monkeypatch, json.dumps(STATUS))
    assert solo.main(["statusline"]) == 0
    assert capsys.readouterr().out == ""


def test_statusline_wrapped_exit_code_is_kept(monkeypatch):
    feed(monkeypatch, json.dumps(STATUS))
    assert solo.main(["statusline", "--", "sh", "-c", "cat >/dev/null; exit 3"]) == 3


def test_statusline_with_bad_input_still_runs_the_command(monkeypatch, capfd):
    feed(monkeypatch, "garbage")
    assert solo.main(["statusline", "--", "cat"]) == 0
    assert capfd.readouterr().out == "garbage"


def test_save_refuses_a_symlinked_cache_file(cache):
    cache.mkdir(parents=True)
    real = cache / "elsewhere.json"
    real.write_text("{}")
    (cache / "rate-limits.json").symlink_to(real)
    assert sl.save_rate_limits(json.dumps(STATUS), now=1000.0) is False
    assert real.read_text() == "{}"
