"""solo_board: render the backlog as one static HTML page, one lane per status.

Standard library only. Every value that comes from an item is escaped; the page
needs no server (the item text is embedded in the cards).
"""

from __future__ import annotations

from html import escape

import solo_items

LANES = ("todo", "ready", "done", "dropped")
COLLAPSED = ("done", "dropped")  # shown as a count; click to open
PRIORITIES = ("P1", "P2", "P3")

CSS = """
body{font-family:system-ui,sans-serif;margin:1rem;background:#f4f5f7;color:#222}
h1{font-size:1.2rem}
.filter{margin-bottom:1rem}
.filter button{margin-right:.3rem;cursor:pointer}
.board{display:flex;gap:1rem;align-items:flex-start}
.lane{flex:1;min-width:14rem;background:#e6e8ec;border-radius:6px;padding:.5rem}
.lane h2{font-size:1rem;margin:.2rem 0 .5rem}
.card{background:#fff;border-radius:4px;margin-bottom:.5rem;padding:.4rem .5rem;
box-shadow:0 1px 2px #0003}
.card summary{cursor:pointer}
.id{font-weight:bold;margin-right:.3rem}
.prio{font-size:.75rem;border-radius:3px;padding:0 .3rem;background:#ccd}
.prio-P1{background:#f4b6b6}.prio-P2{background:#f6dca0}.prio-P3{background:#c9e4c5}
.blocked{font-size:.75rem;color:#a40;margin-left:.3rem}
.card.is-blocked{border-left:4px solid #c60}
pre.body{white-space:pre-wrap;word-break:break-word;font-size:.8rem;margin:.5rem 0 0}
"""

JS = """
function filterPrio(p){
  document.querySelectorAll('.card').forEach(function(c){
    c.hidden = p !== '' && c.dataset.priority !== p;
  });
}
document.querySelectorAll('.filter button').forEach(function(b){
  b.addEventListener('click', function(){ filterPrio(b.dataset.priority); });
});
"""


def _body(item: solo_items.Item) -> str:
    return "\n".join(item.lines[item.body_start :]).strip("\n")


def _card(item: solo_items.Item, items: list[solo_items.Item]) -> str:
    prio = item.priority or "-"
    blockers = solo_items.blocked_by(items, item) if item.status != "done" else []
    cls = "card is-blocked" if blockers else "card"
    mark = ""
    if blockers:
        ids = ", ".join(escape(b) for b in blockers)
        mark = f'<span class="blocked">blocked by: {ids}</span>'
    return (
        f'<details class="{cls}" data-priority="{escape(prio, quote=True)}">'
        f'<summary><span class="id">{escape(item.id)}</span>'
        f'<span class="prio prio-{escape(prio)}">{escape(prio)}</span>{mark}'
        f"<br>{escape(item.title)}</summary>"
        f'<pre class="body">{escape(_body(item))}</pre></details>'
    )


def _lane(status: str, items: list[solo_items.Item]) -> str:
    rows = sorted(
        (i for i in items if i.status == status),
        key=lambda i: (i.priority or "~", i.id),
    )
    cards = "".join(_card(i, items) for i in rows)
    if status in COLLAPSED:
        head = f"<summary><b>{escape(status)}</b> ({len(rows)})</summary>"
        return (
            f'<section class="lane lane-{status}"><details>{head}{cards}</details>'
            "</section>"
        )
    return (
        f'<section class="lane lane-{status}">'
        f"<h2>{escape(status)} ({len(rows)})</h2>{cards}</section>"
    )


def render(items: list[solo_items.Item]) -> str:
    buttons = '<button data-priority="">all</button>' + "".join(
        f'<button data-priority="{p}">{p}</button>' for p in (*PRIORITIES, "-")
    )
    lanes = "".join(_lane(s, items) for s in LANES)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        "<title>solo board</title>"
        f"<style>{CSS}</style></head><body><h1>solo board</h1>"
        f'<div class="filter">priority: {buttons}</div>'
        f'<div class="board">{lanes}</div><script>{JS}</script></body></html>\n'
    )
