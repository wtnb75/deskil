What to look at, by the kind of an area. The kind of a file comes from its path (`deskil solo areas build` decides it with a table of path patterns; the model never decides it). A file of kind `unclassified` matches no pattern: read it, judge what it is, and name it in the report of the confirm step.

- code (programs and tests):
  1. correctness, 2. safety (with the project's note on its attack surface, if there is one, as the premise), 3. missing tests, 4. duplication or needless complexity,
  5. refactoring room (mixed responsibilities, files or functions that are too large, too much or too little abstraction),
  6. performance and usability as a whole (needless work, token use, error messages, `--help` matching the behavior, inconsistent command names or output),
  7. consistency with the documents (README, design documents and skill descriptions that disagree with the code).
- ci-build (`.github/workflows/`, `Taskfile.yml`, `pyproject.toml`, plugin manifests):
  triggers and permissions (`permissions:` as narrow as possible, no `pull_request_target` with a checkout of the PR code);
  third-party actions pinned (to a commit or a version); handling of secrets (never echoed, never exposed to a PR from a fork);
  differences between the project's local test and lint commands and CI; consistency with what the code assumes
  (for example the CI check names that a merge or release script waits for).
- flow-skill (`SKILL.md`, `flow.toml`, `prompts/`, `agents/*.md`, hooks):
  gaps in the state transitions (dead ends, states that cannot be reached, a missing `max_visits` on a loop);
  commands and arguments that are written but do not exist (check them against `--help`);
  `allowed-tools` wider than the skill needs;
  paths where the AI reads an outside string (an issue, a pull request, a file of the repository under review) and then runs it or acts on it (prompt injection);
  disagreement with the README and the design documents;
  in a skill or a flow that is distributed to other projects, an item ID of the backlog of the repository that ships it (it means nothing, or something else, in the project that runs it).
- docs (`README.md`, `docs/`):
  statements that differ from the current code; mentions of files, commands, options or items that do not exist; stale status of backlog items; the language rules of the project.
- config-data (`.solo/config.toml`, `.gitignore`, JSON, TOML and YAML data):
  safety of the commands that get executed (the `[commands]` table); settings that weaken a check (for example a `sensitive_paths` that matches nothing); unintended exclusions (an ignore pattern that hides a tracked or needed file); values that disagree with the code that reads them.
