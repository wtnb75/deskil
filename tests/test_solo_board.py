"""`solo board`: a static HTML page with one lane per status."""

import solo
from test_solo_read import item, make


def test_board_writes_lanes_and_cards_to_the_default_path(
    tmp_path, monkeypatch, capsys
):
    make(tmp_path, monkeypatch)
    assert solo.main(["board"]) == 0
    out = tmp_path / ".solo" / "cache" / "board.html"
    assert str(out) in capsys.readouterr().out
    html = out.read_text(encoding="utf-8")
    for status in ("todo", "ready", "done", "dropped"):
        assert f"lane-{status}" in html
    assert "B-002" in html and "first ready" in html and "prio-P1" in html
    # done and dropped are collapsed and show only a count
    assert "<summary><b>done</b> (1)</summary>" in html
    assert "<summary><b>dropped</b> (1)</summary>" in html


def test_board_embeds_the_item_body(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    assert solo.main(["board"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert '<pre class="body">body</pre>' in html


def test_board_marks_blocked_items_with_the_blocking_ids(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    assert solo.main(["board"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert "blocked by: B-003" in html
    assert html.count("is-blocked") == 2  # the css rule and the one blocked card


def test_board_escapes_titles_and_bodies(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    text = item("todo", "P2", "a <b>&</b> title").replace(
        "body", "x <script>alert(1)</script> & y"
    )
    (tmp_path / "docs" / "backlog" / "B-007.md").write_text(text, encoding="utf-8")
    assert solo.main(["board"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert "a &lt;b&gt;&amp;&lt;/b&gt; title" in html
    assert "x &lt;script&gt;alert(1)&lt;/script&gt; &amp; y" in html
    assert "<script>alert(1)" not in html


def test_board_out_changes_the_destination(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    target = tmp_path / "sub" / "b.html"
    assert solo.main(["board", "--out", str(target)]) == 0
    assert "solo board" in target.read_text(encoding="utf-8")
    assert not (tmp_path / ".solo" / "cache" / "board.html").exists()


def test_board_is_in_the_help(capsys):
    parser = solo._build_parser("deskil solo")
    assert "board" in parser.format_help()


def _board_html(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    assert solo.main(["board"]) == 0
    return (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")


def test_board_has_a_markdown_renderer_without_external_scripts(tmp_path, monkeypatch):
    html = _board_html(tmp_path, monkeypatch)
    assert "function renderMarkdown" in html
    assert "createElement" in html and "textContent" in html
    assert "<script src" not in html
    assert "http://" not in html.replace("https?:", "")  # no CDN reference
    assert "https://" not in html


def test_board_script_never_uses_inner_html(tmp_path, monkeypatch):
    html = _board_html(tmp_path, monkeypatch).lower()
    assert "innerhtml" not in html
    assert "outerhtml" not in html
    assert "insertadjacenthtml" not in html
    assert "document.write" not in html


def _card_html(html, item_id):
    start = html.rindex('<details class="card', 0, html.index(f'id="card-{item_id}"'))
    return html[start : html.index("</details>", start)]


def test_board_body_side_shows_depends_created_and_closed(tmp_path, monkeypatch):
    html = _board_html(tmp_path, monkeypatch)
    blocked = _card_html(html, "B-006")
    assert "created: 2026-12-08" in blocked
    assert "closed:" not in blocked
    done = _card_html(html, "B-004")
    assert "created: 2026-12-08" in done and "closed: 2026-12-09" in done


def test_board_depends_shows_title_and_status_and_links_to_the_card(
    tmp_path, monkeypatch
):
    html = _board_html(tmp_path, monkeypatch)
    blocked = _card_html(html, "B-006")
    assert '<a class="dep-link" href="#card-B-003">B-003</a>' in blocked
    assert "a todo" in blocked and "todo</span>" in blocked
    assert "card-B-003" in html and "scrollIntoView" in html


def test_board_depends_on_a_collapsed_item_is_not_a_link(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    text = item("todo", "P2", "needs done", depends=["B-004", "B-005", "B-099"])
    (tmp_path / "docs" / "backlog" / "B-007.md").write_text(text, encoding="utf-8")
    assert solo.main(["board"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    card = _card_html(html, "B-007")
    assert 'href="#card-B-004"' not in card and 'href="#card-B-005"' not in card
    assert "B-004" in card and "finished" in card and "done" in card
    assert "B-005" in card and "dropped one" in card
    assert "B-099" in card and "missing" in card


def test_board_card_summary_marks_items_with_dependencies(tmp_path, monkeypatch):
    html = _board_html(tmp_path, monkeypatch)
    assert html.count('class="has-deps"') == 1
    assert 'class="has-deps"' in _card_html(html, "B-006")
    assert 'class="has-deps"' not in _card_html(html, "B-003")


def _pending_board(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    text = (
        '+++\ntitle = "m"\nstatus = "done"\ncreated = 2026-12-08\n'
        "closed = 2026-12-09\n+++\n\n## Acceptance\n"
        "- [ ] (manual) try <b>it</b>\n- [ ] (manual) b\n- [x] (manual) c\n"
    )
    (tmp_path / "docs" / "backlog" / "B-007.md").write_text(text, encoding="utf-8")
    assert solo.main(["board"]) == 0
    return (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")


def test_board_card_shows_pending_mark_and_count(tmp_path, monkeypatch):
    html = _pending_board(tmp_path, monkeypatch)
    card = _card_html(html, "B-007")
    assert 'class="pending-mark"' in card and "manual: 2" in card
    assert 'data-pending="2"' in card
    assert "pending-mark" not in _card_html(html, "B-004")
    assert 'data-pending="0"' in _card_html(html, "B-004")


def test_board_body_side_lists_pending_criteria_escaped(tmp_path, monkeypatch):
    html = _pending_board(tmp_path, monkeypatch)
    card = _card_html(html, "B-007")
    assert "unchecked (manual):" in card
    assert "try &lt;b&gt;it&lt;/b&gt;" in card
    assert "unchecked (manual):" not in _card_html(html, "B-004")


def test_board_has_a_pending_filter_button(tmp_path, monkeypatch):
    html = _pending_board(tmp_path, monkeypatch)
    assert 'id="pending-filter"' in html
    assert "filterPending" in html and "dataset.pending" in html


def test_board_done_heading_shows_the_pending_total(tmp_path, monkeypatch):
    html = _pending_board(tmp_path, monkeypatch)
    assert "<b>done</b> (2)" in html
    assert 'class="pending-total"' in html and "manual: 2" in html
    (tmp_path / "docs" / "backlog" / "B-007.md").unlink()
    assert solo.main(["board"]) == 0
    plain = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert 'class="pending-total"' not in plain


def test_board_has_no_pending_total_without_pending(tmp_path, monkeypatch):
    html = _board_html(tmp_path, monkeypatch)
    assert 'class="pending-total"' not in html
    assert 'class="pending-mark"' not in html


def test_board_uses_the_shared_pending_function(tmp_path, monkeypatch):
    import solo_items

    called = []
    real = solo_items.pending_manual
    monkeypatch.setattr(
        solo_items, "pending_manual", lambda items: called.append(1) or real(items)
    )
    _pending_board(tmp_path, monkeypatch)
    assert called
