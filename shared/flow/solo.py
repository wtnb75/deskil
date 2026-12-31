"""solo: backlog and development-loop commands (`deskil solo ...`).

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Collection
from pathlib import Path

import solo_areas
import solo_board
import solo_branch
import solo_doctor
import solo_gh
import solo_gitids
import solo_items
import solo_lint
import solo_loop
import solo_merge
import solo_publish
import solo_security
import solo_wiki
from atomic import file_lock, write_atomic
from solo_config import (
    COMMAND_NAMES,
    CONFIG_PATH,
    LOOP_INT_RANGES,
    Config,
    SoloError,
    check_runs,
    config_schema,
    find_root,
    load_config,
)

VERSION = 1

MODULE_HELP = (
    "only the items of this module (`modules` of the item; see [modules.<name>])"
)
CATEGORY_HELP = (
    "only the items of this category (`category` of the item; see [categories])"
)
GREP_HELP = (
    "only the items whose title or a body line matches this regular expression "
    "(case-insensitive; give it once)"
)
UNCATEGORIZED = "uncategorized"
ORIGIN_HELP = "fetch and read origin's default branch plus uncommitted backlog changes"
ITEM_HELP = "the item whose `modules` apply (default: the item of the checked-out solo/<ID> branch)"

# command name -> handler. Later tasks register their commands here and in `_build_parser`.
COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {}


def _config() -> Config:
    return load_config(find_root(Path.cwd()))


def _next_id(cfg: Config, taken: Collection[str] = ()) -> str:
    """The next free id; ids in `taken` count as used (they were tried already)."""
    numbers = {
        int(i.id.rsplit("-", 1)[1])
        for i in solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    }
    rejected = cfg.backlog_dir / "rejected"
    for item in solo_items.load_items(rejected, cfg.id_prefix):
        numbers.add(int(item.id.rsplit("-", 1)[1]))
    numbers |= solo_gitids.remote_numbers(cfg.root, cfg.backlog_dir, cfg.id_prefix)
    numbers |= {int(t.rsplit("-", 1)[1]) for t in taken}
    return f"{cfg.id_prefix}-{max(numbers, default=0) + 1:03d}"


def cmd_next_id(args: argparse.Namespace) -> int:
    print(_next_id(_config()))
    return 0


COMMANDS["next-id"] = cmd_next_id


def cmd_new(args: argparse.Namespace) -> int:
    if "'" in args.title or "\n" in args.title or "\r" in args.title:
        raise SoloError(
            "title must not contain a single quote or a newline: "
            "rephrase it without them"
        )
    cfg = _config()
    deps = (
        solo_items.parse_depends_arg(args.depends, cfg.id_prefix)
        if args.depends
        else []
    )
    category = _category_arg(cfg, args)
    items = solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    cfg.backlog_dir.mkdir(parents=True, exist_ok=True)
    tried: list[str] = []
    while True:
        new_id = _next_id(cfg, tried)
        problems = solo_lint.new_depends_problems(new_id, deps, items)
        if problems:
            raise SoloError("; ".join(problems))
        text = solo_items.new_item_text(
            args.title,
            args.priority,
            deps,
            datetime.date.today(),
            cfg.language,
            category,
            cfg.default_parallel,
        )
        try:
            # "x": never overwrite a file that appeared after the id was chosen
            with open(cfg.backlog_dir / f"{new_id}.md", "x", encoding="utf-8") as f:
                f.write(text)
        except FileExistsError:
            tried.append(new_id)
            continue
        print(new_id)
        return 0


COMMANDS["new"] = cmd_new

LIST_ORDER = {"ready": 0, "todo": 1, "done": 2, "dropped": 3}
STATUSES = tuple(LIST_ORDER)
PRIORITIES = ("P1", "P2", "P3")


def _load(warn: bool = True) -> tuple[Config, list[solo_items.Item]]:
    cfg = _config()
    items = solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    if warn:
        _warn_problems(items)
    return cfg, items


def _warn_problems(items: list[solo_items.Item]) -> None:
    for it in items:
        for p in it.problems:
            sys.stderr.write(f"solo: warning: {it.path.name}:{p.line}: {p.message}\n")


def _module_arg(cfg: Config, args: argparse.Namespace) -> str | None:
    """The `--module` of the command; it must be declared in `[modules.<name>]`."""
    name = getattr(args, "module", None)
    if name is not None and name not in cfg.modules:
        declared = ", ".join(cfg.modules) or "none"
        raise SoloError(f"unknown module: {name} (declared: {declared})")
    return name


def _category_arg(cfg: Config, args: argparse.Namespace) -> str | None:
    """The `--category` of the command; it must be one of the declared categories."""
    name = getattr(args, "category", None)
    if name is not None and name not in cfg.categories:
        raise SoloError(
            f"unknown category: {name} (declared: {', '.join(cfg.categories)})"
        )
    return name


def _grep_arg(args: argparse.Namespace) -> re.Pattern[str] | None:
    """The `--grep` of the command as a case-insensitive pattern; only one is allowed."""
    values = args.grep
    if not values:
        return None
    if len(values) > 1:
        raise SoloError("--grep can be given only once (join words with |)")
    try:
        return re.compile(values[0], re.IGNORECASE)
    except (re.error, ValueError, OverflowError, RecursionError) as exc:
        raise SoloError(f"invalid --grep pattern: {exc}") from exc


def _print_pending_note(items: list[solo_items.Item], args: argparse.Namespace) -> None:
    """End `list` and `stats` with a hint when `(manual)` criteria are unchecked."""
    if args.quiet:
        return
    count = len(solo_items.pending_manual(items))
    if count:
        print(f"unchecked (manual) criteria: {count} (see deskil solo pending)")


CLOSED_STATUSES = ("done", "dropped")


def _load_origin() -> tuple[Config, list[solo_items.Item], list[dict]]:
    """The items on origin's default branch and the open implementation pull requests.

    Uncommitted backlog changes of the working tree are laid over the items, except over
    an item that is done or dropped on origin. Local commits are not read. The checkout is
    not changed, and a failing fetch or gh is an error: local items never stand in.
    """
    cfg = _config()
    # pull requests first: one merged in between is then seen as closed by the fetch
    prs = solo_gh.open_impl_prs(cfg)
    solo_publish.git(cfg.root, "fetch", "origin")
    rel = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    changed = {c.path for c in solo_publish.collect_changes(cfg, [rel])}
    merged = {
        it.id: it
        for it in solo_loop.origin_items(cfg)
        if it.status in CLOSED_STATUSES or it.path.as_posix() not in changed
    }
    for it in solo_items.load_items(cfg.backlog_dir, cfg.id_prefix):
        if it.path.relative_to(cfg.root).as_posix() not in changed:
            continue
        theirs = merged.get(it.id)
        if theirs is None or theirs.status not in CLOSED_STATUSES:
            merged[it.id] = it
    items = list(merged.values())
    _warn_problems(items)
    return cfg, items, prs


def cmd_list(args: argparse.Namespace) -> int:
    pattern = _grep_arg(args)
    origin = getattr(args, "origin", False)
    if origin:
        cfg, items, prs = _load_origin()
    else:
        cfg, items = _load()
    module = _module_arg(cfg, args)
    category = _category_arg(cfg, args)
    statuses = set(args.status or ([] if args.all else ["todo", "ready"]))
    avoid = getattr(args, "avoid_open_modules", False)
    if not origin:
        prs = solo_gh.open_impl_prs(cfg) if avoid else []
    with_pr = {p["item"] for p in prs} if origin else set()
    avoided = solo_items.open_pr_modules(items, prs) if avoid else set()
    rows = []
    for it in items:
        if it.id in with_pr:
            continue
        if solo_items.is_archived(it) and not args.archived:
            continue
        if statuses and it.status not in statuses:
            continue
        if args.priority and it.priority not in args.priority:
            continue
        if args.unblocked and solo_items.blocked_by(items, it):
            continue
        if args.depends_on and args.depends_on not in it.depends:
            continue
        if not solo_items.in_module(it, module):
            continue
        if not solo_items.in_category(it, category):
            continue
        if solo_items.clashes_with(it, avoided):
            continue
        if not solo_items.matches(it, pattern):
            continue
        rows.append(it)
    rows.sort(key=lambda i: (LIST_ORDER.get(i.status, 9), i.priority or "~", i.id))
    with_modules = getattr(args, "modules", False)
    for it in rows:
        line = f"{it.id}\t{it.status}\t{it.priority or '-'}\t{it.title}"
        if with_modules:
            line += f"\t{','.join(it.modules) or '-'}"
        print(line)
    _print_pending_note(items, args)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    if args.origin:
        _, items, prs = _load_origin()
    else:
        _, items = _load()
        prs = []
    it = solo_items.find_item(items, args.id)
    # an item from origin has no file here: print the lines that were parsed
    sys.stdout.write(
        "\n".join(it.lines) if args.origin else it.path.read_text(encoding="utf-8")
    )
    blockers = solo_items.blocked_by(items, it)
    if blockers:
        print(f"\nblocked by: {', '.join(blockers)}")
    for pr in prs:
        if pr["item"] == it.id:
            print(f"\nopen pull request: #{pr['number']} {pr['url']}")
    return 0


def cmd_browse(args: argparse.Namespace) -> int:
    """Pick an item title with fzf and show it with treemd or less, then pick again.

    The loop ends when nothing is picked, or when no viewer exists (plain output).
    """
    pattern = _grep_arg(args)
    fzf = shutil.which("fzf")
    if fzf is None:
        sys.stderr.write(
            "solo: browse needs fzf (https://github.com/junegunn/fzf); "
            "showing `deskil solo list` instead\n"
        )
        cmd_list(
            argparse.Namespace(
                status=args.status,
                priority=None,
                unblocked=False,
                depends_on=None,
                module=args.module,
                category=args.category,
                grep=args.grep,
                all=False,
                archived=False,
                quiet=True,
            )
        )
        return 1
    statuses = set(args.status or ["todo", "ready"])
    module = _module_arg(_config(), args)
    category = _category_arg(_config(), args)
    last = ""
    while True:
        _, items = _load()  # reread on every round, so new items show up
        rows = sorted(
            (
                i
                for i in items
                if i.status in statuses
                and solo_items.in_module(i, module)
                and solo_items.in_category(i, category)
                and solo_items.matches(i, pattern)
            ),
            key=lambda i: (i.priority or "~", i.id),
        )
        lines = "".join(
            f"{i.id}\t{i.status}\t{i.priority or '-'}\t{i.title}\n" for i in rows
        )
        cmd = [fzf, "--delimiter", "\t", "--with-nth", "1,3,4", "--prompt", "backlog> "]
        ids = [i.id for i in rows]
        if last in ids:
            # put the cursor back on the item shown last (pos is 1-based)
            cmd += ["--bind", f"load:pos({ids.index(last) + 1})"]
        try:
            picked = subprocess.run(
                cmd, input=lines, stdout=subprocess.PIPE, text=True, check=False
            )
        except OSError as exc:
            raise SoloError(f"cannot run fzf: {exc}") from exc
        choice = picked.stdout.strip().split("\t")[0] if picked.returncode == 0 else ""
        if not choice:
            return 0  # cancelled, or no match
        path = solo_items.find_item(items, choice).path
        for viewer in ("treemd", "less"):
            found = shutil.which(viewer)
            if found:
                subprocess.run([found, str(path)], check=False)
                break
        else:
            sys.stdout.write(path.read_text(encoding="utf-8"))
            return 0  # plain output would scroll away on return
        last = choice


def cmd_board(args: argparse.Namespace) -> int:
    """Write the backlog as one static HTML page: a lane per status, a card per item."""
    cfg, items = _load()
    module = _module_arg(cfg, args)
    category = _category_arg(cfg, args)
    out = Path(args.out) if args.out else cfg.root / ".solo" / "cache" / "board.html"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        shown = [it for it in items if args.archived or not solo_items.is_archived(it)]
        out.write_text(solo_board.render(shown, module, category), encoding="utf-8")
    except OSError as exc:
        raise SoloError(f"cannot write {out}: {exc.strerror}") from exc
    print(out)
    return 0


def _print_counts(
    head: str, table: dict[str, dict[str, int]], width: int | None = None
) -> None:
    """Print one `stats` table: a count per status and a total in each row."""
    width = width or max(len(head), *(len(name) for name in table))
    print(f"{head:<{width}}" + "".join(f"{s:>8}" for s in STATUSES) + f"{'total':>7}")
    for name, row in table.items():
        print(
            f"{name:<{width}}"
            + "".join(f"{row[s]:>8}" for s in STATUSES)
            + f"{sum(row.values()):>7}"
        )


def cmd_stats(args: argparse.Namespace) -> int:
    cfg, items = _load()
    module = _module_arg(cfg, args)
    category = _category_arg(cfg, args)
    if args.by_module and not cfg.modules:
        raise SoloError("--by-module needs [modules.<name>] in .solo/config.toml")
    # a module name cannot be "-" (MODULE_NAME_RE), so that key is free for the rest
    names = [module] if module is not None else [*cfg.modules, "-"]
    by_module = {m: dict.fromkeys(STATUSES, 0) for m in names}
    rows = (*PRIORITIES, "-")
    counts = {p: dict.fromkeys(STATUSES, 0) for p in rows}
    by_category = {
        c: dict.fromkeys(STATUSES, 0) for c in (*cfg.categories, UNCATEGORIZED)
    }
    for it in items:
        if solo_items.is_archived(it) and not args.archived:
            continue
        if not solo_items.in_module(it, module):
            continue
        if not solo_items.in_category(it, category):
            continue
        if it.status in STATUSES:
            counts[it.priority if it.priority in PRIORITIES else "-"][it.status] += 1
            # an undeclared value is a `lint` error; it is counted as uncategorized here
            key = it.category if it.category in cfg.categories else UNCATEGORIZED
            by_category[key][it.status] += 1
            # an item counts in each of its modules, so the rows can exceed the total
            declared = set(it.modules) & cfg.modules.keys()
            for name in declared or {"-"}:
                if name in by_module:
                    by_module[name][it.status] += 1
    width = len("priority")
    _print_counts("priority", counts, width)
    totals = [sum(r[s] for r in counts.values()) for s in STATUSES]
    print(
        f"{'total':<{width}}" + "".join(f"{n:>8}" for n in totals) + f"{sum(totals):>7}"
    )
    # The per-category table is for backlogs that use categories: without any it would be
    # one "uncategorized" row that repeats the total.
    if category is not None or any(i.category for i in items):
        print()
        _print_counts("category", by_category)
    if args.by_module:
        print()
        _print_counts("module", by_module)
    _print_pending_note(items, args)
    return 0


def _depends_text(
    it: solo_items.Item, items: list[solo_items.Item], deps: list[str]
) -> str:
    """The new file text for `deps`; raises when the lint checks would fail."""
    problems = solo_lint.new_depends_problems(it.id, deps, items)
    if problems:
        raise SoloError("; ".join(problems))
    return solo_items.set_depends(it, deps)


def _write(path: Path, text: str) -> None:
    """Write an item file; a symlink is refused so that nothing outside the backlog changes."""
    try:
        write_atomic(path, text, follow_symlinks=False)
    except OSError as exc:
        raise SoloError(f"cannot write {path}: {exc.strerror}") from exc


BACKLOG_LOCK_TIMEOUT = 60


def _locked(
    command: Callable[[argparse.Namespace], int],
) -> Callable[[argparse.Namespace], int]:
    """Run a command that rewrites items alone, so that concurrent ones do not lose changes.

    An item is read, changed and written back as a whole file; agents run such commands in
    parallel. The lock is shared by all worktrees of the repository.
    """

    @functools.wraps(command)
    def wrapper(args: argparse.Namespace) -> int:
        cfg = _config()
        res = solo_publish.git(cfg.root, "rev-parse", "--git-common-dir", check=False)
        common = res.stdout.decode(errors="surrogateescape").rstrip("\n")
        if res.returncode == 0 and common:
            path = cfg.root / common / "solo" / "backlog.lock"
        else:
            path = cfg.root / ".solo" / "cache" / "backlog.lock"
        try:
            with file_lock(path, BACKLOG_LOCK_TIMEOUT):
                return command(args)
        except TimeoutError as exc:
            raise SoloError(str(exc)) from exc

    return wrapper


@_locked
def cmd_depend(args: argparse.Namespace) -> int:
    cfg, items = _load()
    it = solo_items.find_item(items, args.id)
    given = solo_items.parse_depends_arg(args.dep, cfg.id_prefix)
    if len(given) != 1:
        raise SoloError("depend takes exactly one item id")
    dep = given[0]
    if args.action == "add":
        deps = list(dict.fromkeys([*it.depends, dep]))
    else:
        if dep not in it.depends:
            raise SoloError(f"{it.id} does not depend on {dep}")
        deps = [d for d in it.depends if d != dep]
    _write(it.path, _depends_text(it, items, deps))
    print(f"{it.id}: depends {args.action} {dep}")
    return 0


@_locked
def cmd_set(args: argparse.Namespace) -> int:
    cfg, items = _load()
    it = solo_items.find_item(items, args.id)
    if args.key == "depends":
        deps = solo_items.parse_depends_arg(args.value, cfg.id_prefix)
        _write(it.path, _depends_text(it, items, deps))
        print(f"{it.id}: {args.key} set")
        return 0
    if args.key == "modules":
        if args.value.strip().startswith("["):
            raise SoloError(
                "modules takes comma separated names, not an array: use `a,b`"
            )
        names = list(
            dict.fromkeys(v.strip() for v in args.value.split(",") if v.strip())
        )
        unknown = [n for n in names if n not in cfg.modules]
        if unknown:
            declared = ", ".join(cfg.modules) or "none"
            raise SoloError(
                f"unknown module: {', '.join(unknown)} (declared: {declared})"
            )
        if not names and "modules" not in it.meta_lines:
            print(f"{it.id}: no modules to remove")
            return 0
        _write(it.path, solo_items.set_modules(it, names))
        print(f"{it.id}: modules {'set' if names else 'removed'}")
        return 0
    if args.key == "category" and args.value == "":
        # An empty value removes the category: the item is uncategorized again.
        if "category" not in it.meta_lines:
            print(f"{it.id}: no category to remove")
            return 0
        text = solo_items.unset_category(it)
        _write(it.path, text)
        print(f"{it.id}: category removed")
        return 0
    if args.key == "category" and args.value not in cfg.categories:
        raise SoloError(
            f"unknown category: {args.value} (declared: {', '.join(cfg.categories)})"
        )
    text = solo_items.set_field(it, args.key, args.value, datetime.date.today())
    _write(it.path, text)
    if (
        args.key == "status"
        and args.value in ("todo", "ready")
        and solo_items.is_archived(it)
    ):
        os.replace(it.path, it.path.parent.parent / it.path.name)  # back from archive/
    print(f"{it.id}: {args.key} set")
    return 0


@_locked
def cmd_archive(args: argparse.Namespace) -> int:
    cfg, items = _load(warn=False)
    today = datetime.date.today()
    moved = []
    for it in items:
        if solo_items.is_archived(it) or it.status not in ("done", "dropped"):
            continue
        if args.older_than is not None:
            closed = solo_items.closed_date(it)
            if closed is None or (today - closed).days < args.older_than:
                continue
        dest = cfg.backlog_dir / solo_items.ARCHIVE_DIR
        dest.mkdir(exist_ok=True)
        os.replace(it.path, dest / it.path.name)
        moved.append(it.id)
    print(f"archived: {', '.join(moved) if moved else 'none'}")
    return 0


@_locked
def cmd_check(args: argparse.Namespace) -> int:
    _, items = _load()
    it = solo_items.find_item(items, args.id)
    # one write at the end: a bad number changes nothing
    for number in args.number:
        text = solo_items.check_criterion(it, number)
        it = solo_items.parse_item(it.path, text)
    _write(it.path, text)
    print(f"{it.id}: criterion {', '.join(map(str, args.number))} checked")
    return 0


def cmd_pending(args: argparse.Namespace) -> int:
    _, items = _load()
    for it, c in solo_items.pending_manual(items):
        print(f"{it.id}\t{c.index}\t{c.text}")
    return 0


def cmd_lint(args: argparse.Namespace) -> int:
    root = find_root(Path.cwd())
    problems = solo_lint.config_lint(root)
    if not problems:
        cfg, items = _load(warn=False)
        problems = solo_lint.lint(root, cfg, items)
    for line in problems:
        print(line)
    return 1 if problems else 0


COMMANDS["lint"] = cmd_lint


def cmd_schema(args: argparse.Namespace) -> int:
    # No project is read: the schema describes what this version of deskil accepts.
    print(json.dumps(config_schema(), indent=2))
    return 0


COMMANDS["schema"] = cmd_schema


def _item_modules(cfg: Config, item_id: str | None) -> list[str]:
    """The modules of the item `item_id`, or of the item whose branch is checked out.

    `[]` when no item is named and the checked-out branch is not an item branch.
    """
    if item_id is None and not cfg.modules:
        return []
    items = solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    if item_id is not None:
        return solo_items.find_item(items, item_id).modules
    try:
        branch = solo_branch.current_branch(cfg)
    except SoloError:
        return []
    m = solo_gh.item_branch_re(cfg).fullmatch(branch)
    found = [i for i in items if m and i.id == m.group("id")]
    return found[0].modules if found else []


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _config()
    runs = check_runs(cfg, args.name, _item_modules(cfg, args.item))
    if not runs:
        sys.stderr.write(f"solo: {args.name} is not configured, skipped\n")
        return 0
    for argv, cwd in runs:
        if not Path(cwd).is_dir():
            raise SoloError(f"the directory of the module does not exist: {cwd}")
        try:
            code = subprocess.run(argv, cwd=cwd, check=False).returncode
        except OSError as exc:
            raise SoloError(f"cannot run {argv[0]}: {exc}") from exc
        if code != 0:
            return code
    return 0


COMMANDS["run"] = cmd_run


def _note_unpublished_commits(cfg: Config) -> None:
    """Say which local commits with backlog or config changes `publish` leaves behind."""
    try:
        commits = solo_branch.unpublished_backlog_commits(cfg)
    except SoloError as exc:
        sys.stderr.write(f"solo: warning: could not check the local commits: {exc}\n")
        return
    if commits:
        print(
            "note: these local commits change the backlog or the config and are not "
            "carried (publish takes uncommitted changes only):"
        )
        for line in solo_branch.shortened(commits):
            print(f"  {line}")
        print("get them onto origin (for example through a pull request) or drop them")
        sys.stdout.flush()


def cmd_publish(args: argparse.Namespace) -> int:
    cfg = _config()
    # before publishing: the note is needed even when there is nothing uncommitted to carry
    _note_unpublished_commits(cfg)
    try:
        result = solo_publish.publish(
            cfg, args.include or [], args.title, datetime.datetime.now()
        )
    except solo_publish.PublishConflict as exc:
        sys.stderr.write(f"solo: {exc}\n")
        return 3
    print(f"merged: {result.pr_url} ({len(result.files)} file(s))")
    if result.unrestored:
        print(
            f"note: updating your working tree failed ({result.sync_note}) and these "
            "published changes could not be written back to it (they are in the merged "
            f"pull request): {solo_publish.join_names(result.unrestored)}"
        )
    elif not result.synced:
        why = f" ({result.sync_note})" if result.sync_note else ""
        print(f"note: your working tree still shows the published changes{why}")
    if not result.synced:
        print(
            "note: they are already merged, so do not publish them again; before "
            "updating this checkout, discard them at these paths only (keep your other "
            f"uncommitted work): {solo_publish.join_names(result.files)}"
        )
    return 0


COMMANDS["publish"] = cmd_publish


def cmd_push(args: argparse.Namespace) -> int:
    print(f"pushed: {solo_branch.push_current_branch(_config())}")
    return 0


COMMANDS["push"] = cmd_push


def cmd_status(args: argparse.Namespace) -> int:
    print("\n".join(solo_branch.status_lines(_config())))
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    print(solo_branch.sync_default(_config()))
    return 0


def cmd_security_signals(args: argparse.Namespace) -> int:
    cfg = _config()
    modules = _item_modules(cfg, args.item)
    print("\n".join(solo_security.collect(cfg, modules).report(args.mode)))
    return 0


def cmd_review_signals(args: argparse.Namespace) -> int:
    cfg = _config()
    if args.run is not None:
        cfg = solo_loop.effective_config(cfg, solo_loop.load_run(cfg, args.run))
    lines = solo_security.review_report(cfg)
    if args.run is not None:
        # before printing: a `skip` that could not be recorded must not be reported
        _record_verdict(cfg, lines[-1].startswith("skip:"), args.run)
    print("\n".join(lines))
    return 0


def _record_verdict(cfg: Config, skip: bool, run_id: str) -> None:
    """Record a `skip` for the item of the checked-out branch; a `run` drops its record."""
    try:
        branch = solo_branch.current_branch(cfg)
    except SoloError:
        if skip:
            raise
        return  # no item to drop a record of
    match = solo_gh.item_branch_re(cfg).match(branch)
    if match is None:
        if skip:
            raise SoloError(
                f"cannot record the skip: {branch} is not an item branch of this project"
            )
        return
    if skip:
        solo_loop.record_review(cfg, match["id"], "skip", run_id)
    else:
        solo_loop.clear_review(cfg, match["id"], run_id)


def cmd_diff(args: argparse.Namespace) -> int:
    print(solo_security.change_diff(_config()), end="")
    return 0


def cmd_branch(args: argparse.Namespace) -> int:
    print(f"branch: {solo_branch.create_branch(_config(), args.id)}")
    return 0


def cmd_commit(args: argparse.Namespace) -> int:
    sha = solo_branch.squash_commit(
        _config(), Path(args.message_file), follow_up=args.follow_up
    )
    print(f"committed: {sha[:7]}")
    return 0


def cmd_pr(args: argparse.Namespace) -> int:
    url = solo_branch.create_pr(
        _config(), args.id, Path(args.title_file), Path(args.body_file)
    )
    print(url)
    return 0


def cmd_prs(args: argparse.Namespace) -> int:
    cfg = _config()
    if args.close is not None:
        solo_branch.close_pr(cfg, args.id, args.close)
        print(f"closed: #{args.close}")
        return 0
    print("\n".join(solo_branch.list_prs(cfg, args.id)))
    return 0


def _flow_runs_dir(cfg: Config) -> Path:
    """Where `deskil flow` keeps its runs before the project has `.solo/config.toml`."""
    res = solo_publish.git(cfg.root, "rev-parse", "--show-toplevel", check=False)
    top = res.stdout.decode().strip()
    return Path(top if res.returncode == 0 and top else cfg.root) / ".flow" / "runs"


def adopt_run(cfg: Config, run_id: str) -> Path:
    """Move a flow run from `.flow/runs` to the solo state directory; return the new place.

    `solo:init` starts its run before `.solo/config.toml` exists, so the run is in `.flow/runs`;
    once the config is written, `deskil flow` looks in the solo state directory instead.
    Nothing is overwritten: if the run is missing or the destination has it, nothing moves.
    """
    solo_loop.check_run_id(run_id)
    source = _flow_runs_dir(cfg)
    dest = solo_loop.state_dir(cfg)
    record = f"{run_id}.json"
    if not (source / record).is_file():
        raise SoloError(f"run not found: {run_id} (looked in {source})")
    names = [n for n in (record, run_id) if (source / n).exists()]
    for name in names:
        if (dest / name).exists():
            raise SoloError(f"already exists: {dest / name}")
    dest.mkdir(parents=True, exist_ok=True)
    # The output directory first, the record last: the record is what makes the run findable.
    for name in sorted(names, key=lambda n: n == record):
        shutil.move(str(source / name), str(dest / name))
    (source / f"{run_id}.lock").unlink(missing_ok=True)
    return dest


def cmd_adopt_run(args: argparse.Namespace) -> int:
    print(f"adopted: {args.run_id} -> {adopt_run(_config(), args.run_id)}")
    return 0


def cmd_rejected(args: argparse.Namespace) -> int:
    removed = solo_branch.remove_rejected(_config(), args.ids)
    print("removed: " + ", ".join(removed))
    return 0


def cmd_wiki(args: argparse.Namespace) -> int:
    cfg = _config()
    if args.wiki_command == "sync":
        state = solo_wiki.sync(cfg)
        if state is None:
            print(f"wiki missing {solo_wiki.wiki_web_url(cfg)}")
        else:
            print(
                f"wiki ready {state.branch} baseline={(state.baseline or 'none')[:7]}"
            )
        return 0
    if args.wiki_command == "changed":
        state = solo_wiki.sync(cfg)
        baseline = state.baseline if state else None
        print("\n".join(solo_wiki.changed_sources(cfg, baseline)))
        return 0
    if args.wiki_command == "pages":
        for name, managed in solo_wiki.list_pages(cfg):
            print(f"{name}\t{'managed' if managed else 'manual'}")
        return 0
    if args.wiki_command == "commit":
        print(f"committed: {solo_wiki.commit(cfg, Path(args.message_file))}")
        return 0
    if args.wiki_command == "adopt":
        solo_wiki.adopt(cfg, args.page)
        print(f"adopted: {args.page}")
        return 0
    if args.wiki_command == "diff":
        print(solo_wiki.diff_text(cfg))
        return 0
    if args.wiki_command == "push":
        print(f"pushed: {solo_wiki.push(cfg)}")
        return 0
    if args.wiki_command == "enabled":
        if not solo_wiki.wiki_enabled(cfg):
            print("no")
        else:
            reason = solo_wiki.unclean_reason(cfg)
            print(f"no: {reason}" if reason else "yes")
        return 0
    raise AssertionError(args.wiki_command)


COMMANDS.update(
    {
        "wiki": cmd_wiki,
        "status": cmd_status,
        "sync": cmd_sync,
        "branch": cmd_branch,
        "security-signals": cmd_security_signals,
        "review-signals": cmd_review_signals,
        "diff": cmd_diff,
        "commit": cmd_commit,
        "pr": cmd_pr,
        "prs": cmd_prs,
        "rejected": cmd_rejected,
        "adopt-run": cmd_adopt_run,
    }
)


def cmd_areas(args: argparse.Namespace) -> int:
    cfg = _config()
    if args.areas_command == "build":
        data = solo_areas.build(cfg, args.paths)
        files = sum(len(a.files) for a in data.areas)
        kinds: dict[str, int] = {}
        for a in data.areas:
            kinds[a.kind] = kinds.get(a.kind, 0) + 1
        print(f"areas: {len(data.areas)} ({files} files)")
        print(", ".join(f"{k}: {n}" for k, n in sorted(kinds.items())))
        return 0
    if args.areas_command == "next":
        print(solo_areas.next_area(cfg))
        return 0
    if args.areas_command == "done":
        print(solo_areas.finish(cfg, "done"))
        return 0
    if args.areas_command == "skip":
        reason = args.reason
        if args.reason_file is not None:
            reason = solo_loop.read_reason_file(cfg, Path(args.reason_file))
        print(solo_areas.finish(cfg, "skipped", reason))
        return 0
    if args.areas_command == "check":
        ok, message = solo_areas.check(cfg)
        print(message)
        return 0 if ok else 1
    if args.areas_command == "report":
        print(solo_areas.report(cfg))
        return 0
    raise AssertionError(args.areas_command)


COMMANDS["areas"] = cmd_areas


def cmd_loop(args: argparse.Namespace) -> int:
    cfg = _config()
    if args.loop_command == "start":
        run = solo_loop.start_run(
            cfg,
            datetime.datetime.now(),
            args.overrides,
            args.category,
            args.flow_run,
        )
        print(f"run: {run.id}")
        if run.deadline:
            print(f"deadline: {solo_loop.format_deadline(run.deadline)}")
        return 0
    if args.loop_command == "next":
        run_id = solo_loop.load_run(cfg, args.run).id
        with solo_loop.record_lock(cfg, run_id):
            run = solo_loop.load_run(cfg, run_id)
            ids, message = solo_loop.next_wave(
                cfg, run, time.time(), module=_module_arg(cfg, args)
            )
        print("\n".join(f"next {i}" for i in ids) if ids else f"stop {message}")
        return 0
    if args.loop_command == "fail":
        reason = args.reason
        if args.reason_file:
            reason = solo_loop.read_fail_reason_file(cfg, Path(args.reason_file))
        print(
            solo_loop.fail_item(cfg, args.id, reason, args.run, datetime.datetime.now())
        )
        return 0
    if args.loop_command == "note":
        text = solo_loop.read_note_file(cfg, Path(args.file))
        solo_loop.add_note(cfg, args.id, args.kind, text, args.run)
        print(f"noted {args.id} ({args.kind})")
        return 0
    if args.loop_command == "report":
        print(solo_loop.report(cfg, solo_loop.load_run(cfg, args.run)))
        return 0
    if args.loop_command == "mode":
        print(solo_loop.load_run(cfg, args.run).merge_mode)
        return 0
    if args.loop_command == "review-state":
        solo_branch.check_item_id(cfg, args.id)
        if args.reviewed:
            solo_loop.record_review(cfg, args.id, "reviewed", args.run)
        state = solo_loop.load_run(cfg, args.run).reviews.get(args.id)
        print(state if state in solo_loop.REVIEW_STATES else "unreviewed")
        return 0
    if args.loop_command == "finish":
        print(solo_loop.finish(cfg))
        return 0
    if args.loop_command == "worktree":
        if args.worktree_command == "add":
            path = solo_loop.add_worktree(cfg, args.id, args.run)
            print(f"worktree: {path}")
        else:
            print(solo_loop.remove_worktree(cfg, args.id, args.run))
        return 0
    raise AssertionError(args.loop_command)


COMMANDS["loop"] = cmd_loop


def cmd_statusline(args: argparse.Namespace) -> int:
    """Save the rate limits from the status line input, then run the wrapped command (if any)."""
    text = sys.stdin.read()
    solo_loop.save_rate_limits(text, time.time())
    cmd = [c for c in (args.cmd or [])]
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        return 0
    try:
        return subprocess.run(cmd, input=text, text=True, check=False).returncode
    except OSError as exc:
        sys.stderr.write(f"solo: cannot run {cmd[0]}: {exc}\n")
        return 1


COMMANDS["statusline"] = cmd_statusline


def cmd_doctor(args: argparse.Namespace) -> int:
    problems, warnings = solo_doctor.check()
    for line in warnings:
        print(line)
    for line in problems:
        print(line)
    return 1 if problems else 0


COMMANDS["doctor"] = cmd_doctor


def cmd_merge(args: argparse.Namespace) -> int:
    cfg = _config()
    try:
        url = solo_merge.merge(cfg, args.id, args.run, check_only=args.check_only)
    except solo_merge.MergeRefused as exc:
        print(exc)  # `refused: <reason>`, first line of the output
        return 1
    print(f"{'checked' if args.check_only else 'merged'}: {url}")
    return 0


COMMANDS["merge"] = cmd_merge
COMMANDS.update(
    {
        "archive": cmd_archive,
        "set": cmd_set,
        "depend": cmd_depend,
        "check": cmd_check,
        "pending": cmd_pending,
    }
)
COMMANDS.update(
    {
        "list": cmd_list,
        "show": cmd_show,
        "stats": cmd_stats,
        "browse": cmd_browse,
        "board": cmd_board,
    }
)


def _build_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description="solo development tools")
    parser.add_argument("--version", action="version", version=f"solo {VERSION}")
    parser.add_argument(
        "-C",
        dest="directory",
        metavar="DIR",
        help="run as if started in DIR, a project root of this repository (an item worktree)",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    sub.add_parser("next-id", help="print the next free item id")
    p = sub.add_parser(
        "new",
        help="create an item with the next id and print the id",
        description=(
            "Create `<ID>.md` (status todo) with the next free id, never "
            "overwriting a file, and print the id. The body is a template in the "
            "language of docs.language; write it afterwards with Edit. "
            "--depends is checked like `lint` (missing item, cycle); on an error "
            "no file is created. --title must not contain a single quote or a newline."
        ),
    )
    p.add_argument("--title", required=True)
    p.add_argument("--priority", choices=PRIORITIES, default="P2")
    p.add_argument("--depends", metavar="IDS", help="comma separated item ids")
    p.add_argument(
        "--category", metavar="NAME", help="the category of the item (see [categories])"
    )
    p = sub.add_parser("list", help="list items (todo and ready by default)")
    p.add_argument("--grep", action="append", metavar="PATTERN", help=GREP_HELP)
    p.add_argument("--module", metavar="NAME", help=MODULE_HELP)
    p.add_argument("--category", metavar="NAME", help=CATEGORY_HELP)
    p.add_argument(
        "--modules",
        action="store_true",
        help="add a column with the modules of each item, comma separated (- when it has none)",
    )
    p.add_argument("--status", action="append", choices=STATUSES)
    p.add_argument("--priority", action="append", choices=PRIORITIES)
    p.add_argument("--unblocked", action="store_true", help="hide blocked items")
    p.add_argument(
        "--avoid-open-modules",
        action="store_true",
        help="hide items of the modules that the items of open implementation pull requests belong to",
    )
    p.add_argument("--depends-on", metavar="ID", help="items that depend on ID")
    p.add_argument(
        "--origin",
        action="store_true",
        help=ORIGIN_HELP
        + "; items with an open implementation pull request are hidden",
    )
    p.add_argument("--all", action="store_true", help="include done and dropped")
    p.add_argument(
        "--archived",
        action="store_true",
        help="also list the items in archive/ (by default they are left out)",
    )
    p.add_argument(
        "--quiet", action="store_true", help="omit the unchecked (manual) note"
    )
    p = sub.add_parser(
        "browse",
        help="pick an item title with fzf and read it (treemd, less or plain)",
        description=(
            "Pick an item from a list of titles with fzf and show it with treemd "
            "(or less, or plain output), then returns to fzf until nothing is picked "
            "(plain output ends after one item). Todo and ready items by default, ordered "
            "by priority and id. Without fzf it prints `list` and exits non-zero."
        ),
    )
    p.add_argument("--status", action="append", choices=STATUSES)
    p.add_argument("--grep", action="append", metavar="PATTERN", help=GREP_HELP)
    p.add_argument("--module", metavar="NAME", help=MODULE_HELP)
    p.add_argument("--category", metavar="NAME", help=CATEGORY_HELP)
    p = sub.add_parser(
        "board",
        help="write the backlog as an HTML page, one lane per status",
        description=(
            "Write one static HTML page with a lane per status (todo, ready, done, "
            "dropped) and a card per item (id, title, priority). Clicking a card shows "
            "the item text; blocked items show the blocking ids; done and dropped are "
            "collapsed. Items in archive/ are left out unless --archived is given. "
            "Prints the path it wrote."
        ),
    )
    p.add_argument(
        "--archived",
        action="store_true",
        help="also draw the items in archive/ (by default they are left out)",
    )
    p.add_argument("--module", metavar="NAME", help=MODULE_HELP)
    p.add_argument("--category", metavar="NAME", help=CATEGORY_HELP)
    p.add_argument(
        "--out",
        metavar="PATH",
        help="output file (default: .solo/cache/board.html under the project root)",
    )
    p = sub.add_parser("show", help="show one item")
    p.add_argument("id")
    p.add_argument(
        "--origin",
        action="store_true",
        help=ORIGIN_HELP + "; open implementation pull requests are printed",
    )
    p = sub.add_parser(
        "set",
        help="set one front matter key of an item",
        description=(
            "Set one front matter key of an item. For `depends`, pass comma "
            "separated ids (for example `B-100,B-101`), not an array; the value "
            "replaces all dependencies and is checked like `lint` does. To add or "
            "remove one dependency, use `deskil solo depend <ID> add|remove <DEP>`. "
            "For `modules`, pass comma separated names declared in [modules.<name>]; "
            "an empty value removes the key."
        ),
    )
    p.add_argument("id")
    p.add_argument("key")
    p.add_argument("value")
    p = sub.add_parser(
        "depend",
        help="add or remove one dependency of an item",
        description=(
            "Add or remove one dependency, keeping the others. The result is "
            "checked like `lint` does (missing item, itself, cycle); on an error "
            "nothing is written. Removing the last one removes the `depends` key."
        ),
    )
    p.add_argument("id")
    p.add_argument("action", choices=("add", "remove"))
    p.add_argument("dep")
    p = sub.add_parser(
        "archive",
        help="move done and dropped items to <backlog_dir>/archive/",
        description=(
            "Move done and dropped items to archive/ under the backlog directory. "
            "show, next-id, depends and lint still read archive/; list and board read it "
            "only with --archived. "
            "Setting an archived item to todo or ready moves it back."
        ),
    )
    p.add_argument(
        "--older-than",
        type=int,
        metavar="DAYS",
        help="only items closed at least DAYS days ago",
    )
    p = sub.add_parser("check", help="mark acceptance criteria")
    p.add_argument("id")
    p.add_argument("number", type=int, nargs="+")
    p = sub.add_parser(
        "publish",
        help="carry backlog changes to the default branch through a merged PR",
        description=(
            "Carry backlog changes to the default branch. This opens a pull request, "
            "merges it (the method is `[loop] merge_method` in the config, `squash` by "
            "default) and deletes the work branch. It does not stop at the pull request. "
            "On success it prints `merged: <url>`; if the merge fails it prints an error "
            "with the PR URL instead. It carries the backlog directory, "
            "`.solo/config.toml` and `docs/attack-surface.md`; add other files with `--include`, "
            "except those under `[security] protected_paths` of the default branch. "
            "A change of a setting is refused (it needs a pull request made by hand), "
            "except of `docs.language`, `categories.names`, `project.default_parallel` "
            "and the loop's limits (`max_items`, `max_open_prs`, `parallel`, "
            "`max_consecutive_failures`, `min_remaining_5h`, `min_remaining_weekly`)."
        ),
    )
    p.add_argument(
        "--include", action="append", metavar="PATH", help="also carry this file"
    )
    p.add_argument(
        "--title",
        default=None,
        help="the commit and PR title (default: `solo: update backlog` with the counts)",
    )
    p = sub.add_parser("wiki", help="keep the project's wiki up to date")
    wsub = p.add_subparsers(
        dest="wiki_command", metavar="<wiki command>", required=True
    )
    wsub.add_parser("sync", help="clone or update the wiki clone")
    wsub.add_parser("changed", help="source files changed since the baseline")
    wsub.add_parser("pages", help="the pages of the wiki and whether solo manages them")
    q = wsub.add_parser("commit", help="check and commit the changed pages")
    q.add_argument("--message-file", required=True, metavar="F")
    q = wsub.add_parser("adopt", help="make a hand-written page a managed one")
    q.add_argument("page")
    wsub.add_parser("diff", help="what push would publish")
    wsub.add_parser("push", help="publish the committed pages (never forced)")
    wsub.add_parser(
        "enabled",
        help="whether the loop updates the wiki (loop.update_wiki, clean checkout)",
    )
    sub.add_parser("status", help="changed files: backlog changes and the rest")
    sub.add_parser(
        "sync",
        help="fast-forward the checkout to origin's default branch (or change nothing)",
    )
    p = sub.add_parser(
        "security-signals",
        help="signals that decide whether the security review runs (last line: run or skip)",
    )
    p.add_argument("--mode", choices=("interactive", "loop"), default="interactive")
    p.add_argument("--item", metavar="ID", help=ITEM_HELP)
    p = sub.add_parser(
        "review-signals",
        help="whether the loop runs an independent review of the change (last line: run or skip)",
    )
    p.add_argument(
        "--run",
        metavar="ID",
        help=(
            "apply the overrides of this loop run, and record a skip for the item of "
            "the checked-out branch (a run verdict drops its record)"
        ),
    )
    sub.add_parser(
        "diff",
        help="the whole change of the checked-out branch against origin's default branch (untracked files too; ignored files and the backlog not)",
    )
    p = sub.add_parser(
        "branch",
        help="cut solo/<ID>[-N] from the default branch (refuses uncommitted changes outside the backlog)",
    )
    p.add_argument("id")
    p = sub.add_parser("commit", help="squash the item branch into one commit")
    p.add_argument("--message-file", required=True, metavar="F")
    p.add_argument(
        "--follow-up",
        action="store_true",
        help="keep the commits and add the changes as one more commit (push it with `push`)",
    )
    p = sub.add_parser("pr", help="push the item branch and open its pull request")
    p.add_argument("id")
    p.add_argument("--title-file", required=True, metavar="F")
    p.add_argument("--body-file", required=True, metavar="F")
    p = sub.add_parser(
        "prs", help="list (or --close) the open pull requests of an item"
    )
    p.add_argument("id")
    p.add_argument("--close", type=int, metavar="N")
    p = sub.add_parser(
        "adopt-run",
        help="move a flow run from .flow/runs to the solo state directory",
        description=(
            "Move a flow run that was started before `.solo/config.toml` existed "
            "(`solo:init`) from `.flow/runs` to the solo state directory, where "
            "`deskil flow` looks once the config is written. Nothing is overwritten."
        ),
    )
    p.add_argument("run_id")
    p = sub.add_parser("rejected", help="the rejected review findings")
    rsub = p.add_subparsers(dest="rejected_command", metavar="<command>", required=True)
    q = rsub.add_parser("remove", help="remove processed rejected/<ID>.md files")
    q.add_argument("ids", nargs="+", metavar="ID")
    sub.add_parser(
        "push", help="push the current item branch (solo/<ID>[-N]) to origin"
    )
    p = sub.add_parser(
        "areas",
        help="the review areas of full-review (.solo/cache/full-review-areas.toml)",
        description=(
            "Walk through the review areas of `full-review` one at a time. `build` splits "
            "the tracked files into areas (kind by path pattern) and empties the notes file "
            "(.solo/cache/full-review-notes.md); `next` opens the next area "
            "and lists its files; `done` (or `skip --reason-file`) closes it; `check` exits "
            "non-zero while an area is left; `report` lists what was read, what was not "
            "(with reasons) and the unclassified files."
        ),
    )
    asub = p.add_subparsers(
        dest="areas_command", metavar="<areas command>", required=True
    )
    q = asub.add_parser("build", help="make the area list, empty the notes")
    q.add_argument(
        "paths", nargs="*", metavar="PATH", help="only the files under these paths"
    )
    asub.add_parser("next", help="open the next area (or show the open one)")
    asub.add_parser("done", help="close the open area as read")
    q = asub.add_parser("skip", help="close the open area as not read")
    why = q.add_mutually_exclusive_group(required=True)
    why.add_argument("--reason", help="the reason, as text (not for text from an AI)")
    why.add_argument(
        "--reason-file", metavar="PATH", help="read the reason from a file"
    )
    asub.add_parser("check", help="exit 1 while an area is left")
    asub.add_parser("report", help="read, not read (with reasons) and unclassified")
    p = sub.add_parser("loop", help="the unattended implement-and-merge loop")
    lsub = p.add_subparsers(
        dest="loop_command", metavar="<loop command>", required=True
    )
    q = lsub.add_parser(
        "start",
        help="create a run record (refuses on unpublished backlog or config changes)",
    )
    q.add_argument(
        "--category",
        metavar="NAME",
        help="pick only the items of this category in this run (see [categories])",
    )
    q.add_argument(
        "--flow-run",
        metavar="ID",
        help="the flow run that drives the loop: every --run also accepts this id",
    )
    q.add_argument(
        "overrides",
        nargs="*",
        metavar="key=value",
        help=(
            f"numeric [loop] values for this run only ({', '.join(LOOP_INT_RANGES)}), "
            "merge=auto or merge=never (auto needs loop.allow_merge_override when the "
            'config says "never"), '
            "and max_minutes=N or until=HH:MM (local time) to start no item after that"
        ),
    )
    q = lsub.add_parser(
        "next",
        help="print `next <ID>` lines (the items to work on together) or `stop <code>: <message>`",
    )
    q.add_argument("--run", metavar="ID", help="default: the latest run")
    q.add_argument("--module", metavar="NAME", help="only pick items of this module")
    q = lsub.add_parser(
        "fail", help="give up on an item: draft PR, back to todo, record"
    )
    q.add_argument("id")
    why = q.add_mutually_exclusive_group()
    why.add_argument("--reason", help="the reason, as text (not for text from an AI)")
    why.add_argument(
        "--reason-file", metavar="PATH", help="read the reason from a file"
    )
    q.add_argument("--run", metavar="ID", help="default: the latest run")
    q = lsub.add_parser(
        "note", help="record something noticed while working on an item"
    )
    q.add_argument("id")
    q.add_argument("--kind", required=True, choices=solo_loop.NOTE_KINDS)
    q.add_argument(
        "--file", required=True, metavar="PATH", help="read the note text from a file"
    )
    q.add_argument("--run", metavar="ID", help="default: the latest run")
    q = lsub.add_parser(
        "review-state",
        help="print `reviewed`, `skip` or `unreviewed`: `merge --run` refuses the last",
    )
    q.add_argument("id")
    q.add_argument("--run", metavar="ID", required=True)
    q.add_argument(
        "--reviewed",
        action="store_true",
        help="record first that the independent review of the item was done",
    )
    q = lsub.add_parser("report", help="print what a run did")
    q.add_argument("--run", metavar="ID", help="default: the latest run")
    q = lsub.add_parser(
        "mode", help="print `merge` or `handoff`: what the run does with a checked PR"
    )
    q.add_argument("--run", metavar="ID", help="default: the latest run")
    lsub.add_parser(
        "finish",
        help=(
            "bring the checkout to origin's default branch (leaving an item branch), "
            "or change nothing"
        ),
    )
    q = lsub.add_parser("worktree", help="the worktree of one item of a run")
    tsub = q.add_subparsers(
        dest="worktree_command", metavar="<worktree command>", required=True
    )
    for name, text in (
        ("add", "make it at origin's default branch and print `worktree: <path>`"),
        ("remove", "save uncommitted work as a WIP commit, then remove it"),
    ):
        w = tsub.add_parser(name, help=text)
        w.add_argument("id")
        w.add_argument("--run", metavar="ID", required=True)
    p = sub.add_parser(
        "statusline", help="save the rate limits from the status line input"
    )
    p.add_argument(
        "cmd", nargs=argparse.REMAINDER, help="-- <command>: the status line to wrap"
    )
    sub.add_parser(
        "doctor",
        help="check the versions of gh and git and the OS (exit 1 when one is not usable)",
    )
    p = sub.add_parser(
        "merge", help="merge an implementation PR if every condition holds"
    )
    p.add_argument("id")
    p.add_argument(
        "--run", metavar="ID", help="the loop run to update (default: the latest)"
    )
    p.add_argument(
        "--check-only",
        action="store_true",
        help="check the conditions without merging (success is recorded only with --run)",
    )
    p = sub.add_parser(
        "run",
        help="run the configured build, test or lint command",
        description=(
            "Run the build, test or lint command of `[commands]`. For an item with "
            "`modules`, test and lint run the command of each module that declares one, "
            "in the path of that module (a module without one uses `[commands]`, once)."
        ),
    )
    p.add_argument("name", choices=COMMAND_NAMES)
    p.add_argument("--item", metavar="ID", help=ITEM_HELP)
    sub.add_parser("lint", help="check the items and the config")
    sub.add_parser("schema", help="print the JSON Schema of .solo/config.toml")
    sub.add_parser("pending", help="unchecked (manual) criteria of done items")
    p = sub.add_parser(
        "stats",
        help="count items per status and priority (archive/ is not counted by default)",
    )
    p.add_argument("--module", metavar="NAME", help=MODULE_HELP)
    p.add_argument("--category", metavar="NAME", help=CATEGORY_HELP)
    p.add_argument(
        "--archived",
        action="store_true",
        help="also count the items in archive/ (by default they are left out)",
    )
    p.add_argument(
        "--by-module",
        action="store_true",
        help="add a table of counts per module and status (an item with several "
        "modules is counted in each of them)",
    )
    p.add_argument(
        "--quiet", action="store_true", help="omit the unchecked (manual) note"
    )
    return parser


def _git_common_dir(directory: Path) -> Path | None:
    """The git directory shared by all worktrees of the repository around `directory`."""
    try:
        res = solo_publish.git(directory, "rev-parse", "--git-common-dir", check=False)
    except SoloError:
        return None
    out = res.stdout.decode().strip()
    return (directory / out).resolve() if res.returncode == 0 and out else None


def main(argv: list[str] | None = None, prog: str = "deskil solo") -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _build_parser(prog)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse exits on --version, -h and usage errors
        return exc.code if isinstance(exc.code, int) else 2
    if args.command is None:
        parser.print_usage(sys.stderr)
        return 2
    where: contextlib.AbstractContextManager = contextlib.nullcontext()
    if args.directory is not None:
        # Its own config is required: from any other directory (a removed or half made
        # worktree) the commands would walk up and work on the checkout around it.
        if not args.directory or not (Path(args.directory) / CONFIG_PATH).is_file():
            sys.stderr.write(
                f"solo: not a project root (no {CONFIG_PATH.as_posix()}): "
                f"'{args.directory}'\n"
            )
            return 1
        # `run` executes the commands of DIR's config: never one of an unrelated project
        here = _git_common_dir(Path.cwd())
        if here is None or _git_common_dir(Path(args.directory)) != here:
            sys.stderr.write(
                f"solo: -C takes a directory of the same git repository: "
                f"'{args.directory}'\n"
            )
            return 1
        where = contextlib.chdir(args.directory)
    try:
        with where:
            return COMMANDS[args.command](args)
    except (SoloError, OSError) as exc:
        sys.stderr.write(f"solo: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
