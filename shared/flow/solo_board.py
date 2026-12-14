"""solo_board: render the backlog as one static HTML page, one lane per status.

Standard library only. Every value that comes from an item is escaped; the page
needs no server (the item text is embedded in the cards). A small script turns
the escaped markdown text of each card into DOM elements (headings, lists,
checkboxes, code, emphasis, http(s) links); it never writes markup, so item
text cannot run as script.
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
.has-deps{font-size:.75rem;color:#357;margin-left:.3rem}
.pending-mark{font-size:.75rem;color:#850;background:#fe9;border-radius:3px;padding:0 .3rem;margin-left:.3rem}
.pending-total{font-size:.75rem;color:#850;background:#fe9;border-radius:3px;padding:0 .3rem;margin-left:.3rem}
.pending-list ul{margin:.2rem 0;padding-left:1.2rem}
.filter .on{font-weight:bold}
.card.flash{outline:2px solid #38f}
.meta{font-size:.8rem;margin:.5rem 0 0;color:#444}
.meta ul{margin:.2rem 0;padding-left:1.2rem}
.meta .st{font-size:.7rem;border-radius:3px;padding:0 .3rem;background:#ccd;margin-left:.2rem}
pre.body{white-space:pre-wrap;word-break:break-word;font-size:.8rem;margin:.5rem 0 0}
div.body{font-size:.85rem;margin:.5rem 0 0;word-break:break-word}
div.body h1,div.body h2,div.body h3,div.body h4{font-size:.95rem;margin:.6rem 0 .2rem}
div.body p{margin:.3rem 0}
div.body ul,div.body ol{margin:.3rem 0;padding-left:1.3rem}
div.body li.task{list-style:none;margin-left:-1.1rem}
div.body code{background:#eef;border-radius:3px;padding:0 .2rem}
div.body pre{background:#eef;border-radius:3px;padding:.4rem;overflow-x:auto;margin:.3rem 0}
div.body pre code{background:none;padding:0}
"""

JS = r"""
var prioFilter = '', pendingOnly = false;
function applyFilters(){
  document.querySelectorAll('.card').forEach(function(c){
    c.hidden = (prioFilter !== '' && c.dataset.priority !== prioFilter)
      || (pendingOnly && c.dataset.pending === '0');
  });
}
function filterPrio(p){ prioFilter = p; applyFilters(); }
function filterPending(){
  pendingOnly = !pendingOnly;
  document.getElementById('pending-filter').classList.toggle('on', pendingOnly);
  applyFilters();
}
document.querySelectorAll('.filter button[data-priority]').forEach(function(b){
  b.addEventListener('click', function(){ filterPrio(b.dataset.priority); });
});
document.getElementById('pending-filter').addEventListener('click', filterPending);

document.querySelectorAll('a.dep-link').forEach(function(a){
  a.addEventListener('click', function(ev){
    var target = document.getElementById(a.getAttribute('href').slice(1));
    if (!target) return;
    ev.preventDefault();
    target.hidden = false;
    target.open = true;
    target.scrollIntoView({block: 'center'});
    target.classList.add('flash');
    setTimeout(function(){ target.classList.remove('flash'); }, 1500);
  });
});

function el(tag, text){
  var e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  return e;
}
function inline(parent, text){
  var re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[([^\]]+)\]\(([^)\s]+)\))/g;
  var last = 0, m;
  while ((m = re.exec(text)) !== null){
    if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
    if (m[1]) parent.appendChild(el('code', m[1].slice(1, -1)));
    else if (m[2]) parent.appendChild(el('strong', m[2].slice(2, -2)));
    else if (/^https?:\/\//i.test(m[5])){
      var a = el('a', m[4]);
      a.href = m[5];
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      parent.appendChild(a);
    } else parent.appendChild(document.createTextNode(m[0]));
    last = re.lastIndex;
  }
  if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
}
function renderMarkdown(src){
  var root = el('div');
  root.className = 'body';
  var lines = src.split('\n'), i = 0, list = null, listTag = '', para = null;
  function closeBlocks(){ list = null; listTag = ''; para = null; }
  while (i < lines.length){
    var line = lines[i], m;
    if (/^\s*```/.test(line)){
      closeBlocks();
      var code = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])){ code.push(lines[i]); i++; }
      i++;
      var pre = el('pre');
      pre.appendChild(el('code', code.join('\n')));
      root.appendChild(pre);
      continue;
    }
    if ((m = /^(#{1,6})\s+(.*)$/.exec(line))){
      closeBlocks();
      var h = el('h' + Math.min(m[1].length + 1, 4));
      inline(h, m[2]);
      root.appendChild(h);
    } else if ((m = /^\s*(?:([-*+])|\d+\.)\s+(.*)$/.exec(line))){
      var tag = m[1] ? 'ul' : 'ol';
      if (!list || listTag !== tag){
        closeBlocks();
        list = el(tag);
        listTag = tag;
        root.appendChild(list);
      }
      var li = el('li'), body = m[2], t = /^\[([ xX])\]\s+(.*)$/.exec(body);
      if (t){
        var cb = el('input');
        cb.type = 'checkbox';
        cb.disabled = true;
        cb.checked = t[1] !== ' ';
        li.className = 'task';
        li.appendChild(cb);
        li.appendChild(document.createTextNode(' '));
        body = t[2];
      }
      inline(li, body);
      list.appendChild(li);
    } else if (/^\s*$/.test(line)){
      closeBlocks();
    } else {
      list = null; listTag = '';
      if (!para){ para = el('p'); root.appendChild(para); }
      else para.appendChild(document.createTextNode(' '));
      inline(para, line);
    }
    i++;
  }
  return root;
}
document.querySelectorAll('pre.body').forEach(function(p){
  p.replaceWith(renderMarkdown(p.textContent));
});
"""


def _body(item: solo_items.Item) -> str:
    return "\n".join(item.lines[item.body_start :]).strip("\n")


def _meta(item: solo_items.Item, items: list[solo_items.Item]) -> str:
    """Front matter details shown inside the card: dates and dependencies."""
    by_id = {i.id: i for i in items}
    parts = []
    created = item.meta.get("created")
    if created:
        parts.append(f"<div>created: {escape(str(created))}</div>")
    closed = item.meta.get("closed")
    if closed:
        parts.append(f"<div>closed: {escape(str(closed))}</div>")
    if item.depends:
        rows = []
        for dep in item.depends:
            target = by_id.get(dep)
            if target is None:
                rows.append(f"<li>{escape(dep)} (missing)</li>")
                continue
            if target.status in COLLAPSED:
                label = escape(dep)
            else:
                label = (
                    f'<a class="dep-link" href="#card-{escape(dep, quote=True)}">'
                    f"{escape(dep)}</a>"
                )
            rows.append(
                f'<li>{label} {escape(target.title)} <span class="st">'
                f"{escape(target.status)}</span></li>"
            )
        parts.append(f"<div>depends:<ul>{''.join(rows)}</ul></div>")
    return f'<div class="meta">{"".join(parts)}</div>' if parts else ""


def _pending_list(pending: list[solo_items.Criterion]) -> str:
    if not pending:
        return ""
    rows = "".join(f"<li>{c.index}. {escape(c.text)}</li>" for c in pending)
    return f'<div class="meta pending-list">unchecked (manual):<ul>{rows}</ul></div>'


def _card(
    item: solo_items.Item,
    items: list[solo_items.Item],
    pending: list[solo_items.Criterion],
) -> str:
    prio = item.priority or "-"
    blockers = solo_items.blocked_by(items, item) if item.status != "done" else []
    cls = "card is-blocked" if blockers else "card"
    mark = ""
    if blockers:
        ids = ", ".join(escape(b) for b in blockers)
        mark = f'<span class="blocked">blocked by: {ids}</span>'
    deps = '<span class="has-deps">depends</span>' if item.depends else ""
    if pending:
        mark += f'<span class="pending-mark">manual: {len(pending)}</span>'
    return (
        f'<details class="{cls}" data-priority="{escape(prio, quote=True)}"'
        f' data-pending="{len(pending)}"'
        f' id="card-{escape(item.id, quote=True)}">'
        f'<summary><span class="id">{escape(item.id)}</span>'
        f'<span class="prio prio-{escape(prio)}">{escape(prio)}</span>{mark}{deps}'
        f"<br>{escape(item.title)}</summary>"
        f"{_meta(item, items)}{_pending_list(pending)}"
        f'<pre class="body">{escape(_body(item))}</pre></details>'
    )


def _lane(
    status: str,
    items: list[solo_items.Item],
    pending: dict[str, list[solo_items.Criterion]],
    shown: list[solo_items.Item],
) -> str:
    rows = sorted(
        (i for i in shown if i.status == status),
        key=lambda i: (i.priority or "~", i.id),
    )
    cards = "".join(_card(i, items, pending.get(i.id, [])) for i in rows)
    if status in COLLAPSED:
        total = sum(len(pending.get(i.id, [])) for i in rows)
        badge = f'<span class="pending-total">manual: {total}</span>' if total else ""
        head = f"<summary><b>{escape(status)}</b> ({len(rows)}){badge}</summary>"
        return (
            f'<section class="lane lane-{status}"><details>{head}{cards}</details>'
            "</section>"
        )
    return (
        f'<section class="lane lane-{status}">'
        f"<h2>{escape(status)} ({len(rows)})</h2>{cards}</section>"
    )


def render(
    items: list[solo_items.Item],
    module: str | None = None,
    category: str | None = None,
) -> str:
    """The page. With `module` or `category`, only its items get a card; blockers are read from all."""
    shown = [
        i
        for i in items
        if solo_items.in_module(i, module) and solo_items.in_category(i, category)
    ]
    buttons = '<button data-priority="">all</button>' + "".join(
        f'<button data-priority="{p}">{p}</button>' for p in (*PRIORITIES, "-")
    )
    pending: dict[str, list[solo_items.Criterion]] = {}
    for it, c in solo_items.pending_manual(shown):
        pending.setdefault(it.id, []).append(c)
    lanes = "".join(_lane(s, items, pending, shown) for s in LANES)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        "<title>solo board</title>"
        f"<style>{CSS}</style></head><body><h1>solo board</h1>"
        f'<div class="filter">priority: {buttons}'
        ' <button id="pending-filter" type="button">unchecked (manual)</button></div>'
        f'<div class="board">{lanes}</div><script>{JS}</script></body></html>\n'
    )
