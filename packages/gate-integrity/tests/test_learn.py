"""Verify the before/after examples in `learn/a-test-that-went-quiet.md` against `gate-integrity`."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final

LESSON: Final = Path(__file__).resolve().parents[3] / "learn" / "a-test-that-went-quiet.md"
TEST_FILE: Final = "tests/test_discount.py"
GIT: Final = shutil.which("git") or "git"
GIT_ENV: Final = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _fenced_blocks(path: Path, language: str) -> list[str]:
    """Return the contents of each fenced code block of `language` in a markdown file."""
    blocks: list[str] = []
    lines: list[str] | None = None
    opener = f"```{language}"
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        stripped = line.strip()
        if lines is None:
            if stripped == opener:
                lines = []
        elif stripped == "```":
            blocks.append("".join(lines))
            lines = None
        else:
            lines.append(line)
    return blocks


def _lesson_examples() -> tuple[str, str, str, str]:
    """Return `(before, after_skip, after_approx, reason_message)` from the lesson page."""
    before, after_skip, after_approx = _fenced_blocks(LESSON, "python")
    [reason_message] = [block for block in _fenced_blocks(LESSON, "text") if "\nGate-change:" in block]
    return before, after_skip, after_approx, reason_message.strip()


def _git(repo: Path, *args: str) -> str:
    argv = [GIT, "-C", str(repo), *args]
    done = subprocess.run(argv, capture_output=True, text=True, check=True, env=GIT_ENV)  # noqa: S603 - test argv
    return done.stdout.strip()


def _compare_two_commits(repo: Path, before: str, after: str, message: str) -> subprocess.CompletedProcess[str]:
    """Build a two-commit repo from `before` and `after` and run `gate-integrity` across it."""
    _ = _git(repo, "init", "-q", "-b", "main")
    target = repo / TEST_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(before, encoding="utf-8")
    _ = _git(repo, "add", TEST_FILE)
    _ = _git(repo, "commit", "-qm", "test: add discount check")
    base = _git(repo, "rev-parse", "HEAD")
    _ = target.write_text(after, encoding="utf-8")
    _ = _git(repo, "add", TEST_FILE)
    _ = _git(repo, "commit", "-qm", message)
    return subprocess.run(  # noqa: S603 - this interpreter, test argv
        [sys.executable, "-m", "gate_integrity", base, "--head", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env=GIT_ENV,
        timeout=120,
    )


def test_skipped_test_example_exits_1_without_a_reason(tmp_path: Path) -> None:
    before, after_skip, _, _ = _lesson_examples()
    done = _compare_two_commits(tmp_path, before, after_skip, "test: skip discount check")
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"{TEST_FILE}: test skipped or focused:" in done.stdout
    assert "@pytest.mark.skip" in done.stdout
    assert "Gate-change: <reason>" in done.stderr


def test_skipped_test_example_exits_0_with_a_recorded_reason(tmp_path: Path) -> None:
    before, after_skip, _, reason_message = _lesson_examples()
    done = _compare_two_commits(tmp_path, before, after_skip, reason_message)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"{TEST_FILE}: test skipped or focused:" in done.stdout
    assert "reason recorded by a Gate-change: line" in done.stdout
    assert done.stderr == ""


def test_approx_weakening_example_exits_0(tmp_path: Path) -> None:
    before, _, after_approx, _ = _lesson_examples()
    assert "== 85" in before
    assert "pytest.approx(85, abs=1)" in after_approx
    done = _compare_two_commits(tmp_path, before, after_approx, "test: loosen discount assertion")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == "gate integrity: no weakened gate in the diff"
    assert done.stderr == ""
