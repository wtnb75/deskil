"""Helpers that have exactly one definition (B-242)."""

from types import SimpleNamespace

import pytest
import solo_gh
import solo_loop
import usage

CFG = SimpleNamespace(id_prefix="B")


@pytest.mark.parametrize(
    "branch, item, n",
    [("solo/B-010", "B-010", None), ("solo/B-1000-2", "B-1000", "2")],
)
def test_item_branch_re_reads_the_id_and_suffix(branch, item, n):
    m = solo_gh.item_branch_re(CFG).fullmatch(branch)
    assert m is not None and m.group("id") == item and m.group("n") == n


@pytest.mark.parametrize(
    "branch", ["solo/backlog-1", "solo/B-10", "solo/C-010", "B-010", "solo/B-010-x"]
)
def test_item_branch_re_rejects_other_branches(branch):
    assert solo_gh.item_branch_re(CFG).match(branch) is None


def test_item_branch_re_for_one_item():
    pattern = solo_gh.item_branch_re(CFG, "B-010")
    assert pattern.fullmatch("solo/B-010")
    assert pattern.fullmatch("solo/B-010-3").group("n") == "3"
    assert pattern.match("solo/B-0100") is None
    assert pattern.match("solo/B-011") is None


def test_opencode_db_path_is_shared():
    assert solo_loop.opencode_db_path is usage.opencode_db_path
