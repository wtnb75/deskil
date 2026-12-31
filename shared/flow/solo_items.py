"""solo_items: read backlog item files (TOML front matter + markdown body)."""

from __future__ import annotations

import datetime
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from solo_config import SoloError

FENCE = "```"
ACCEPTANCE_HEADING = "## Acceptance"
CHECKBOX_RE = re.compile(r"^- \[([ xX])\] ?(.*)$")
KEY_LINE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*\s*=")


@dataclass
class Problem:
    line: int  # 1-based line in the file
    message: str


@dataclass
class Item:
    id: str
    path: Path
    meta: dict[str, object] = field(default_factory=dict)
    meta_lines: dict[str, int] = field(default_factory=dict)  # key -> 1-based line
    body_start: int = 0  # 0-based index of the first body line
    lines: list[str] = field(default_factory=list)  # without line endings
    newline: str = "\n"
    problems: list[Problem] = field(default_factory=list)

    @property
    def title(self) -> str:
        value = self.meta.get("title")
        return value if isinstance(value, str) else ""

    @property
    def status(self) -> str:
        value = self.meta.get("status")
        return value if isinstance(value, str) else ""

    @property
    def priority(self) -> str:
        value = self.meta.get("priority")
        return value if isinstance(value, str) else ""

    @property
    def depends(self) -> list[str]:
        value = self.meta.get("depends")
        if isinstance(value, list):
            return [v for v in value if isinstance(v, str)]
        return []

    @property
    def category(self) -> str | None:
        """The `category` of the item; None when it has none (uncategorized)."""
        value = self.meta.get("category")
        return value if isinstance(value, str) else None

    @property
    def parallel(self) -> bool:
        """Whether the item may be implemented beside others (`parallel = true`)."""
        return self.meta.get("parallel") is True

    @property
    def modules(self) -> list[str]:
        """The `modules` of the item (names of `[modules.<name>]`); [] when it has none."""
        value = self.meta.get("modules")
        if isinstance(value, list):
            return [v for v in value if isinstance(v, str)]
        return []


@dataclass
class Criterion:
    index: int  # 1-based, in the order of the Acceptance section
    line: int  # 0-based index into Item.lines
    text: str
    checked: bool
    manual: bool


def _front_matter_end(lines: list[str]) -> int | None:
    for i in range(1, len(lines)):
        if lines[i] == "+++":
            return i
    return None


def parse_item(path: Path, text: str) -> Item:
    """Parse one item file. Problems are collected in `Item.problems`, never raised."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = [ln.removesuffix("\r") for ln in text.split("\n")]
    item = Item(id=path.stem, path=path, lines=lines, newline=newline)
    if not lines or lines[0] != "+++":
        item.problems.append(Problem(1, "missing front matter"))
        return item
    end = _front_matter_end(lines)
    if end is None:
        item.problems.append(Problem(1, "front matter is not closed with +++"))
        return item
    item.body_start = end + 1
    skipping = False  # inside a value that continues on the next lines
    for no in range(1, end):
        line = lines[no]
        if skipping:
            skipping = not line.lstrip().startswith(("]", "}"))
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            if not KEY_LINE_RE.match(line):
                raise tomllib.TOMLDecodeError("expected `key = value`")
            parsed = tomllib.loads(line)
        except tomllib.TOMLDecodeError as exc:
            value = line.partition("=")[2].strip()
            if value.startswith(("[", "{", '"""', "'''")):
                item.problems.append(
                    Problem(no + 1, "front matter key must be on one line")
                )
                skipping = True
            else:
                item.problems.append(Problem(no + 1, f"invalid front matter: {exc}"))
            continue
        for key, value in parsed.items():
            if key in item.meta:
                item.problems.append(Problem(no + 1, f"duplicate key: {key}"))
                continue
            item.meta[key] = value
            item.meta_lines[key] = no + 1
    return item


def criteria(item: Item) -> list[Criterion]:
    """The checkbox lines of the `## Acceptance` section (code fences are skipped)."""
    result: list[Criterion] = []
    in_fence = False
    in_section = False
    for no in range(item.body_start, len(item.lines)):
        line = item.lines[no]
        if line.startswith(FENCE):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("## "):
            in_section = line.rstrip() == ACCEPTANCE_HEADING
            continue
        if not in_section:
            continue
        m = CHECKBOX_RE.match(line)
        if m:
            text = m.group(2)
            result.append(
                Criterion(
                    index=len(result) + 1,
                    line=no,
                    text=text,
                    checked=m.group(1) != " ",
                    manual=text.startswith("(manual)"),
                )
            )
    return result


ARCHIVE_DIR = "archive"


def load_items(backlog_dir: Path, id_prefix: str) -> list[Item]:
    """Every `<prefix>-NNN.md` in `backlog_dir` and its `archive/`, by id. `rejected/` is not read."""
    name_re = re.compile(rf"^{re.escape(id_prefix)}-\d{{3,}}\.md$")
    paths: list[Path] = []
    for d in (backlog_dir, backlog_dir / ARCHIVE_DIR):
        if d.is_dir():
            paths += [p for p in d.iterdir() if p.is_file() and name_re.match(p.name)]
    paths.sort(key=lambda p: int(p.stem.rsplit("-", 1)[1]))
    # bytes, not read_text: universal newlines would hide CRLF and `set` would rewrite it
    return [parse_item(p, decode_item(p.read_bytes(), p)) for p in paths]


def decode_item(data: bytes, name: str | Path) -> str:
    """The text of the item file `name`; a SoloError naming it when it is not UTF-8."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SoloError(f"cannot read {name}: {exc}") from exc


def is_archived(item: Item) -> bool:
    return item.path.parent.name == ARCHIVE_DIR


def closed_date(item: Item) -> datetime.date | None:
    value = item.meta.get("closed")
    return value if isinstance(value, datetime.date) else None


def find_item(items: list[Item], item_id: str) -> Item:
    for item in items:
        if item.id == item_id:
            return item
    raise SoloError(f"unknown item: {item_id}")


def in_module(item: Item, module: str | None) -> bool:
    """Whether the item belongs to `module` (every item when no module is given)."""
    return module is None or module in item.modules


def open_pr_modules(items: list[Item], prs: list[dict]) -> set[str]:
    """The modules of the items of the open implementation pull requests (`prs` as `open_impl_prs` lists them)."""
    by_id = {i.id: i for i in items}
    return {m for pr in prs if pr["item"] in by_id for m in by_id[pr["item"]].modules}


def clashes_with(item: Item, avoided: set[str]) -> bool:
    """Whether the item belongs to one of the `avoided` modules (an item without modules never does)."""
    return any(m in avoided for m in item.modules)


def in_category(item: Item, category: str | None) -> bool:
    """Whether the item has `category` (every item when no category is given)."""
    return category is None or item.category == category


def matches(item: Item, pattern: re.Pattern[str] | None) -> bool:
    """Whether the title or a body line matches `pattern` (every item when none is given)."""
    if pattern is None:
        return True
    lines = [item.title, *item.lines[item.body_start :]]
    return any(pattern.search(line) for line in lines)


def blocked_by(items: list[Item], item: Item) -> list[str]:
    """The dependencies of `item` that are not `done` (a missing item counts as not done)."""
    by_id = {i.id: i for i in items}
    return [d for d in item.depends if d not in by_id or by_id[d].status != "done"]


SETTABLE_KEYS = (
    "title",
    "status",
    "priority",
    "depends",
    "created",
    "closed",
    "category",
    "parallel",
    "modules",
)
STATUS_VALUES = ("todo", "ready", "done", "dropped")
PRIORITY_VALUES = ("P1", "P2", "P3")


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _render(key: str, value: str) -> str:
    if key == "status" and value not in STATUS_VALUES:
        raise SoloError(f"status must be one of {', '.join(STATUS_VALUES)}")
    if key == "priority" and value not in PRIORITY_VALUES:
        raise SoloError(f"priority must be one of {', '.join(PRIORITY_VALUES)}")
    if key in ("created", "closed"):
        try:
            return datetime.date.fromisoformat(value).isoformat()
        except ValueError:
            raise SoloError(f"{key} must be a date (YYYY-MM-DD): {value}") from None
    if key == "parallel":
        if value not in ("true", "false"):
            raise SoloError(f"parallel must be true or false: {value}")
        return value
    if key in ("depends", "modules"):
        return _toml_array([v.strip() for v in value.split(",") if v.strip()])
    return _toml_string(value)


def _toml_array(values: list[str]) -> str:
    return "[" + ", ".join(_toml_string(v) for v in values) + "]"


def _join(item: Item, lines: list[str]) -> str:
    return item.newline.join(lines)


def _put_line(item: Item, key: str, rendered: str | None) -> str:
    """The file text with the front matter line of `key` replaced, added, or (None) removed."""
    lines = list(item.lines)
    new = None if rendered is None else f"{key} = {rendered}"
    if key in item.meta_lines:
        idx = item.meta_lines[key] - 1
        if new is None:
            del lines[idx]
        else:
            lines[idx] = new
    elif new is not None:
        lines.insert(item.body_start - 1, new)  # just before the closing +++
    return _join(item, lines)


def set_field(item: Item, key: str, value: str, today: datetime.date) -> str:
    """The file text with one front matter key changed. Nothing is written here.

    `status` done / dropped also writes `closed` (today); todo / ready removes it.
    """
    if key not in SETTABLE_KEYS:
        raise SoloError(f"unknown key: {key} (one of {', '.join(SETTABLE_KEYS)})")
    if item.problems:
        p = item.problems[0]
        raise SoloError(f"{item.path.name}:{p.line}: {p.message}")
    text = _put_line(item, key, _render(key, value))
    if key != "status":
        return text
    again = parse_item(item.path, text)
    if value in ("done", "dropped"):
        return _put_line(again, "closed", today.isoformat())
    return _put_line(again, "closed", None)


def unset_category(item: Item) -> str:
    """The file text without the `category` line (the item is uncategorized)."""
    if item.problems:
        p = item.problems[0]
        raise SoloError(f"{item.path.name}:{p.line}: {p.message}")
    return _put_line(item, "category", None)


def parse_depends_arg(value: str, id_prefix: str) -> list[str]:
    """The ids of a comma separated `depends` value; anything else is an error."""
    if value.strip().startswith("["):
        raise SoloError(
            "depends takes comma separated ids, not an array: "
            f"use `{id_prefix}-100,{id_prefix}-101` (or `solo depend <ID> add <DEP>`)"
        )
    ids = [v.strip() for v in value.split(",") if v.strip()]
    pattern = re.compile(rf"^{re.escape(id_prefix)}-\d{{3,}}$")
    for v in ids:
        if not pattern.match(v):
            raise SoloError(f"not an item id ({id_prefix}-NNN): {v}")
    return list(dict.fromkeys(ids))


def set_depends(item: Item, deps: list[str]) -> str:
    """The file text with `depends` set to `deps`, or removed when it is empty."""
    return _set_array(item, "depends", deps)


def set_modules(item: Item, names: list[str]) -> str:
    """The file text with `modules` set to `names`, or removed when it is empty."""
    return _set_array(item, "modules", names)


def _set_array(item: Item, key: str, values: list[str]) -> str:
    if item.problems:
        p = item.problems[0]
        raise SoloError(f"{item.path.name}:{p.line}: {p.message}")
    return _put_line(item, key, _toml_array(values) if values else None)


def check_criterion(item: Item, number: int) -> str:
    """The file text with the `number`-th acceptance checkbox marked."""
    cs = criteria(item)
    if not 1 <= number <= len(cs):
        raise SoloError(
            f"no acceptance criterion {number} in {item.id} (it has {len(cs)})"
        )
    c = cs[number - 1]
    lines = list(item.lines)
    lines[c.line] = re.sub(r"^- \[[ xX]\]", "- [x]", lines[c.line], count=1)
    return _join(item, lines)


def pending_manual(items: list[Item]) -> list[tuple[Item, Criterion]]:
    """Unchecked `(manual)` criteria of `done` items."""
    return [
        (i, c)
        for i in items
        if i.status == "done"
        for c in criteria(i)
        if c.manual and not c.checked
    ]


NEW_HEADINGS = {
    "ja": ("## 背景", "## 概要", "## 未決定"),
    "en": ("## Background", "## Summary", "## Open questions"),
}


def new_item_text(
    title: str,
    priority: str,
    deps: list[str],
    today: datetime.date,
    language: str,
    category: str | None = None,
    parallel: bool = False,
) -> str:
    """The text of a new `todo` item: front matter and a body template."""
    lines = [
        "+++",
        f"title = {_toml_string(title)}",
        'status = "todo"',
        f"priority = {_toml_string(priority)}",
    ]
    if category:
        lines.append(f"category = {_toml_string(category)}")
    if deps:
        lines.append("depends = [" + ", ".join(_toml_string(d) for d in deps) + "]")
    if parallel:
        lines.append("parallel = true")
    lines += [f"created = {today.isoformat()}", "+++", ""]
    for heading in NEW_HEADINGS.get(language, NEW_HEADINGS["en"]):
        lines += [heading, "", ""]
    return "\n".join(lines[:-1])
