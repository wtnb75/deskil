"""solo_publish: carry backlog changes from the working tree to the default branch.

The building blocks work in a temporary worktree under `.solo/cache/`, so the branch and the
uncommitted work of the main working tree are never touched. `cfg.root` must be the git toplevel.
"""

from __future__ import annotations

import contextlib
import datetime
import itertools
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field, fields, replace
from pathlib import Path, PurePosixPath

import solo_proc
from atomic import file_lock
from solo_config import (
    CONFIG_PATH,
    Config,
    SoloError,
    load_config_text,
    module_globs,
    remember_git_timeout,
)
from solo_items import ARCHIVE_DIR, Item, decode_item, parse_item

CACHE_DIR = Path(".solo") / "cache"
# The attack-surface memo that the `full-review` skill writes.
SECURITY_MEMO_PATH = "docs/attack-surface.md"
WORKTREE_PREFIX = "publish-"
# Lock files of the temporary worktrees: not under the worktree (it would be committed), and not
# matching `publish-*`.
LOCK_DIR = "locks"
DEFAULT_TITLE = "solo: update backlog"
MAX_SUMMARY_ITEMS = 20


@dataclass
class Change:
    path: str  # relative to the root, with `/` separators
    kind: str  # "add" | "modify" | "delete"


REMOTE_LOCK_TIMEOUT = 600


@contextlib.contextmanager
def _remote_lock(cwd: Path, args: tuple[str, ...]) -> Iterator[None]:
    """Fetches and pushes of all worktrees run one at a time.

    They share the remote-tracking refs and `.git/config`, so git fails on its lock files when
    two of them run together.
    """
    common = None
    if args[:1] in (("fetch",), ("push",)):
        res = solo_proc.run_git(cwd, "rev-parse", "--git-common-dir")
        out = res.stdout.decode().strip()
        common = cwd / out if res.returncode == 0 and out else None
    if common is None:
        yield
        return
    with file_lock(common / "solo" / "git-remote.lock", REMOTE_LOCK_TIMEOUT):
        yield


def git(
    cwd: Path,
    *args: str,
    check: bool = True,
    input: bytes | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run git. A failure becomes a SoloError carrying the first line of stderr.

    When that line ends with a colon, the file names that git lists under it are added.
    """
    try:
        with _remote_lock(cwd, args):
            res = solo_proc.run_git(cwd, *args, input=input, env=env)
    except OSError as exc:  # the lock: taken for too long, or it cannot be taken
        if check:
            raise SoloError(str(exc)) from exc
        return subprocess.CompletedProcess(list(args), 1, b"", str(exc).encode())
    if check and res.returncode != 0:
        lines = res.stderr.decode(errors="replace").strip().splitlines()
        first = lines[0] if lines else str(res.returncode)
        if first.endswith(":"):
            listed = itertools.takewhile(lambda s: s.startswith("\t"), lines[1:])
            first += " " + join_names([s.strip() for s in listed])
        raise SoloError(f"git {args[0]} failed: {first}")
    return res


def join_names(names: list[str]) -> str:
    """File names for a message: at most MAX_SUMMARY_ITEMS, and printable."""
    text = ", ".join(names[:MAX_SUMMARY_ITEMS])
    if len(names) > MAX_SUMMARY_ITEMS:
        text += f", ... and {len(names) - MAX_SUMMARY_ITEMS} more file(s)"
    # a name that is not UTF-8 cannot be printed as it is
    return text.encode("utf-8", errors="surrogateescape").decode(
        "utf-8", errors="replace"
    )


def _text(res: subprocess.CompletedProcess[bytes]) -> str:
    return res.stdout.decode(errors="replace")


def unmerged_commits(cfg: Config, base: str, ref: str) -> list[str]:
    """Commits reachable from `ref` whose patch is not in `base`.

    These are the `git cherry` lines starting `+`, and those starting `-` that no commit of `base`
    matches once the whitespace of the changed lines counts: the patch ids of `git cherry` ignore
    whitespace. Whitespace that differs only in the context lines is still ignored. An empty list
    means every commit of `ref` is already in `base` as an equivalent patch (including a single
    commit squash-merged into `base`).
    """
    res = git(cfg.root, "cherry", base, ref)
    rows = [line.split() for line in res.stdout.decode().splitlines()]
    found = [sha for sign, sha in rows if sign == "-"]
    reindented: set[str] = set()
    if found:
        ours = _commit_keys(cfg, found)
        upstream = git(cfg.root, "rev-list", "--no-merges", f"{ref}..{base}")
        merged = set(_commit_keys(cfg, upstream.stdout.decode().split()).values())
        # an empty commit has no patch id: what `git cherry` says about it stands
        reindented = {sha for sha, key in ours.items() if key not in merged}
    return [sha for sign, sha in rows if sign == "+" or sha in reindented]


def _commit_keys(cfg: Config, commits: list[str]) -> dict[str, tuple[str | None, str]]:
    """Commit id -> what has to be equal for two commits to be the same change.

    The first id covers the context lines and ignores whitespace, so it says where the change is.
    The second keeps whitespace and covers only the changed lines (no context).
    """
    where = commit_patch_ids(cfg, commits, "--stable")
    what = commit_patch_ids(cfg, commits, "--verbatim", "--unified=0")
    return {sha: (where.get(sha), pid) for sha, pid in what.items()}


# plumbing output that the user's diff settings do not change
PATCH_ARGS = ("-p", "--full-index", "--no-ext-diff", "--no-textconv")


def patch_ids(cfg: Config, patches: bytes, mode: str = "--verbatim") -> list[list[str]]:
    """`[patch id, commit id]` of each of the `patches`.

    `--verbatim` keeps whitespace, `--stable` ignores it.
    """
    res = git(cfg.root, "patch-id", mode, input=patches, check=False)
    if res.returncode != 0:
        first = res.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise SoloError(
            f"git patch-id {mode} failed (solo needs git 2.39 or newer): "
            f"{first[0] if first else res.returncode}"
        )
    return [line.split() for line in res.stdout.decode().splitlines()]


def commit_patch_ids(
    cfg: Config, commits: list[str], mode: str = "--verbatim", *options: str
) -> dict[str, str]:
    """Commit id -> patch id (see `patch_ids`); a commit with an empty patch is left out."""
    revs = "".join(f"{sha}\n" for sha in commits).encode()
    # without --root, a commit without a parent prints no patch
    args = ("diff-tree", "--stdin", "--root", *PATCH_ARGS, *options)
    patches = git(cfg.root, *args, input=revs).stdout
    return {sha: pid for pid, sha in patch_ids(cfg, patches, mode)}


# Everything under these can change what CI runs: the workflows and the local actions.
CI_PATH_PREFIXES = (".github/workflows/", ".github/actions/")

# The Claude Code settings: its hooks run on the owner's machine after a merge.
CLAUDE_PATH_PREFIX = ".claude/"

# Paths that only a person may change in a pull request (shared with the loop's merge check).
PROTECTED_PREFIXES = (*CI_PATH_PREFIXES, CLAUDE_PATH_PREFIX)

# The settings of solo itself and of Claude Code: a pull request never changes them unseen.
OWNER_PATHS = (CONFIG_PATH.as_posix(), CLAUDE_PATH_PREFIX)


def _fold(path: str) -> str:
    """The form in which protected paths are compared.

    A case-insensitive filesystem maps `.Claude/` to `.claude/`.
    """
    return path.casefold()


def is_parent_of_protected(path: str, prefixes: tuple[str, ...]) -> bool:
    """True when `path` is a parent (or the directory itself) of one of `prefixes`, ignoring case.

    git lists files, symlinks and gitlinks, never directories: a changed path at a parent
    position (a `.claude` symlink) replaces the directory that holds the protected files.
    """
    folded = _fold(path).rstrip("/")  # `dir/` is an untracked nested repository
    if not folded:  # the trailing empty field of `-z` output
        return False
    return any(_fold(prefix).startswith(folded + "/") for prefix in prefixes)


def matches_protected(path: str, prefixes: tuple[str, ...]) -> bool:
    """True when `path` starts with one of `prefixes`, or is a parent of one, ignoring case."""
    folded = _fold(path)
    if not folded:
        return False
    return folded.startswith(
        tuple(_fold(p) for p in prefixes)
    ) or is_parent_of_protected(path, prefixes)


def _is_protected(path: str) -> bool:
    """True when `path` is, is inside, or contains (e.g. `.` or `.github`) a protected path."""
    return path == "." or matches_protected(path, PROTECTED_PREFIXES)


def _normalize_include(cfg: Config, raw: str) -> str:
    p = PurePosixPath(os.path.normpath(raw))
    if p.is_absolute() or ".." in p.parts:
        raise SoloError(f"--include path is outside the project: {raw}")
    parts = p.parts
    if parts[:1] == (".git",) or parts[:2] == (".solo", "cache"):
        raise SoloError(f"--include path is not allowed: {raw}")
    if _is_protected(p.as_posix()):
        raise SoloError(
            f"--include path is not allowed (CI workflows and .claude/ need a pull "
            f"request made by hand): {raw}"
        )
    return p.as_posix()


def allowed_paths(cfg: Config, include: list[str]) -> list[str]:
    """The paths `publish` may carry: the backlog directory, the config,
    `docs/attack-surface.md`, and `--include`."""
    paths = [
        cfg.backlog_dir.relative_to(cfg.root).as_posix(),
        CONFIG_PATH.as_posix(),
        SECURITY_MEMO_PATH,
    ]
    for raw in include:
        norm = _normalize_include(cfg, raw)
        if norm not in paths:
            paths.append(norm)
    return paths


def _config_on(cfg: Config, base: str) -> Config | None:
    """The config on `base`; None when `base` has no config.

    Never read from the working tree, which could drop entries. A config that cannot be read
    is an error: there is no falling back.
    """
    path = CONFIG_PATH.as_posix()
    # a failure of git itself must not look like a missing file
    if not git(cfg.root, "ls-tree", base, "--", path).stdout:
        return None
    try:
        text = git(cfg.root, "show", f"{base}:{path}").stdout.decode("utf-8")
        return load_config_text(cfg.root, text)
    except (SoloError, UnicodeDecodeError) as exc:
        raise SoloError(f"cannot read {path} of {base}: {exc}") from exc


# The settings that `publish` may change: they tune the loop and the documents, and do not
# change what `merge` checks. Every other setting is refused, so a new one is protected at once.
PUBLISHABLE_SETTINGS = frozenset(
    {
        "docs.language",
        "categories.names",
        "project.default_parallel",
        "loop.max_items",
        "loop.max_open_prs",
        "loop.parallel",
        "loop.max_consecutive_failures",
        "loop.min_remaining_5h",
        "loop.min_remaining_weekly",
    }
)

# Fields of `Config` -> the name in the config file (a table: the prefix of its keys). A field
# that is missing here is compared under its own name.
_SETTING_NAMES = {
    "id_prefix": "project.id_prefix",
    "default_parallel": "project.default_parallel",
    "language": "docs.language",
    "image": "env.image",
    "prefix": "env.prefix",
    "commands": "commands",
    "loop": "loop",
    "wiki_remote": "wiki.remote",
    "sensitive_paths": "security.sensitive_paths",
    "protected_paths": "security.protected_paths",
    "security_patterns": "security.patterns",
    "categories": "categories.names",
    "modules": "modules",
}

# tables whose entries are compared (and named) one by one
_SETTING_TABLES = ("commands", "loop", "modules")


def _settings(cfg: Config) -> dict[str, object]:
    """Every loaded setting by name, except `project.backlog_dir` (compared on its own)."""
    settings: dict[str, object] = {}
    for item in fields(Config):
        if item.name in ("root", "backlog_dir"):
            continue
        name = _SETTING_NAMES.get(item.name, item.name)
        value = getattr(cfg, item.name)
        if item.name == "modules":
            # `./auth/` and `auth/` are the same glob
            value = {
                k: replace(mod, sensitive_paths=module_globs(mod))
                for k, mod in value.items()
            }
        if name in _SETTING_TABLES:
            settings.update({f"{name}.{k}": v for k, v in value.items()})
        else:
            settings[name] = value
    # unset and empty mean the same
    settings["env.prefix"] = cfg.prefix or []
    return settings


def _refuse_config_change(
    cfg: Config, origin: Config | None, changes: list[Change], base: str
) -> None:
    """Stop a publish that would change, without a person's review, a setting that is not in
    `PUBLISHABLE_SETTINGS`.

    Stronger and weaker are not told apart. `backlog_dir` decides what is carried, so it is
    always compared; the other settings only when the config is carried, so that a checkout
    that is merely behind `base` can still publish.
    """
    if origin is None:  # the first publish after `init`
        return
    differing: list[str] = []
    if cfg.backlog_dir != origin.backlog_dir:
        differing.append("project.backlog_dir")
    config = CONFIG_PATH.as_posix()
    carried = [c for c in changes if c.path.casefold() == config.casefold()]
    if carried:
        # The file can be on disk and still be published as removed (`git rm --cached`, or
        # a `.solo` turned into a symlink): origin would be left with nothing to compare.
        if not any(c.path == config and c.kind != "delete" for c in carried):
            differing.append("the whole file (removed)")
        ours, theirs = _settings(cfg), _settings(origin)
        differing += [
            k
            for k in {**theirs, **ours}
            if k not in PUBLISHABLE_SETTINGS and ours.get(k) != theirs.get(k)
        ]
    if differing:
        raise SoloError(
            f"publish is not allowed: {config} differs from the one of {base} in "
            f"{', '.join(differing)}; this needs a pull request made by hand (if you did "
            "not change it, run `deskil solo sync` to bring this checkout up to date)"
        )


def _refuse_protected_include(
    cfg: Config,
    include: list[str],
    changes: list[Change],
    origin: Config | None,
    base: str,
) -> None:
    """Stop `--include` from carrying a path that `merge` leaves to a person.

    Both the values as given and the changes found are checked (git expands directories and
    wildcards). The changes of the paths that are always carried are not `--include`'s; those
    paths come from the config on `base` too, so that a local `backlog_dir` cannot hide any.
    """
    if not include or origin is None:
        return
    listed = tuple(origin.protected_paths)
    always = allowed_paths(origin, [])
    found = [
        c.path
        for c in changes
        if not any(c.path == p or c.path.startswith(p + "/") for p in always)
    ]
    given = [_normalize_include(cfg, raw) for raw in include]
    refused = [p for p in [*given, *found] if matches_protected(p, listed)]
    if refused:
        raise SoloError(
            f"--include path is not allowed ([security] protected_paths of {base} need "
            f"a pull request made by hand): {join_names(list(dict.fromkeys(refused)))}"
        )


def collect_changes(cfg: Config, allowed: list[str]) -> list[Change]:
    """Files under `allowed` whose working tree content differs from HEAD (untracked too)."""
    out = _text(
        git(
            cfg.root,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--",
            *allowed,
        )
    )
    entries = out.split("\0")
    changes: list[Change] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if "R" in xy or "C" in xy:  # the next entry is the old path
            old = entries[i] if i < len(entries) else ""
            i += 1
            if "R" in xy and old:
                changes.append(Change(old, "delete"))
            changes.append(Change(path, "add"))
        elif xy == "??" or "A" in xy:
            changes.append(Change(path, "add"))
        elif "D" in xy:
            changes.append(Change(path, "delete"))
        else:
            changes.append(Change(path, "modify"))
    # git expands wildcards in pathspecs (`.github/*`), so check what was actually found too.
    for change in changes:
        if matches_protected(change.path, PROTECTED_PREFIXES):
            raise SoloError(
                f"publish would carry a protected path (CI workflows and .claude/ "
                f"need a pull request made by hand): {change.path}"
            )
    return changes


def default_branch(root: Path) -> str:
    res = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    name = _text(res).strip()
    if res.returncode != 0 or not name.startswith("origin/"):
        raise SoloError(
            "cannot find the default branch: origin/HEAD is not set "
            "(run `git remote set-head origin --auto`)"
        )
    return name.removeprefix("origin/")


def blob_id(root: Path, rev: str, path: str) -> str | None:
    res = git(root, "rev-parse", "--verify", "-q", f"{rev}:{path}", check=False)
    return _text(res).strip() if res.returncode == 0 else None


def find_conflicts(cfg: Config, changes: list[Change], base: str) -> list[str]:
    """Paths whose content on `base` differs from the working tree's HEAD."""
    return [
        c.path
        for c in changes
        if blob_id(cfg.root, "HEAD", c.path) != blob_id(cfg.root, base, c.path)
    ]


def _remove_worktree(cfg: Config, wt: Path) -> None:
    git(cfg.root, "worktree", "remove", "--force", str(wt), check=False)
    if wt.exists():
        shutil.rmtree(wt, ignore_errors=True)


# The locks of the worktrees that this process uses. The OS drops them when the process ends.
_held_locks: dict[Path, contextlib.AbstractContextManager[None]] = {}


def _lock_path(cache: Path, name: str) -> Path:
    return cache / LOCK_DIR / f"{name}.lock"


def _release_lock(wt: Path) -> None:
    lock = _held_locks.pop(wt, None)
    if lock is not None:
        lock.__exit__(None, None, None)


def _remove_stale_worktrees(cfg: Config, cache: Path) -> None:
    """Remove the worktrees (and lock files) whose lock no process holds."""
    names = {p.name for p in cache.glob(f"{WORKTREE_PREFIX}*")}
    names |= {p.stem for p in (cache / LOCK_DIR).glob(f"{WORKTREE_PREFIX}*.lock")}
    for name in sorted(names):
        # TimeoutError: in use
        with (
            contextlib.suppress(TimeoutError),
            file_lock(_lock_path(cache, name), 0),
        ):
            if os.path.lexists(cache / name):
                _remove_worktree(cfg, cache / name)
            _lock_path(cache, name).unlink(missing_ok=True)


def prepare_worktree(cfg: Config, base: str, stamp: str) -> Path:
    """A detached worktree of `base` at `.solo/cache/publish-<stamp>`; stale ones are removed.

    The worktree is locked until `cleanup`, so that another process does not remove it.
    `-1`, `-2`, ... is added to the name when a worktree in use has it.
    """
    cache = cfg.root / CACHE_DIR
    try:
        # one at a time: lock files are created and removed only under this lock
        with file_lock(cache / LOCK_DIR / "worktrees.lock", REMOTE_LOCK_TIMEOUT):
            _remove_stale_worktrees(cfg, cache)
            git(cfg.root, "worktree", "prune", check=False)
            name = f"{WORKTREE_PREFIX}{stamp}"
            for n in itertools.count(1):
                wt = cache / name
                if wt not in _held_locks and not os.path.lexists(wt):
                    lock = file_lock(_lock_path(cache, name), 0)
                    with contextlib.suppress(TimeoutError):
                        lock.__enter__()
                        break
                name = f"{WORKTREE_PREFIX}{stamp}-{n}"
            _held_locks[wt] = lock
            try:
                git(cfg.root, "worktree", "add", "--detach", str(wt), base)
            except BaseException:
                _release_lock(wt)
                raise
    except OSError as exc:  # TimeoutError too
        raise SoloError(f"cannot prepare a worktree: {exc}") from exc
    return wt


def apply_changes(cfg: Config, wt: Path, changes: list[Change]) -> None:
    """Copy added and modified files byte for byte; delete the deleted ones."""
    for c in changes:
        _refuse_symlinked_parents(wt, c.path)
        dest = wt / c.path
        if c.kind == "delete":
            dest.unlink(missing_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = cfg.root / c.path
        if src.is_symlink():
            raise SoloError(f"refusing to publish a symlink: {c.path}")
        shutil.copyfile(src, dest)
        shutil.copymode(src, dest)


def _refuse_symlinked_parents(wt: Path, rel: str) -> None:
    """Stop before a write or delete could go through a symlink out of the worktree."""
    current = wt
    for part in PurePosixPath(rel).parts:
        current = current / part
        if current.is_symlink():
            raise SoloError(f"refusing to write through a symlink: {rel}")


@dataclass
class Summary:
    lines: list[str]  # the item lines, at most MAX_SUMMARY_ITEMS, then a "more" line
    other: list[str]  # paths that are not backlog items
    counts: dict[str, int]  # "added" | "updated" | "removed" -> number of items

    def title(self) -> str:
        parts = [f"{n} {k}" for k, n in self.counts.items() if n]
        if self.other:
            parts.append(f"{len(self.other)} other")
        return f"{DEFAULT_TITLE} ({', '.join(parts)})" if parts else DEFAULT_TITLE

    def body(self) -> str:
        out = list(self.lines)
        if self.other:
            out += ["", "Other files:", *[f"- {p}" for p in self.other]]
        return "\n".join(out)


def _list(values: list[str]) -> str:
    return ",".join(values) if values else "none"


def _describe(old: Item | None, new: Item | None) -> tuple[str, str, str]:
    """`(kind, change, title)` of one item from its content on the base and in the new state."""
    if old is None and new is not None:
        return "added", "added", new.title
    if new is None and old is not None:
        return "removed", "removed", old.title
    assert old is not None and new is not None
    parts: list[str] = []
    if old.status != new.status:
        parts.append(f"{old.status or '-'} -> {new.status or '-'}")
    if old.priority != new.priority:
        parts.append(f"priority {old.priority or '-'} -> {new.priority or '-'}")
    if old.depends != new.depends:
        parts.append(f"depends {_list(old.depends)} -> {_list(new.depends)}")
    rest_old = {k: v for k, v in old.meta.items() if k not in _TRACKED}
    rest_new = {k: v for k, v in new.meta.items() if k not in _TRACKED}
    if (
        rest_old != rest_new
        or old.lines[old.body_start :] != new.lines[new.body_start :]
        or not parts
    ):
        parts.append("updated")
    return "updated", ", ".join(parts), new.title


_TRACKED = ("status", "priority", "depends")


def _new_bytes(cfg: Config, c: Change) -> bytes | None:
    if c.kind == "delete":
        return None
    src = cfg.root / c.path
    if src.is_symlink():
        raise SoloError(f"refusing to publish a symlink: {c.path}")
    return src.read_bytes()


def summarize(cfg: Config, changes: list[Change], base: str) -> Summary:
    """Describe the changes against `base` (a git ref), without an LLM: one line per item."""
    backlog = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    counts = {"added": 0, "updated": 0, "removed": 0}
    rows: list[str] = []
    other: list[str] = []
    stem_re = re.compile(re.escape(cfg.id_prefix) + r"-\d+")
    for c in sorted(changes, key=lambda c: c.path):
        pp = PurePosixPath(c.path)
        in_backlog = pp.suffix == ".md" and stem_re.fullmatch(pp.stem)
        if not in_backlog or not c.path.startswith(backlog + "/"):
            other.append(c.path)
            continue
        old_res = git(cfg.root, "show", f"{base}:{c.path}", check=False)
        old = (
            parse_item(Path(c.path), _text(old_res))
            if old_res.returncode == 0
            else None
        )
        data = _new_bytes(cfg, c)
        new_text = None
        read_by_solo = (backlog, f"{backlog}/{ARCHIVE_DIR}", f"{backlog}/rejected")
        if data is not None and str(pp.parent) in read_by_solo:
            # solo commands stop on a file they cannot read, so keep it off origin
            # (`new` and `next-id` read `rejected/` too)
            new_text = decode_item(data, c.path)
        elif data is not None:
            new_text = data.decode(errors="replace")
        new = parse_item(Path(c.path), new_text) if new_text is not None else None
        if old is None and new is None:
            other.append(c.path)
            continue
        kind, change, title = _describe(old, new)
        counts[kind] += 1
        rows.append(f"{pp.stem} ({change}): {title}")
    lines = rows[:MAX_SUMMARY_ITEMS]
    if len(rows) > MAX_SUMMARY_ITEMS:
        lines.append(f"... and {len(rows) - MAX_SUMMARY_ITEMS} more item(s)")
    return Summary(lines, other, counts)


def commit_and_push(wt: Path, branch: str, title: str, body: str = "") -> None:
    git(wt, "switch", "-c", branch)
    git(wt, "add", "-A")
    git(wt, "commit", "-m", title, *(["-m", body] if body else []))
    git(wt, "push", "-u", "origin", branch)


def cleanup(cfg: Config, wt: Path) -> None:
    try:
        _remove_worktree(cfg, wt)
    finally:
        _release_lock(wt)


class PublishConflict(SoloError):
    """The same path changed on the default branch (or the merge hit a conflict)."""


@dataclass
class PublishResult:
    pr_url: str
    branch: str
    files: list[str]
    synced: bool  # the working tree was brought up to the merged state
    sync_note: str = ""  # why it was not, when it was not
    # published paths that a failed sync could not write back to the working tree
    unrestored: list[str] = field(default_factory=list)


def _gh_path() -> str | None:
    return shutil.which("gh")


def _gh(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return solo_proc.run_gh(root, *args)


def _gh_error(res: subprocess.CompletedProcess[str]) -> str:
    lines = (res.stderr or res.stdout).strip().splitlines()
    return lines[0] if lines else f"exit code {res.returncode}"


def _files_in_the_way(cfg: Config, base: str, own: set[str]) -> list[str]:
    """Untracked files (ignored ones included) that moving HEAD to `base` would overwrite.

    Asked before anything is changed. It is the only protection for `git reset --keep`, which
    overwrites ignored files and has no option against it. The paths in `own` are left out.
    Existence is asked of the filesystem, so that a path that differs only in case is found
    where the filesystem ignores case.
    """

    def listed(*args: str) -> list[str]:
        out = git(cfg.root, *args).stdout.decode("utf-8", errors="surrogateescape")
        return [p for p in out.split("\0") if p]

    res = git(cfg.root, "config", "--type=bool", "core.ignorecase", check=False)
    fold = str.casefold if res.stdout.strip() == b"true" else str
    tracked = {fold(p) for p in listed("ls-files", "-z")}
    found: set[str] = set()
    others: list[str] | None = None
    incoming = listed(
        "diff", "--name-only", "--no-renames", "--diff-filter=d", "-z", "HEAD", base
    )
    for path in incoming:
        parts = path.split("/")
        for n in range(1, len(parts) + 1):
            rel = "/".join(parts[:n])
            full = cfg.root / rel
            if not os.path.lexists(full):
                break
            if full.is_dir() and not full.is_symlink():
                if n == len(parts):  # a directory where `base` has a file
                    # not asked with a pathspec, which matches the case exactly
                    if others is None:
                        others = listed("ls-files", "--others", "-z")
                    prefix = fold(rel) + "/"
                    found.update(p for p in others if fold(p).startswith(prefix))
                continue
            if fold(rel) not in tracked:
                found.add(rel)
            break
    skipped = {fold(p) for p in own}
    return sorted(p for p in found if fold(p) not in skipped)


# content and permission bits of a regular file; None when there is none
FileState = tuple[bytes, int] | None


def _file_state(path: Path) -> FileState:
    if path.is_symlink() or not path.is_file():
        return None
    return path.read_bytes(), path.stat().st_mode & 0o7777


def _snapshot(cfg: Config, changes: list[Change]) -> dict[str, FileState]:
    """What the working tree holds at the paths of `changes`.

    Read from the disk, not from the kind of the change: a path can be both deleted (from the
    index) and added (untracked).
    """
    saved: dict[str, FileState] = {}
    for c in changes:
        # a rename in case only: where case is ignored, the old name finds the new file
        renamed = c.kind == "delete" and any(
            o.path != c.path and o.path.casefold() == c.path.casefold() for o in changes
        )
        saved[c.path] = None if renamed else _file_state(cfg.root / c.path)
    return saved


def _put_back(cfg: Config, saved: dict[str, FileState]) -> list[str]:
    """Write the saved states back; returns the paths that could not be."""
    failed: list[str] = []
    # removals first: a removed file can be in the place of a directory that is needed, or be
    # the same file as one to write, under a name that differs only in case
    for path, state in sorted(saved.items(), key=lambda kv: kv[1] is not None):
        dest = cfg.root / path
        try:
            _refuse_symlinked_parents(cfg.root, PurePosixPath(path).parent.as_posix())
            if state is None:
                if dest.is_symlink() or dest.is_file():
                    dest.unlink()
                continue
            if _file_state(dest) == state:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            # removed first, so that nothing is written through a symlink
            if dest.is_dir() and not dest.is_symlink():
                dest.rmdir()
            else:
                dest.unlink(missing_ok=True)
            dest.write_bytes(state[0])
            dest.chmod(state[1])
        except (OSError, SoloError):
            failed.append(path)
    return sorted(failed)


def _sync_working_tree(
    cfg: Config, changes: list[Change], default: str
) -> tuple[bool, str, list[str]]:
    """Undo the published changes and fast-forward the checked-out commit to origin.

    Only when HEAD is an ancestor of `origin/<default>` (no commit would be lost), whatever the
    branch is called: a work branch after its merge, a worktree's own branch, a detached HEAD.
    When undoing or moving fails, the published changes are written back (their content, not
    whether they were staged).
    Returns `(synced, reason, unrestored)`; `reason` says why the working tree was left alone,
    `unrestored` lists the paths that could not be written back.
    """
    base = f"origin/{default}"
    try:
        git(cfg.root, "fetch", "origin")
        ancestor = git(
            cfg.root, "merge-base", "--is-ancestor", "HEAD", base, check=False
        )
        equivalent = False
        if ancestor.returncode != 0:
            if unmerged_commits(cfg, base, "HEAD"):
                return (
                    False,
                    f"the checked-out commit has commits that are not on {base}",
                    [],
                )
            equivalent = True
        # before the published changes are undone: a refusal then changes nothing
        blocked = _files_in_the_way(cfg, base, {c.path for c in changes})
        if blocked:
            return (
                False,
                f"moving to {base} would overwrite files that are not tracked "
                "(move or remove them before updating this checkout): "
                + join_names(blocked),
                [],
            )
        saved = _snapshot(cfg, changes)
    except (SoloError, OSError) as exc:
        return False, str(exc), []
    try:
        for c in changes:
            if c.kind == "add":
                git(
                    cfg.root,
                    "rm",
                    "-f",
                    "--cached",
                    "-q",
                    "--ignore-unmatch",
                    "--",
                    c.path,
                )
                (cfg.root / c.path).unlink(missing_ok=True)
            else:
                git(cfg.root, "checkout", "HEAD", "--", c.path)
        if equivalent:
            # The branch's commits are already on base as equivalent patches (squash merge):
            # move the branch to base without losing unrelated working tree changes.
            git(cfg.root, "reset", "--keep", base)
        else:
            git(cfg.root, "merge", "--ff-only", "--no-overwrite-ignore", base)
    except (SoloError, OSError) as exc:
        return False, str(exc), _put_back(cfg, saved)
    return True, "", []


def _carry(
    cfg: Config,
    changes: list[Change],
    title: str | None,
    now: datetime.datetime,
    default: str,
) -> PublishResult:
    """Commit `changes` on top of origin's default branch in a temporary worktree, push the
    branch `solo/backlog-<time>`, open a pull request and merge it."""
    base = f"origin/{default}"
    stamp = now.strftime("%Y%m%d-%H%M%S")
    branch = f"solo/backlog-{stamp}"
    summary = summarize(cfg, changes, base)
    title = title or summary.title()
    body = summary.body()
    wt = prepare_worktree(cfg, base, stamp)
    pushed = False
    try:
        apply_changes(cfg, wt, changes)
        commit_and_push(wt, branch, title, body)
        pushed = True
    finally:
        cleanup(cfg, wt)
    try:
        created = _gh(
            cfg.root,
            "pr",
            "create",
            "--base",
            default,
            "--head",
            branch,
            "--title",
            title,
            "--body",
            f"Backlog changes carried by `deskil solo publish` ({len(changes)} file(s)).\n\n"
            + body,
        )
        if created.returncode != 0:
            raise SoloError(f"gh pr create failed: {_gh_error(created)}")
        url = created.stdout.strip().splitlines()[-1]
    except SoloError:
        if pushed:
            git(cfg.root, "push", "origin", "--delete", branch, check=False)
        raise
    number = url.rstrip("/").rsplit("/", 1)[-1]
    method = str(cfg.loop.get("merge_method", "squash"))
    merged = _gh(cfg.root, "pr", "merge", number, f"--{method}", "--delete-branch")
    if merged.returncode != 0:
        reason = _gh_error(merged)
        if "conflict" in (merged.stderr + merged.stdout).lower():
            _gh(cfg.root, "pr", "close", number, "--delete-branch")
            raise PublishConflict(f"conflict: the merge of {url} failed: {reason}")
        raise SoloError(f"merge failed ({reason}); the pull request is kept: {url}")
    synced, reason, unrestored = _sync_working_tree(cfg, changes, default)
    files = [c.path for c in changes]
    return PublishResult(url, branch, files, synced, reason, unrestored)


def publish(
    cfg: Config, include: list[str], title: str | None, now: datetime.datetime
) -> PublishResult:
    """Carry the allowed working tree changes to the default branch through a merged PR."""
    if _gh_path() is None:
        raise SoloError("gh is not installed")
    changes = collect_changes(cfg, allowed_paths(cfg, include))
    if not changes:
        raise SoloError("nothing to publish")
    default = default_branch(cfg.root)
    base = f"origin/{default}"
    git(cfg.root, "fetch", "origin")
    origin = _config_on(cfg, base)
    # loading a config sets the process-wide git timeout: the rest of publish keeps the local one
    remember_git_timeout(cfg.loop)
    _refuse_protected_include(cfg, include, changes, origin, base)
    conflicts = find_conflicts(cfg, changes, base)
    if conflicts:
        raise PublishConflict(
            f"conflict: {', '.join(conflicts)} changed on {base} since this checkout"
        )
    _refuse_config_change(cfg, origin, changes, base)
    return _carry(cfg, changes, title, now, default)
