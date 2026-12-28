"""solo_branch: git operations of the implementation flow that the CLI does, not the AI.

The AI decides *that* a branch is pushed; the CLI checks the branch and builds the git
command itself, so no argument can be chosen by (or smuggled in through) the model.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

import solo_gh
import solo_proc
import solo_publish
from solo_config import CONFIG_PATH, Config, SoloError, read_cache_text

# Directories that the tools write into the project: they never belong in a commit.
TOOL_STATE_DIRS = (".flow/", ".solo/cache/")
# The ignored files of the checkout that its worktrees get too (gitignore syntax).
INCLUDE_FILE = ".worktreeinclude"
# In the git directory of a worktree: the files that were copied into it (NUL separated).
INCLUDED_RECORD = "solo-included"


def item_branch_re(cfg: Config) -> re.Pattern[str]:
    """`solo/<ID>` or `solo/<ID>-N` for this project's id prefix (not `solo/backlog-*`)."""
    return re.compile(rf"^solo/{re.escape(cfg.id_prefix)}-\d{{3,}}(?:-\d+)?$")


def current_branch(cfg: Config) -> str:
    res = solo_publish.git(
        cfg.root, "symbolic-ref", "--short", "-q", "HEAD", check=False
    )
    name = res.stdout.decode().strip()
    if res.returncode != 0 or not name:
        raise SoloError("no branch is checked out (detached HEAD)")
    return name


def push_current_branch(cfg: Config) -> str:
    """Push the checked-out item branch to origin (never forced). Returns the branch name."""
    branch = current_branch(cfg)
    default = solo_publish.default_branch(cfg.root)
    if branch == default:
        raise SoloError(f"refusing to push the default branch ({default})")
    if not item_branch_re(cfg).match(branch):
        raise SoloError(
            f"{branch} is not an item branch (solo/{cfg.id_prefix}-NNN or solo/{cfg.id_prefix}-NNN-N)"
        )
    _check_no_copy_in_commits(cfg)
    ref = f"refs/heads/{branch}"
    solo_publish.git(cfg.root, "push", "--set-upstream", "origin", f"{ref}:{ref}")
    return branch


# --- ignored files of the checkout in other worktrees ---


def _record_path(root: Path) -> Path:
    res = solo_publish.git(root, "rev-parse", "--git-dir")
    return root / os.fsdecode(res.stdout.rstrip(b"\n")) / INCLUDED_RECORD


def included_paths(root: Path) -> list[str]:
    """The files that `copy_included` put into the worktree `root`."""
    try:
        data = _record_path(root).read_bytes()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SoloError(f"cannot read the list of copied files: {exc}") from exc
    return [os.fsdecode(p) for p in data.split(b"\0") if p]


def _through_link_or_file(root: Path, rel: str) -> bool:
    """True when a parent of `rel` under `root` is a symlink or not a directory."""
    current = root
    for part in rel.split("/")[:-1]:
        current = current / part
        if current.is_symlink() or (current.exists() and not current.is_dir()):
            return True
    return False


def _is_plain_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _included_files(cfg: Config) -> list[str]:
    """Untracked files of the checkout that `.worktreeinclude` lists and git ignores."""
    listing = cfg.root / INCLUDE_FILE
    if not _is_plain_file(listing):
        return []

    def ignored(exclude: str) -> set[bytes]:
        res = solo_publish.git(
            cfg.root, "ls-files", "--others", "--ignored", "-z", exclude
        )
        return set(res.stdout.split(b"\0"))

    # one call with both options would list what matches either of them
    both = ignored(f"--exclude-from={listing}") & ignored("--exclude-standard")
    return [
        rel
        for rel in sorted(os.fsdecode(p) for p in both if p)
        # `dir/` is a nested repository or another worktree
        if not rel.endswith("/")
        and not rel.startswith(TOOL_STATE_DIRS)
        and not _through_link_or_file(cfg.root, rel)
        and _is_plain_file(cfg.root / rel)
    ]


def copy_included(cfg: Config, wt: Path) -> None:
    """Copy the files of `_included_files` into the new worktree `wt`.

    What the worktree already has is never overwritten, and nothing is written through a
    symlink of the worktree. The list is recorded first, so that these files stay out of
    the commits that solo makes in `wt`, whatever its `.gitignore` says later.
    """
    try:
        wanted = [
            rel
            for rel in _included_files(cfg)
            if not _through_link_or_file(wt, rel) and not os.path.lexists(wt / rel)
        ]
        if not wanted:
            return
        _record_path(wt).write_bytes(b"".join(os.fsencode(p) + b"\0" for p in wanted))
        for rel in wanted:
            dest = wt / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(cfg.root / rel, dest, follow_symlinks=False)
    except OSError as exc:
        raise SoloError(f"cannot copy the files of {INCLUDE_FILE}: {exc}") from exc


def _unstage_included(cfg: Config) -> None:
    """Give the copied files in the index the content of the merge base (none, as a rule)."""
    copied = included_paths(cfg.root)
    if not copied:
        return
    default = solo_publish.default_branch(cfg.root)
    # not HEAD: a copy that was committed by hand has to leave the squashed commit too
    base = solo_publish.git(cfg.root, "merge-base", "HEAD", f"origin/{default}")
    solo_publish.git(
        cfg.root,
        "--literal-pathspecs",
        "reset",
        "-q",
        base.stdout.decode().strip(),
        "--pathspec-from-file=-",
        "--pathspec-file-nul",
        input=b"".join(os.fsencode(p) + b"\0" for p in copied),
    )


def _check_no_copy_in_commits(cfg: Config) -> None:
    """Refuse when a commit that is not on the default branch touches a copied file.

    Only a commit made by hand can: a later commit that deletes the file does not take it out
    of the history that a push sends.
    """
    found = _copies_in_commits(cfg, set(included_paths(cfg.root)), "HEAD")
    if found:
        raise SoloError(
            f"a commit of the branch holds a file copied by {INCLUDE_FILE}: "
            f"{', '.join(found)} (`solo commit` without `--follow-up` squashes "
            "it away; a commit that was already pushed stays on origin)"
        )


def check_no_copy_in_branch(cfg: Config, branch: str) -> None:
    """Refuse when a commit of `branch` that is not on the default branch touches a file
    that this checkout would copy into a worktree.

    For a caller outside the worktree of the branch: the record of the copies may be gone,
    so the list is computed again. A file that the checkout no longer has is not noticed.
    """
    found = _copies_in_commits(cfg, set(_included_files(cfg)), f"refs/heads/{branch}")
    if found:
        raise SoloError(
            f"a commit of the branch holds a file copied by {INCLUDE_FILE}: "
            f"{', '.join(found)}"
        )


def _copies_in_commits(cfg: Config, copied: set[str], tip: str) -> list[str]:
    """The paths of `copied` that a commit of `tip`, not on the default branch, touches."""
    if not copied:
        return []
    default = solo_publish.default_branch(cfg.root)
    out = solo_publish.git(
        cfg.root,
        "log",
        "-c",  # a merge commit too
        "--no-show-signature",
        "--no-renames",
        "--name-only",
        "-z",
        "--format=",
        f"origin/{default}..{tip}",
    ).stdout
    return sorted(copied & {os.fsdecode(p).lstrip("\n") for p in out.split(b"\0")})


# --- working tree state ---


def dirty_entries(cfg: Config) -> list[tuple[str, str]]:
    """`(symbol, path)` of every changed file (untracked included), without `.solo/cache/`."""
    # --no-renames: a rename must report both paths (a file moved out of the backlog counts)
    out = solo_publish.git(
        cfg.root,
        "status",
        "--porcelain=v1",
        "-z",
        "--no-renames",
        "--untracked-files=all",
    ).stdout.decode("utf-8", errors="surrogateescape")
    copied = set(included_paths(cfg.root))
    result: list[tuple[str, str]] = []
    for entry in out.split("\0"):
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if path.startswith(TOOL_STATE_DIRS) or path in copied:
            continue
        symbol = "?" if xy == "??" else (xy.strip() or " ")[0]
        result.append((symbol, path))
    return result


def _is_backlog_path(cfg: Config, path: str) -> bool:
    backlog = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    return path.startswith(backlog + "/") or path == CONFIG_PATH.as_posix()


def split_dirty(cfg: Config) -> tuple[list[str], list[str]]:
    """Changed paths: (backlog directory and config, everything else)."""
    entries = dirty_entries(cfg)
    backlog = [p for _, p in entries if _is_backlog_path(cfg, p)]
    other = [p for _, p in entries if not _is_backlog_path(cfg, p)]
    return backlog, other


def deleted_overlap(cfg: Config, base: str) -> list[str]:
    """Files deleted in the working tree (not staged) that `base` has with another content.

    git does not count such a deletion as a change to protect: moving to `base` restores the file.
    """

    def paths(*args: str) -> set[bytes]:
        return set(solo_publish.git(cfg.root, *args).stdout.split(b"\0")) - {b""}

    deleted = paths("ls-files", "--deleted", "-z")
    if not deleted:
        return []
    changed = paths(
        "diff", "--name-only", "--no-renames", "--diff-filter=d", "-z", "HEAD", base
    )
    return sorted(p.decode(errors="replace") for p in deleted & changed)


def status_lines(cfg: Config) -> list[str]:
    entries = dirty_entries(cfg)
    if not entries:
        return ["clean"]
    rows = sorted((0 if _is_backlog_path(cfg, p) else 1, p, s) for s, p in entries)
    return [f"{'backlog' if kind == 0 else 'other'} {s} {p}" for kind, p, s in rows]


def sync_default(cfg: Config) -> str:
    """Fast-forward the checked-out commit to origin's default branch.

    A clean branch whose changes are all merged is left (and kept): the default branch is
    checked out and fast-forwarded, or, when another worktree uses it, HEAD is detached at
    origin's default branch. Nothing else is done to the checkout (no stash, reset or rebase):
    when this is not possible (including when a file deleted but not staged would come back),
    HEAD and the working tree are left as they were. Returns what happened.
    """
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin")
    base = f"origin/{default}"

    if is_ancestor(cfg, base, "HEAD"):
        return "up to date"
    if not is_ancestor(cfg, "HEAD", base):
        branch = current_branch(cfg)
        if branch == default or (
            solo_publish.unmerged_commits(cfg, base, "HEAD")
            and not _is_squash_merged(cfg, base)
        ):
            raise SoloError(
                f"cannot fast-forward: HEAD and {base} have diverged "
                f"(switch to a branch without local commits, for example one cut from "
                f"{base}, and run again)"
            )
        # before the check below, which refuses the deletion without naming the file
        _check_no_restore(cfg, base)
        if dirty_entries(cfg):
            raise SoloError(
                f"cannot switch to {default}: the working tree has uncommitted changes"
            )
        local_default = f"refs/heads/{default}"
        has_default = (
            solo_publish.git(
                cfg.root,
                "rev-parse",
                "--verify",
                "--quiet",
                local_default,
                check=False,
            ).returncode
            == 0
        )
        if has_default and not is_ancestor(cfg, local_default, base):
            raise SoloError(
                f"cannot fast-forward {default} to {base}: "
                f"the local {default} has commits not on {base}"
            )
        if _used_by_worktree(cfg, default):
            return _detach(cfg, base, default, branch)
        switch(cfg, f"cannot switch to {default}", default)
        res = solo_publish.git(
            cfg.root,
            "-c",
            "merge.autoStash=false",
            "merge",
            "--ff-only",
            "--no-overwrite-ignore",
            base,
            check=False,
        )
        if res.returncode != 0:
            solo_publish.git(
                cfg.root, "switch", "--no-overwrite-ignore", branch, check=False
            )
            reason = " ".join(res.stderr.decode(errors="replace").split())
            raise SoloError(f"cannot fast-forward {default} to {base}: {reason}")
        head = solo_publish.git(cfg.root, "rev-parse", "--short", "HEAD")
        return (
            f"switched to {default} and fast-forwarded to "
            f"{head.stdout.decode().strip()} ({base})"
        )
    _check_no_restore(cfg, base)
    return fast_forward(cfg, base)


def _check_no_restore(cfg: Config, base: str) -> None:
    """Refuse when moving to `base` would restore a file deleted in the working tree."""
    deleted = deleted_overlap(cfg, base)
    if deleted:
        raise SoloError(
            f"cannot move to {base}: it would restore deleted files "
            f"({', '.join(deleted[:3])})"
        )


def switch(cfg: Config, failure: str, *args: str) -> None:
    """`git switch <args>` that fails rather than overwrite an ignored file.

    Such a refusal changes nothing. A failing `post-checkout` hook also raises, after HEAD has moved.
    """
    # git overwrites ignored files by default
    res = solo_publish.git(
        cfg.root, "switch", "--no-overwrite-ignore", *args, check=False
    )
    if res.returncode != 0:
        # git names the files it would overwrite on the lines after the first one
        reason = " ".join(res.stderr.decode(errors="replace").split())
        raise SoloError(f"{failure}: {reason}")


def _is_squash_merged(
    cfg: Config,
    base: str,
    ref: str = "HEAD",
    cache: dict[str, set[str]] | None = None,
) -> bool:
    """True when everything `ref` adds to the merge base is one patch of `base`.

    `unmerged_commits` compares commit by commit, so several commits squashed into one are only
    found by comparing them as one patch. The patch ids are `--verbatim`: ignoring whitespace
    would hide a later commit that only reindents.
    `cache` (fork -> patch ids of `fork..base`) saves computing them again for further refs.
    """
    res = solo_publish.git(cfg.root, "merge-base", base, ref, check=False)
    fork = res.stdout.decode().strip()
    if res.returncode != 0 or not fork:
        return False
    patches = solo_publish.git(
        cfg.root, "diff-tree", *solo_publish.PATCH_ARGS, fork, ref
    ).stdout
    combined = solo_publish.patch_ids(cfg, patches)
    if not combined:
        return False  # an empty patch says nothing about what `base` has
    cache = {} if cache is None else cache
    if fork not in cache:
        upstream = solo_publish.git(
            cfg.root, "rev-list", "--no-merges", f"{fork}..{base}"
        )
        shas = upstream.stdout.decode().split()
        cache[fork] = set(solo_publish.commit_patch_ids(cfg, shas).values())
    return combined[0][0] in cache[fork]


def shortened(commits: list[str]) -> list[str]:
    """The first 5 of `commits`, followed by the number of the others."""
    more = [f"and {len(commits) - 5} more"] if len(commits) > 5 else []
    return commits[:5] + more


def unpublished_backlog_commits(cfg: Config) -> list[str]:
    """`<short id> <subject>` of the commits of HEAD that change the backlog or the config and
    whose change is not on origin.

    Such a commit is on no branch of origin, and the default branch has no equivalent of it:
    neither the same patch, nor the same content of the paths it touches, nor a squash of the
    commits up to it or up to a later one. A merge commit counts only for the paths in which it
    differs from all of its parents and (with two parents) from what git merges by itself.
    Fetches and prunes origin when a commit is not on the default branch.
    """
    backlog = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    specs = [f":(literal){backlog}", f":(literal){CONFIG_PATH.as_posix()}"]
    base = f"origin/{solo_publish.default_branch(cfg.root)}"
    local = ["HEAD", "--not", "--remotes=origin"]

    def lines(*args: str) -> list[str]:
        return solo_publish.git(cfg.root, *args).stdout.decode().split()

    def candidates(revs: list[str]) -> tuple[list[str], list[str]]:
        # --full-history: the simplification of a path limit can drop commits behind a merge
        plain = lines("rev-list", "--full-history", "--no-merges", *revs, "--", *specs)
        return plain, lines("rev-list", "--min-parents=2", *revs)

    # not `--remotes`: the ref of a branch deleted on origin would hide its commits
    if not any(candidates(["HEAD", "--not", base])):
        return []
    # a stale ref would refuse a commit that has just been merged, or accept a deleted one
    solo_publish.git(cfg.root, "fetch", "--prune", "origin", check=False)
    plain, merges = candidates(local)
    unmerged = set(solo_publish.unmerged_commits(cfg, base, "HEAD"))

    def differs(path: bytes) -> bool:
        spec = b":(literal)" + path
        res = solo_publish.git(
            cfg.root,
            "diff",
            "--quiet",
            "HEAD",
            base,
            "--",
            os.fsdecode(spec),
            check=False,
        )
        return res.returncode != 0

    def paths(sha: str, command: str, *args: str) -> list[bytes]:
        out = solo_publish.git(
            cfg.root, command, *args, "--name-only", "-z", sha, "--", *specs
        ).stdout
        return [path for path in out.split(b"\0") if path]

    def touched_paths(sha: str) -> list[bytes]:
        # of a merge, what differs from all of its parents
        found = paths(sha, "diff-tree", "-r", "-c", "--root", "--no-commit-id")
        # the commit itself and two parents (`--remerge-diff` handles no more)
        if found and len(lines("rev-list", "--parents", "-n1", sha)) == 3:
            # `-c` also lists a file that both sides changed and git merged without a conflict
            args = (
                "--remerge-diff",
                "--no-renames",
                "--no-show-signature",
                "--format=",
            )
            remerged = set(paths(sha, "show", *args))
            found = [path for path in found if path in remerged]
        return found

    found: list[str] = []
    for sha in [s for s in plain if s in unmerged] + merges:
        if any(differs(path) for path in touched_paths(sha)):
            found.append(sha)

    # several commits squashed into one: the squashed range can end before HEAD
    cache: dict[str, set[str]] = {}
    for tip in lines("rev-list", *local, base) if found else []:
        within = set(lines("rev-list", f"{base}..{tip}")).intersection(found)
        if within and _is_squash_merged(cfg, base, tip, cache):
            found = [sha for sha in found if sha not in within]
            if not found:
                break
    return [
        solo_publish.git(
            cfg.root, "show", "-s", "--no-show-signature", "--format=%h %s", sha
        )
        .stdout.decode(errors="replace")
        .strip()
        for sha in found
    ]


def _used_by_worktree(cfg: Config, branch: str) -> bool:
    """True when a worktree has `branch` checked out (the caller's own checkout has not)."""
    out = solo_publish.git(cfg.root, "worktree", "list", "--porcelain").stdout
    return f"branch refs/heads/{branch}".encode() in out.splitlines()


def _detach(cfg: Config, base: str, default: str, branch: str) -> str:
    res = solo_publish.git(
        cfg.root,
        "checkout",
        "--detach",
        # git overwrites ignored files by default
        "--no-overwrite-ignore",
        base,
        check=False,
    )
    if res.returncode != 0:
        reason = " ".join(res.stderr.decode(errors="replace").split())
        raise SoloError(f"cannot detach at {base}: {reason}")
    head = solo_publish.git(cfg.root, "rev-parse", "--short", "HEAD")
    return (
        f"detached at {base} ({head.stdout.decode().strip()}): "
        f"{default} is used by another worktree; {branch} is kept"
    )


def is_ancestor(cfg: Config, old: str, new: str) -> bool:
    res = solo_publish.git(
        cfg.root, "merge-base", "--is-ancestor", old, new, check=False
    )
    # 1 means "no"; anything else is a failure of git itself
    if res.returncode not in (0, 1):
        first = res.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise SoloError(
            f"git merge-base failed: {first[0] if first else res.returncode}"
        )
    return res.returncode == 0


def fast_forward(cfg: Config, base: str) -> str:
    """Merge `base` into HEAD, fast-forward only; raises and changes nothing otherwise."""
    # a user's merge.autoStash must not stash the uncommitted changes
    res = solo_publish.git(
        cfg.root,
        "-c",
        "merge.autoStash=false",
        "merge",
        "--ff-only",
        # git overwrites ignored files by default
        "--no-overwrite-ignore",
        base,
        check=False,
    )
    if res.returncode != 0:
        # git names the files it would overwrite on the lines after the first one
        reason = " ".join(res.stderr.decode(errors="replace").split())
        raise SoloError(f"cannot fast-forward to {base}: {reason}")
    head = solo_publish.git(cfg.root, "rev-parse", "--short", "HEAD")
    return f"fast-forwarded to {head.stdout.decode().strip()} ({base})"


def wip_commit(cfg: Config, item_id: str) -> str:
    """Commit everything on the item branch as it is (no hooks, not pushed); the branch name."""
    branch, _default = _require_item_branch(cfg, item_id)
    _stage_all(cfg)
    # A commit records only the id of a nested repository: its files would be lost.
    raw = solo_publish.git(cfg.root, "diff", "--cached", "--raw", "-z").stdout
    for field in raw.split(b"\0"):
        if field.startswith(b":") and field.split()[1] == b"160000":
            raise SoloError("there is a new or changed nested repository")
    solo_publish.git(
        cfg.root,
        "commit",
        "--no-verify",
        "-m",
        f"WIP: {item_id} (saved before removing its worktree)",
    )
    return branch


def _stage_all(cfg: Config) -> None:
    solo_publish.git(cfg.root, "add", "-A")
    # never the tools' own state: `.flow/` (deskil flow runs) and `.solo/cache/` (texts for the CLI)
    solo_publish.git(
        cfg.root,
        "reset",
        "-q",
        "--",
        *(d.rstrip("/") for d in TOOL_STATE_DIRS),
        check=False,
    )
    _unstage_included(cfg)


# --- item ids and branches ---


def check_item_id(cfg: Config, item_id: str) -> str:
    if not re.fullmatch(rf"{re.escape(cfg.id_prefix)}-\d{{3,}}", item_id):
        raise SoloError(f"not an item id: {item_id!r} (expected {cfg.id_prefix}-NNN)")
    return item_id


def _check_no_other_changes(cfg: Config) -> None:
    """Refuse uncommitted changes outside the backlog: `squash_commit` would publish them."""
    _backlog, others = split_dirty(cfg)
    if not others:
        return
    names = ", ".join(others[:10])
    if len(others) > 10:
        names += f", and {len(others) - 10} more"
    hint = ""
    if solo_publish.SECURITY_MEMO_PATH in others:
        hint = f"; `deskil solo publish` can publish {solo_publish.SECURITY_MEMO_PATH}"
    raise SoloError(
        f"uncommitted changes outside the backlog: {names} (commit them first, "
        f"or set them aside with `git stash push -u -- <files>`{hint})"
    )


def create_branch(cfg: Config, item_id: str) -> str:
    """Cut `solo/<ID>` (or `solo/<ID>-N` when one exists) from origin's default branch.

    Uncommitted backlog and config changes are carried; any other change is refused.
    """
    check_item_id(cfg, item_id)
    _check_no_other_changes(cfg)
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin")
    refs = (
        solo_publish.git(
            cfg.root,
            "for-each-ref",
            "--format=%(refname:short)",
            "refs/heads/solo",
            "refs/remotes/origin/solo",
        )
        .stdout.decode()
        .split()
    )
    pattern = re.compile(rf"^solo/{re.escape(item_id)}(?:-(\d+))?$")
    taken = [
        int(m.group(1) or 1)
        for m in (pattern.match(r.removeprefix("origin/")) for r in refs)
        if m
    ]
    name = f"solo/{item_id}" if not taken else f"solo/{item_id}-{max(taken) + 1}"
    start = f"origin/{default}"
    switch(cfg, f"cannot create {name} from {start}", "-c", name, start, "--no-track")
    return name


def _require_item_branch(cfg: Config, item_id: str | None = None) -> tuple[str, str]:
    """The checked-out branch and the default branch, after checking it may be worked on."""
    branch = current_branch(cfg)
    default = solo_publish.default_branch(cfg.root)
    if branch == default:
        raise SoloError(f"refusing to work on the default branch ({default})")
    if not item_branch_re(cfg).match(branch):
        raise SoloError(
            f"{branch} is not an item branch (solo/{cfg.id_prefix}-NNN or solo/{cfg.id_prefix}-NNN-N)"
        )
    if item_id is not None and not re.fullmatch(
        rf"solo/{re.escape(item_id)}(?:-\d+)?", branch
    ):
        raise SoloError(f"the checked-out branch {branch} is not a branch of {item_id}")
    return branch, default


def squash_commit(cfg: Config, message_file: Path, follow_up: bool = False) -> str:
    """Everything on the item branch (commits and uncommitted changes) as one commit.

    With `follow_up` the existing commits are kept and the uncommitted changes become one more
    commit on top (a fix after the pull request was opened can then be pushed without force).
    """
    message = read_cache_text(cfg, message_file, "message", 20000)
    _branch, default = _require_item_branch(cfg)
    solo_publish.git(cfg.root, "fetch", "origin", check=False)
    base_ref = f"origin/{default}"
    base = (
        solo_publish.git(cfg.root, "merge-base", "HEAD", base_ref)
        .stdout.decode()
        .strip()
    )
    if follow_up:
        _check_no_copy_in_commits(cfg)  # the existing commits are kept
    _stage_all(cfg)
    tree = solo_publish.git(cfg.root, "write-tree").stdout.decode().strip()
    base_tree = (
        solo_publish.git(cfg.root, "rev-parse", f"{base}^{{tree}}")
        .stdout.decode()
        .strip()
    )
    if tree == base_tree:
        raise SoloError(
            "nothing to commit: the branch has no changes against " + base_ref
        )
    if follow_up:
        head_tree = (
            solo_publish.git(cfg.root, "rev-parse", "HEAD^{tree}")
            .stdout.decode()
            .strip()
        )
        if tree == head_tree:
            raise SoloError("nothing to commit: no changes on top of HEAD")
    else:
        solo_publish.git(cfg.root, "reset", "--soft", base)
    # the text that was checked is given on stdin: git does not read the path again
    solo_publish.git(cfg.root, "commit", "-F", "-", input=message.encode("utf-8"))
    return solo_publish.git(cfg.root, "rev-parse", "HEAD").stdout.decode().strip()


def create_pr(cfg: Config, item_id: str, title_file: Path, body_file: Path) -> str:
    """Push the item branch and open its pull request. Never merges."""
    check_item_id(cfg, item_id)
    title = (
        read_cache_text(cfg, title_file, "title", 1000)
        .strip()
        .splitlines()[0]
        .strip()[:256]
    )
    body = read_cache_text(cfg, body_file, "body", 60000)
    branch, default = _require_item_branch(cfg, item_id)
    solo_publish.git(cfg.root, "fetch", "origin", check=False)
    if not solo_publish.unmerged_commits(cfg, f"origin/{default}", "HEAD"):
        raise SoloError(f"{branch} has no commits beyond origin/{default}")
    push_current_branch(cfg)
    try:
        res = solo_proc.run_gh(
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
            body,
        )
    except solo_proc.ProcError as exc:
        raise SoloError(str(exc)) from exc
    if res.returncode != 0:
        first = (res.stderr or res.stdout).strip().splitlines()[:1]
        raise SoloError(f"gh pr create failed: {first[0] if first else res.returncode}")
    return res.stdout.strip().splitlines()[-1]


# --- pull requests of an item ---


def list_prs(cfg: Config, item_id: str) -> list[str]:
    check_item_id(cfg, item_id)
    return [
        f"#{p['number']} {'draft' if p.get('isDraft') else 'open'} {p['url']} "
        + " ".join(str(p.get("title", "")).split())
        for p in solo_gh.open_impl_prs(cfg)
        if p["item"] == item_id
    ]


def close_pr(cfg: Config, item_id: str, number: int) -> None:
    """Close one of the item's open implementation pull requests (the branch is kept)."""
    check_item_id(cfg, item_id)
    mine = {
        int(p["number"]) for p in solo_gh.open_impl_prs(cfg) if p["item"] == item_id
    }
    if number not in mine:
        raise SoloError(f"#{number} is not an open pull request of {item_id}")
    try:
        res = solo_proc.run_gh(cfg.root, "pr", "close", str(number))
    except solo_proc.ProcError as exc:
        raise SoloError(str(exc)) from exc
    if res.returncode != 0:
        first = (res.stderr or res.stdout).strip().splitlines()[:1]
        raise SoloError(f"gh pr close failed: {first[0] if first else res.returncode}")


# --- rejected findings ---


def remove_rejected(cfg: Config, ids: list[str]) -> list[str]:
    """Remove `rejected/<ID>.md` of each id. Nothing else can be removed through this."""
    rejected = cfg.backlog_dir / "rejected"
    root = cfg.root.resolve()
    walked = root
    for part in rejected.relative_to(
        cfg.root
    ).parts:  # no directory on the way may be a link
        walked = walked / part
        if walked.is_symlink():
            raise SoloError(
                f"refusing to remove through a symlink: {walked.relative_to(root)}"
            )
    paths = []
    for item_id in ids:
        check_item_id(cfg, item_id)
        path = rejected / f"{item_id}.md"
        if path.is_symlink():
            raise SoloError(f"refusing to remove a symlink: {path.name}")
        if not path.is_file():
            raise SoloError(f"no rejected findings file for {item_id}")
        paths.append(path)
    for path in paths:
        rel = path.relative_to(cfg.root).as_posix()
        tracked = solo_publish.git(
            cfg.root, "ls-files", "--error-unmatch", "--", rel, check=False
        )
        if tracked.returncode == 0:
            solo_publish.git(cfg.root, "rm", "-q", "--", rel)
        else:
            path.unlink()
    return list(ids)
