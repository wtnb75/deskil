"""Helpers shared by the solo tests: a git repository with a bare origin."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import solo_config as sc

ITEM = '+++\ntitle = "t"\nstatus = "todo"\npriority = "P2"\ncreated = 2026-12-08\n+++\n'


def git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return res.stdout


def stage_exact_path(
    cwd: Path, path: str, text: str, env=None, mode: str = "100644"
) -> None:
    """Add `path` to the index with exactly this spelling.

    A case-insensitive filesystem would fold `.Claude/` into an existing `.claude/`.
    With mode 120000 (symlink) `text` is the target; with 160000 (gitlink) it is a commit id.
    """
    blob = text
    if mode != "160000":
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=cwd,
            input=text,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    subprocess.run(
        ["git", "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}"],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
    )


def push_exact_path(
    repo: SimpleNamespace,
    branch: str,
    path: str,
    text: str,
    index: Path,
    mode: str = "100644",
) -> None:
    """Add `path` to origin's `branch` through a temporary index (no working tree)."""
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}

    def run(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=repo.work,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    run("read-tree", f"origin/{branch}")
    stage_exact_path(repo.work, path, text, env=env, mode=mode)
    commit = run("commit-tree", run("write-tree"), "-p", f"origin/{branch}", "-m", "x")
    run("push", "-q", "origin", f"{commit}:refs/heads/{branch}")


def item_text(
    title: str = "t",
    status: str = "todo",
    priority: str = "P2",
    depends: list[str] | None = None,
    closed: str | None = None,
    body: str = "",
    modules: list[str] | None = None,
) -> str:
    lines = ["+++", f'title = "{title}"', f'status = "{status}"']
    if priority:
        lines.append(f'priority = "{priority}"')
    if depends:
        lines.append("depends = [" + ", ".join(f'"{d}"' for d in depends) + "]")
    if modules:
        lines.append("modules = [" + ", ".join(f'"{m}"' for m in modules) + "]")
    lines.append("created = 2026-12-08")
    if closed:
        lines.append(f"closed = {closed}")
    lines += ["+++", "", body]
    return "\n".join(lines) + "\n"


def make_repo(tmp_path: Path, config: str = "") -> SimpleNamespace:
    """A bare `origin`, a `seed` clone that pushes to it, and `work`, a clone of origin."""
    origin = tmp_path / "origin.git"
    origin.mkdir()
    git(origin, "init", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    (seed / "docs/backlog").mkdir(parents=True)
    (seed / "docs/backlog/B-001.md").write_text(ITEM, encoding="utf-8")
    (seed / "docs/backlog/B-003.md").write_text(ITEM, encoding="utf-8")
    (seed / ".solo").mkdir()
    (seed / ".solo/config.toml").write_text(config, encoding="utf-8")
    (seed / ".gitignore").write_text(".solo/cache/\n", encoding="utf-8")
    (seed / "src").mkdir()
    (seed / "src/x.py").write_text("x = 1\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "seed")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "origin", "main")
    work = tmp_path / "work"
    git(tmp_path, "clone", str(origin), str(work))
    cfg = sc.load_config(work)
    return SimpleNamespace(origin=origin, seed=seed, work=work, cfg=cfg)


def commit_on_origin(repo, files):
    """Push `files` to origin's main without fetching in `work` (a stale checkout)."""
    for rel, text in files.items():
        path = repo.seed / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-qm", "x")
    git(repo.seed, "push", "-q", "origin", "main")


def push_to_main(
    repo: SimpleNamespace, files: dict[str, str], message: str = "x"
) -> None:
    """Commit `files` (path -> text) on origin's main through the seed clone; fetch in work."""
    for rel, text in files.items():
        p = repo.seed / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-m", message)
    git(repo.seed, "push", "origin", "main")
    git(repo.work, "fetch", "origin")


def make_wiki(
    tmp_path: Path, branch: str = "master", home: str = "Welcome to the wiki!\n"
) -> SimpleNamespace:
    """A bare repository that plays the wiki, with one hand-written page (`Home.md`)."""
    bare = tmp_path / "wiki-remote.git"
    bare.mkdir()
    git(bare, "init", "--bare", "-b", branch)
    seed = tmp_path / "wiki-seed"
    seed.mkdir()
    git(seed, "init", "-b", branch)
    (seed / "Home.md").write_text(home, encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "Initial Home page")
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "origin", branch)
    return SimpleNamespace(bare=bare, seed=seed, branch=branch)


def wiki_cfg(repo: SimpleNamespace, remote: Path | str, extra: str = ""):
    """The project config with `[wiki] remote` pointing at `remote` (written to the work tree)."""
    (repo.work / ".solo/config.toml").write_text(
        f'[wiki]\nremote = "{remote}"\n{extra}', encoding="utf-8"
    )
    return sc.load_config(repo.work)
