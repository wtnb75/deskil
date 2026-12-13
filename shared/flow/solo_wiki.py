"""solo_wiki: keep the project's wiki (a separate git repository) up to date from the sources.

The AI decides which pages say what; this module does the git work and the checks: the clone
under `.solo/cache/wiki`, the baseline (the source commit the pages were written from, kept in
the wiki as `.solo-baseline`), and what changed since.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import solo_publish
from solo_config import CONFIG_PATH, Config, SoloError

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


# --- the clone ---


@dataclass
class WikiState:
    branch: str
    baseline: str | None


def _wgit(cfg: Config, *args: str, check: bool = True):
    return solo_publish.git(wiki_dir(cfg), *args, check=check)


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
            cfg.root, "clone", "--quiet", wiki_remote(cfg), str(target), check=False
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
