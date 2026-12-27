"""solo_wiki: keep the project's wiki (a separate git repository) up to date from the sources.

The AI decides which pages say what; this module does the git work and the checks: the clone
under `.solo/cache/wiki`, the baseline (the source commit the pages were written from, kept in
the wiki as `.solo-baseline`), and what changed since.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import solo_branch
import solo_publish
from solo_config import (
    CONFIG_PATH,
    Config,
    SoloError,
    has_secret,
    read_cache_text,
)

MARKER = "<!-- solo:managed -->"
BASELINE_FILE = ".solo-baseline"
WIKI_CACHE = Path(".solo") / "cache" / "wiki"


# --- where the wiki is ---


def _origin_url(cfg: Config) -> str:
    res = solo_publish.git(cfg.root, "remote", "get-url", "origin", check=False)
    url = res.stdout.decode().strip()
    if res.returncode != 0 or not url:
        raise SoloError("cannot find the wiki: this repository has no `origin` remote")
    return url


def wiki_remote(cfg: Config) -> str:
    """The git URL of the wiki: `[wiki] remote`, or `<origin without .git>.wiki.git`."""
    if cfg.wiki_remote:
        return cfg.wiki_remote
    return _origin_url(cfg).rstrip("/").removesuffix(".git") + ".wiki.git"


def _web_repo_url(remote: str) -> str:
    """`https://host/owner/repo` for the wiki's git URL (best effort for other forms)."""
    base = remote.rstrip("/").removesuffix(".git").removesuffix(".wiki")
    m = re.match(r"^[\w.-]+@([\w.-]+):(.+)$", base)  # git@host:owner/repo
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    m = re.match(r"^ssh://(?:[\w.-]+@)?([\w.-]+)(?::\d+)?/(.+)$", base)
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    return base


def wiki_web_url(cfg: Config) -> str:
    return _web_repo_url(wiki_remote(cfg)) + "/wiki"


def wiki_link_base(cfg: Config) -> str:
    return wiki_web_url(cfg) + "/"


def wiki_dir(cfg: Config) -> Path:
    return cfg.root / WIKI_CACHE


def wiki_enabled(cfg: Config) -> bool:
    return bool(cfg.loop.get("update_wiki"))


def unclean_reason(cfg: Config) -> str | None:
    """Why the checkout is not a clean copy of origin's default branch, or None when it is.

    The loop's wiki worker reads the sources from the working tree and publishes without asking,
    so anything that is not on origin (uncommitted, untracked or unpushed) must not be there, and
    an older checkout must not be recorded as the newer baseline.
    """
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin")
    head, base = (
        solo_publish.git(cfg.root, "rev-parse", ref).stdout.strip()
        for ref in ("HEAD", f"origin/{default}")
    )
    if head != base:
        return f"HEAD is not origin/{default}"
    dirty = [path for _symbol, path in solo_branch.dirty_entries(cfg)]
    if dirty:
        return f"uncommitted changes ({', '.join(dirty[:3])})"
    return None


# --- the clone ---


@dataclass
class WikiState:
    branch: str
    baseline: str | None


def _wgit(cfg: Config, *args: str, check: bool = True, input: bytes | None = None):
    # No replacement objects: what the checks read must be the history that `push` sends.
    return solo_publish.git(
        wiki_dir(cfg),
        *args,
        check=check,
        input=input,
        env={"GIT_NO_REPLACE_OBJECTS": "1"},
    )


def _branch(cfg: Config) -> str:
    res = _wgit(cfg, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    name = res.stdout.decode().strip()
    if res.returncode != 0 or not name.startswith("origin/"):
        raise SoloError(
            "cannot find the default branch of the wiki (origin/HEAD is not set)"
        )
    return name.removeprefix("origin/")


def _baseline(cfg: Config) -> str | None:
    path = wiki_dir(cfg) / BASELINE_FILE
    if not path.is_file() or path.is_symlink():
        return None
    value = path.read_text(encoding="utf-8").strip()
    return value or None


def _has_commits(cfg: Config) -> bool:
    return (
        _wgit(cfg, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode == 0
    )


def sync(cfg: Config) -> WikiState | None:
    """Clone the wiki (or bring the clone up to date). None when the wiki does not exist yet.

    GitHub has no wiki repository until the first page is made in the web UI, and answers
    `Repository not found` (also for a private repository whose plan has no wikis).
    """
    target = wiki_dir(cfg)
    if not (target / ".git").is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        res = solo_publish.git(
            cfg.root,
            "clone",
            "--quiet",
            "--",
            wiki_remote(cfg),
            str(target),
            check=False,
        )
        if res.returncode != 0:
            err = res.stderr.decode(errors="replace")
            if re.search(
                r"not found|does not exist|does not appear to be a git repository",
                err,
                re.IGNORECASE,
            ):
                return None
            first = err.strip().splitlines()[:1]
            raise SoloError(
                f"git clone of the wiki failed: {first[0] if first else res.returncode}"
            )
    if _wgit(cfg, "status", "--porcelain").stdout.strip():
        raise SoloError(
            f"the wiki clone has uncommitted changes ({wiki_dir(cfg)}): commit or discard them first"
        )
    if not _has_commits(cfg):
        # an empty repository: the first page has not been made yet
        _wgit(cfg, "fetch", "origin", check=False)
        if (
            not _has_commits(cfg)
            and _wgit(
                cfg, "rev-parse", "--verify", "-q", "origin/HEAD", check=False
            ).returncode
            != 0
        ):
            return None
    _wgit(cfg, "fetch", "origin")
    _wgit(cfg, "remote", "set-head", "origin", "--auto", check=False)
    branch = _branch(cfg)
    _wgit(cfg, "checkout", "-q", "-B", branch, f"origin/{branch}")
    _wgit(cfg, "reset", "-q", "--hard", f"origin/{branch}")
    return WikiState(branch=branch, baseline=_baseline(cfg))


# --- what changed in the sources ---


def changed_sources(cfg: Config, baseline: str | None) -> list[str]:
    """Source files changed on origin's default branch since `baseline` (all of them when the
    baseline is unknown). The backlog directory and `.solo/` are never wiki material."""
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin")
    ref = f"origin/{default}"
    known = bool(baseline) and (
        solo_publish.git(
            cfg.root, "cat-file", "-e", f"{baseline}^{{commit}}", check=False
        ).returncode
        == 0
    )
    if known:
        out = solo_publish.git(
            cfg.root, "diff", "--name-only", "-z", "--no-renames", f"{baseline}..{ref}"
        ).stdout
    else:
        out = solo_publish.git(
            cfg.root, "ls-tree", "-r", "--name-only", "-z", ref
        ).stdout
    backlog = cfg.backlog_dir.relative_to(cfg.root).as_posix() + "/"
    names = out.decode("utf-8", errors="surrogateescape").split("\0")
    skip = (backlog, ".solo/", CONFIG_PATH.parent.as_posix() + "/")
    return sorted(n for n in names if n and not n.startswith(skip))


# --- pages ---


def list_pages(cfg: Config) -> list[tuple[str, bool]]:
    """`(page name, managed by solo)` for each top-level Markdown page of the wiki clone."""
    pages = []
    for path in sorted(wiki_dir(cfg).glob("*.md")):
        if path.is_symlink() or not path.is_file():
            continue
        first = path.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        pages.append((path.stem, first.strip() == MARKER))
    return pages


# --- checking, committing, showing and pushing the pages ---

PAGE_RE = re.compile(
    r"^(Home|Usage-[A-Za-z0-9._-]+|Reference-[A-Za-z0-9._-]+|Internals-[A-Za-z0-9._-]+|_Sidebar)\.md$"
)
BASELINE_RE = re.compile(r"^[0-9a-f]{40,64}\n?$")
LINK_RE = re.compile(r"\]\(wiki:([A-Za-z0-9._-]+)\)")


def _changes(cfg: Config) -> list[tuple[str, str]]:
    """`(status, path)` of what differs from the last commit in the wiki clone."""
    out = _wgit(
        cfg, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"
    ).stdout.decode("utf-8", errors="surrogateescape")
    entries = out.split("\0")
    changes = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        changes.append((xy, path))
    return changes


def _is_managed_text(text: str) -> bool:
    return text.split("\n", 1)[0].strip() == MARKER


def _outside_fences(text: str):
    """`(line_number, line)` of the lines that are not inside a code fence."""
    fenced = False
    for no, line in enumerate(text.split("\n")):
        if line.startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            yield no, line


def check_pages(cfg: Config) -> list[str]:
    """What is wrong with the changes in the wiki clone. Empty: they can be committed."""
    problems: list[str] = []
    root = wiki_dir(cfg)
    existing = {p.stem for p in root.glob("*.md") if p.is_file() and not p.is_symlink()}
    for xy, path in _changes(cfg):
        if path == BASELINE_FILE:
            if (root / path).is_symlink():
                problems.append(f"{path}: a symlink is not allowed")
            continue
        if not PAGE_RE.match(path):
            problems.append(
                f"{path}: not an allowed page name (Home, Usage-*, Reference-*, Internals-*, _Sidebar)"
            )
            continue
        target = root / path
        if target.is_symlink():
            problems.append(f"{path}: a symlink cannot be a page")
            continue
        tracked = "?" not in xy and "A" not in xy[0]
        if tracked:
            head = _wgit(cfg, "show", f"HEAD:{path}", check=False).stdout.decode(
                "utf-8", errors="replace"
            )
            if not _is_managed_text(head):
                problems.append(
                    f"{path}: a manual page (it has no {MARKER} mark): it is not changed or deleted"
                )
                continue
        if not target.exists():
            continue  # a managed page that was deleted
        text = target.read_text(encoding="utf-8", errors="replace")
        if not _is_managed_text(text):
            problems.append(f"{path}: the page must start with the mark {MARKER}")
        if has_secret(text):
            problems.append(
                f"{path}: the text looks like a secret (a token or a private key)"
            )
        for _no, line in _outside_fences(text):
            for name in LINK_RE.findall(line):
                if name not in existing:
                    problems.append(
                        f"{path}: the link to the page {name} points nowhere"
                    )
    return problems


def _rewrite_links(text: str, base: str) -> str:
    out = []
    fenced = False
    for line in text.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced:
            line = LINK_RE.sub(lambda m: f"]({base}{m.group(1)})", line)
        out.append(line)
    return "\n".join(out)


def commit(cfg: Config, message_file: Path) -> str:
    """Commit the checked changes of the wiki clone, recording the source commit they describe."""
    message = read_cache_text(cfg, message_file, "message", 20000)
    problems = check_pages(cfg)
    if problems:
        raise SoloError("the wiki changes are not accepted: " + "; ".join(problems[:5]))
    changed = [p for _xy, p in _changes(cfg) if p != BASELINE_FILE]
    if not changed:
        raise SoloError("nothing to commit: no page changed")
    base = wiki_link_base(cfg)
    for path in changed:
        target = wiki_dir(cfg) / path
        if target.is_file():
            text = target.read_text(encoding="utf-8")
            target.write_text(_rewrite_links(text, base), encoding="utf-8")
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin")
    head = (
        solo_publish.git(cfg.root, "rev-parse", f"origin/{default}")
        .stdout.decode()
        .strip()
    )
    baseline_file = wiki_dir(cfg) / BASELINE_FILE
    baseline_file.unlink(missing_ok=True)  # never write through a link
    baseline_file.write_text(head + "\n", encoding="utf-8")
    _wgit(cfg, "add", "-A")
    _wgit(cfg, "commit", "-q", "-F", "-", input=message.encode("utf-8"))
    return _wgit(cfg, "rev-parse", "--short", "HEAD").stdout.decode().strip()


def adopt(cfg: Config, page: str) -> None:
    """Make a hand-written page of an allowed name a managed one (commit only, no push).

    Its old text is replaced by the next write; the history stays in the wiki.
    """
    if not PAGE_RE.match(f"{page}.md"):
        raise SoloError(
            f"{page!r} is not an allowed page name (Home, Usage-*, Reference-*, Internals-*, _Sidebar)"
        )
    target = wiki_dir(cfg) / f"{page}.md"
    if target.is_symlink() or not target.is_file():
        raise SoloError(f"no page {page} in the wiki")
    if _wgit(cfg, "status", "--porcelain").stdout.strip():
        raise SoloError(
            "the wiki clone has uncommitted changes: commit or discard them first"
        )
    text = target.read_text(encoding="utf-8")
    if _is_managed_text(text):
        return
    target.write_text(f"{MARKER}\n{text}", encoding="utf-8")
    _wgit(cfg, "add", "--", f"{page}.md")
    _wgit(cfg, "commit", "-q", "-m", f"solo: adopt {page}")


def diff_text(cfg: Config, limit: int = 20000) -> str:
    """What `push` would publish: the commits of the clone that are not on the wiki yet."""
    branch = _branch(cfg)
    rng = f"origin/{branch}..HEAD"
    stat = _wgit(cfg, "diff", "--stat", rng).stdout.decode("utf-8", errors="replace")
    body = _wgit(cfg, "diff", rng).stdout.decode("utf-8", errors="replace")
    if not stat.strip() and not body.strip():
        return "no unpushed changes"
    text = stat + "\n" + body
    if len(text) > limit:
        text = text[:limit] + f"\n... (truncated: {len(text) - limit} more characters)"
    return text


def _raw_changes(cfg: Config, sha: str) -> list[tuple[str, str, str, str, str, str]]:
    """`(old_mode, new_mode, old_blob, new_blob, status, path)` of one commit against its parent."""
    out = _wgit(
        cfg, "diff-tree", "-r", "--raw", "--no-renames", "--no-commit-id", "-z", sha
    ).stdout
    parts = out.decode("utf-8", errors="surrogateescape").split("\0")
    rows = []
    for meta, path in zip(parts[0::2], parts[1::2], strict=False):
        fields = meta.lstrip(":").split()
        rows.append((fields[0], fields[1], fields[2], fields[3], fields[4][0], path))
    return rows


def _blob_text(cfg: Config, blob: str) -> str:
    return _wgit(cfg, "cat-file", "-p", blob).stdout.decode("utf-8", errors="replace")


def verify_unpushed(cfg: Config) -> None:
    """Check every commit that `push` would publish, not only the one `commit` made.

    A commit in the clone could come from anywhere; what is published must follow the same
    rules `commit` enforces: allowed page names, no symlinks, a managed mark on every page,
    no change to a manual page (except the commit of `adopt`), no secrets in text or messages.
    """
    git_dir = wiki_dir(cfg) / ".git"
    if _wgit(cfg, "for-each-ref", "refs/replace/").stdout.strip():
        raise SoloError(
            "refusing to push: the wiki clone has replace refs (refs/replace/)"
        )
    if (git_dir / "info" / "grafts").exists():
        raise SoloError(
            "refusing to push: the wiki clone has grafts (.git/info/grafts)"
        )
    branch = _branch(cfg)
    rng = f"origin/{branch}..HEAD"
    shas = _wgit(cfg, "rev-list", "--reverse", rng).stdout.decode().split()
    problems: list[str] = []
    # `diff-tree` shows nothing for a merge commit and has no parent to compare a root commit
    # with, so neither can be checked commit by commit: only plain commits are published.
    for flag, what in (
        ("--min-parents=2", "merge commit"),
        ("--max-parents=0", "root commit"),
    ):
        odd = _wgit(cfg, "rev-list", flag, rng).stdout.decode().split()
        problems += [f"{sha[:7]}: a {what} cannot be published" for sha in odd]
    if problems:
        raise SoloError(
            "refusing to push commits that were not checked: " + "; ".join(problems[:5])
        )
    for sha in shas:
        subject = _wgit(cfg, "log", "-1", "--format=%s", sha).stdout.decode().strip()
        message = _wgit(cfg, "log", "-1", "--format=%B", sha).stdout.decode()
        if has_secret(message):
            problems.append(f"{sha[:7]}: the commit message looks like a secret")
        rows = _raw_changes(cfg, sha)
        for old_mode, new_mode, old_blob, new_blob, status, path in rows:
            where = f"{sha[:7]} {path}"
            if path == BASELINE_FILE:
                if new_mode == "120000":
                    problems.append(f"{where}: a symlink is not allowed")
                elif status in "AM" and not BASELINE_RE.match(
                    _blob_text(cfg, new_blob)
                ):
                    problems.append(f"{where}: the baseline must be one commit id")
                continue
            if not PAGE_RE.match(path):
                problems.append(f"{where}: not an allowed page name")
                continue
            if new_mode == "120000":
                problems.append(f"{where}: a symlink cannot be a page")
                continue
            old = _blob_text(cfg, old_blob) if status in "MD" else ""
            new = _blob_text(cfg, new_blob) if status in "AM" else ""
            if status in "MD" and not _is_managed_text(old):
                adopting = (
                    subject == f"solo: adopt {path.removesuffix('.md')}"
                    and len(rows) == 1
                    and status == "M"
                    and new == f"{MARKER}\n{old}"
                )
                if not adopting:
                    problems.append(
                        f"{where}: a manual page (no {MARKER} mark) was changed or deleted"
                    )
                    continue
            if status in "AM":
                if not _is_managed_text(new):
                    problems.append(
                        f"{where}: the page does not start with the mark {MARKER}"
                    )
                if has_secret(new):
                    problems.append(f"{where}: the text looks like a secret")
    if problems:
        raise SoloError(
            "refusing to push commits that were not checked: " + "; ".join(problems[:5])
        )


def push(cfg: Config) -> str:
    """Publish the new commits of the clone to the wiki's default branch (never forced)."""
    branch = _branch(cfg)
    ahead = (
        _wgit(cfg, "rev-list", "--count", f"origin/{branch}..HEAD")
        .stdout.decode()
        .strip()
    )
    if ahead in ("", "0"):
        raise SoloError("nothing to push: the wiki is up to date")
    verify_unpushed(cfg)
    _wgit(cfg, "push", "origin", f"HEAD:refs/heads/{branch}")
    return f"{branch} ({ahead} commit(s))"
