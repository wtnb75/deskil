"""CI runs the TypeScript tests of the plugins, which need Claude Code."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_ci_installs_claude_code_and_runs_the_mod_tests():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    job = ci.split("\n  test-mod:\n", 1)[1]
    # npm 12 blocks install scripts by default; without the flag `claude` has no binary.
    install = job.index(
        "run: npm install -g --allow-scripts=@anthropic-ai/claude-code"
        " @anthropic-ai/claude-code@latest\n"
    )
    assert install < job.index("run: task test:mod\n")
