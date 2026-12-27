"""solo_lint: format checks for backlog items and the config."""

from __future__ import annotations

import datetime
import re
from pathlib import Path

import solo_security
import solo_skills
from solo_config import CONFIG_PATH, Config, config_problems
from solo_items import (
    ACCEPTANCE_HEADING,
    PRIORITY_VALUES,
    STATUS_VALUES,
    Item,
    criteria,
)


def config_lint(root: Path) -> list[str]:
    return [f"{CONFIG_PATH.as_posix()}: {m}" for m in config_problems(root)]


def sensitive_paths_lint(root: Path, config: Config) -> list[str]:
    """A warning for each `[security] sensitive_paths` glob that matches no tracked file.

    It uses the same check as `security-signals` (`matches_glob` on `git ls-files`).
    """
    return [
        f"{CONFIG_PATH.as_posix()}: security.sensitive_paths: no file matches {g!r}"
        for g in solo_security.unmatched_globs(config)
    ]


def protected_paths_lint(root: Path, config: Config) -> list[str]:
    """A warning for each `[security] protected_paths` entry that matches no tracked file."""
    return [
        f"{CONFIG_PATH.as_posix()}: security.protected_paths: no file matches {p!r}"
        for p in solo_security.unmatched_protected_paths(config)
    ]


def skills_lint(
    root: Path, config: Config, skills_dir: Path | None = None
) -> list[str]:
    """Problems of `[skills]` against the solo plugin's skills (none when the plugin is not found)."""
    if not config.skills:
        return []
    found = skills_dir or solo_skills.find_skills_dir(root)
    return [
        f"{CONFIG_PATH.as_posix()}: {m}"
        for m in solo_skills.lint_problems(config.skills, found)
    ]


def _cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Each dependency cycle once, as the list of its members."""
    found: list[list[str]] = []
    seen_sets: set[frozenset[str]] = set()
    done: set[str] = set()

    def visit(node: str, path: list[str]) -> None:
        if node in path:
            cycle = path[path.index(node) :]
            key = frozenset(cycle)
            if key not in seen_sets:
                seen_sets.add(key)
                found.append(cycle)
            return
        if node in done:
            return
        for nxt in graph.get(node, []):
            if nxt in graph:
                visit(nxt, [*path, node])
        done.add(node)

    for start in graph:
        visit(start, [])
    return found


def dependency_problems(item_id: str, deps: list[str], ids: set[str]) -> list[str]:
    """Messages for dependencies on itself or on items that do not exist."""
    out: list[str] = []
    for d in deps:
        if d == item_id:
            out.append(f"{item_id} depends on itself")
        elif d not in ids:
            out.append(f"dependency {d} does not exist")
    return out


def _lint_item(
    item: Item,
    rel: str,
    ids: set[str],
    modules: set[str] | None = None,
    categories: list[str] | None = None,
) -> list[str]:
    out: list[str] = []

    def add(line: int, msg: str) -> None:
        out.append(f"{rel}:{line}: {msg}")

    def at(key: str) -> int:
        return item.meta_lines.get(key, 1)

    for p in item.problems:
        add(p.line, p.message)
    if item.problems and not item.meta:
        return out
    title = item.meta.get("title")
    if not isinstance(title, str) or not title.strip():
        add(at("title"), "title must be a non-empty string")
    status = item.status
    if status not in STATUS_VALUES:
        add(at("status"), f"status must be one of {', '.join(STATUS_VALUES)}")
    if "priority" in item.meta and item.priority not in PRIORITY_VALUES:
        add(at("priority"), f"priority must be one of {', '.join(PRIORITY_VALUES)}")
    if status in ("todo", "ready") and "priority" not in item.meta:
        add(1, f"priority is required for {status} items")
    for key in ("created", "closed"):
        if key in item.meta and not isinstance(item.meta[key], datetime.date):
            add(at(key), f"{key} must be a date (YYYY-MM-DD)")
    if status in ("todo", "ready") and "closed" in item.meta:
        add(at("closed"), f"closed must not be set on a {status} item")
    if status in ("done", "dropped") and "closed" not in item.meta:
        add(1, f"closed is required for {status} items")
    if "depends" in item.meta:
        deps = item.meta["depends"]
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            add(at("depends"), "depends must be an array of item ids")
        else:
            for msg in dependency_problems(item.id, deps, ids):
                add(at("depends"), msg)
    if "parallel" in item.meta and not isinstance(item.meta["parallel"], bool):
        add(at("parallel"), "parallel must be true or false")
    if "modules" in item.meta:
        names = item.meta["modules"]
        if not isinstance(names, list) or not all(isinstance(m, str) for m in names):
            add(at("modules"), "modules must be an array of module names")
        else:
            declared = modules or set()
            for name in dict.fromkeys(names):
                if name not in declared:
                    add(
                        at("modules"),
                        f"module {name!r} is not declared in [modules.<name>] of "
                        f"{CONFIG_PATH.as_posix()}",
                    )
    if "category" in item.meta:
        value = item.meta["category"]
        declared_categories = categories if categories is not None else []
        if not isinstance(value, str):
            add(at("category"), "category must be a string (one category)")
        elif value not in declared_categories:
            add(
                at("category"),
                f"category {value!r} is not one of the categories "
                f"({', '.join(declared_categories)}; see [categories] of "
                f"{CONFIG_PATH.as_posix()})",
            )
    cs = criteria(item)
    if status == "ready" and not cs:
        add(1, f"ready items need at least one checkbox under {ACCEPTANCE_HEADING}")
    if not cs:
        for no in range(item.body_start, len(item.lines)):
            line = item.lines[no]
            variant = re.match(r"^## accept", line, re.IGNORECASE) or line.startswith(
                "## 受け入れ"
            )
            if variant and line.rstrip() != ACCEPTANCE_HEADING:
                add(no + 1, f"the heading must be exactly {ACCEPTANCE_HEADING}")
    return out


def new_depends_problems(item_id: str, deps: list[str], items: list[Item]) -> list[str]:
    """Problems that setting `deps` as the dependencies of `item_id` would cause.

    Uses the same checks as `lint`: itself, missing items and cycles through the item.
    """
    out = dependency_problems(item_id, deps, {i.id for i in items})
    graph = {i.id: i.depends for i in items}
    graph[item_id] = deps
    for cycle in _cycles(graph):
        if item_id in cycle:
            out.append("dependency cycle: " + " -> ".join([*cycle, cycle[0]]))
    return out


def lint(root: Path, config: Config, items: list[Item]) -> list[str]:
    """Problems as `<path>:<line>: <message>`, paths relative to `root`."""
    out = config_lint(root)
    out.extend(sensitive_paths_lint(root, config))
    out.extend(protected_paths_lint(root, config))
    out.extend(skills_lint(root, config))
    ids = {i.id for i in items}
    name_re = re.compile(rf"^{re.escape(config.id_prefix)}-\d{{3,}}\.md$")
    if config.backlog_dir.is_dir():
        for base in (config.backlog_dir, config.backlog_dir / "archive"):
            for p in sorted(base.glob(f"{config.id_prefix}-*.md")):
                if not name_re.match(p.name):
                    rel = p.relative_to(root).as_posix()
                    out.append(
                        f"{rel}: file name must look like {config.id_prefix}-NNN.md"
                    )
    for item in items:
        out.extend(
            _lint_item(
                item,
                item.path.relative_to(root).as_posix(),
                ids,
                set(config.modules),
                config.categories,
            )
        )
    by_id = {i.id: i for i in items}
    graph = {i.id: i.depends for i in items}
    for cycle in _cycles(graph):
        first = by_id[cycle[0]]
        rel = first.path.relative_to(root).as_posix()
        out.append(
            f"{rel}:{first.meta_lines.get('depends', 1)}: dependency cycle: "
            + " -> ".join([*cycle, cycle[0]])
        )
    return out
