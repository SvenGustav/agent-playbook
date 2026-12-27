#!/usr/bin/env python3
"""Check the playbooks against the conventions stated in the README."""
from __future__ import annotations

import argparse
import contextlib
import io
import re
import shutil
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is missing. See 'Run the checks' in README.md.")

BANNED = {
    "\u2014": "em dash",
    "\u2013": "en dash",
    "\u201c": "curly quote",
    "\u201d": "curly quote",
    "\u2018": "curly apostrophe",
    "\u2019": "curly apostrophe",
}
MAX_WORDS = 900
LINK = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
# README.md and START-HERE.md name files in backticks instead of linking them.
NAMED_PATH = re.compile(r"`((?:playbooks|templates|bin|ci|scripts|tests)/[^`\s]*)`")


def check(path: Path, root: Path, require_shape: bool = True) -> tuple[list[str], int]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    problems: list[str] = []

    if require_shape:
        if not lines or not lines[0].startswith("# "):
            problems.append("no title on line 1")
        if "## When to use" not in text:
            problems.append("no '## When to use' section")

    words = len(text.split())
    if words > MAX_WORDS:
        problems.append(f"{words} words, limit {MAX_WORDS}")

    for char, name in BANNED.items():
        if char in text:
            number = next(i for i, line in enumerate(lines, 1) if char in line)
            problems.append(f"{name} on line {number}")

    for target in LINK.findall(text):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        if not ((root / target).exists() or (path.parent / target).exists()):
            problems.append(f"link does not resolve: {target}")

    return problems, words


def check_pointers(path: Path, root: Path, playbooks: list[Path]) -> list[str]:
    """The entry files are only useful if they name every playbook and nothing else."""
    text = path.read_text(encoding="utf-8")
    problems = [f"names a file that does not exist: {name}"
                for name in NAMED_PATH.findall(text) if not (root / name).exists()]
    problems += [f"does not name {playbook.relative_to(root)}"
                 for playbook in playbooks if str(playbook.relative_to(root)) not in text]
    return problems


def check_workflow(path: Path) -> list[str]:
    """A workflow template is only useful if it parses and declares its permissions."""
    problems: list[str] = []
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        return [f"does not parse: {str(error).splitlines()[0]}"]
    if not isinstance(document, dict):
        return ["top level is not a mapping"]
    # PyYAML reads a bare `on:` key as boolean True, the same YAML 1.1 quirk that turns
    # an unquoted NO into false.
    present = {"on" if key is True else key for key in document}
    for key in ("name", "on", "jobs"):
        if key not in present:
            problems.append(f"missing '{key}'")
    if "permissions" not in document:
        problems.append("no 'permissions' block, so the token keeps its defaults")
    jobs = document.get("jobs") or {}
    if not isinstance(jobs, dict) or not jobs:
        problems.append("no jobs")
    for name, job in (jobs or {}).items():
        if not isinstance(job, dict):
            problems.append(f"job {name} is not a mapping")
            continue
        if "timeout-minutes" not in job:
            problems.append(f"job {name} has no timeout")
    return problems


def lint(root: Path) -> int:
    failures = 0
    files = 0

    def show(path: Path, problems: list[str], note: str = "") -> None:
        nonlocal failures, files
        print(f"[{'FAIL' if problems else 'ok  '}] {path.relative_to(root)}{note}")
        for problem in problems:
            print(f"       {problem}")
        failures += bool(problems)
        files += 1

    playbooks = sorted((root / "playbooks").glob("*.md"))
    if not playbooks:
        print(f"no playbooks under {root}, so nothing was checked", file=sys.stderr)
        return 2

    for path in (root / "README.md", root / "START-HERE.md"):
        problems, words = check(path, root, require_shape=False)
        show(path, problems + check_pointers(path, root, playbooks), f" ({words} words)")

    for path in playbooks:
        problems, words = check(path, root)
        show(path, problems, f" ({words} words)")

    for path in sorted((root / "templates").glob("*.md")):
        problems, words = check(path, root, require_shape=False)
        show(path, problems, f" ({words} words)")

    for pattern in ("ci/*.yml", ".github/workflows/*.yml"):
        for path in sorted(root.glob(pattern)):
            show(path, check_workflow(path))

    print(f"\n{files} files, {failures} with problems")
    return 1 if failures else 0


def selftest() -> int:
    """Break one convention at a time in a copy and confirm the linter names it."""
    source = Path(__file__).resolve().parent.parent
    playbook = "playbooks/01-skills-as-procedural-memory.md"
    workflow = "ci/pr-gate.yml"

    def append(name: str, text: str):
        return lambda root: (root / name).write_text((root / name).read_text() + text)

    def replace(name: str, old: str, new: str):
        def plant(root: Path) -> None:
            text = (root / name).read_text()
            assert old in text, f"{name} no longer contains {old!r}"
            (root / name).write_text(text.replace(old, new))
        return plant

    cases = [
        ("em dash on line", append(playbook, "\nA dash \u2014 here.\n")),
        ("en dash on line", append(playbook, "\nPages 1\u20132.\n")),
        ("curly quote on line", append(playbook, "\n\u201cQuoted\u201d.\n")),
        ("curly apostrophe on line", append(playbook, "\nDon\u2019t.\n")),
        ("words, limit", append(playbook, "word " * MAX_WORDS)),
        ("link does not resolve", append(playbook, "\n[gone](gone.md#part)\n")),
        ("no title on line 1", replace(playbook, "# Skills as", "Skills as")),
        ("no '## When to use' section", replace(playbook, "## When to use", "## Usage")),
        ("does not name playbooks/", lambda root: (root / "playbooks/08-new.md").write_text(
            "# New\n\n## When to use\n\nNever.\n")),
        ("names a file that does not exist", lambda root: (root / playbook).unlink()),
        ("does not parse", append(workflow, "\n  : [\n")),
        ("no 'permissions' block", replace(workflow, "permissions:", "x-permissions:")),
        ("has no timeout", replace(workflow, "    timeout-minutes: 5\n", "")),
    ]
    failures = 0
    with tempfile.TemporaryDirectory() as raw:
        clean = Path(raw) / "clean"
        clean.mkdir()
        for name in ("README.md", "START-HERE.md"):
            shutil.copy(source / name, clean / name)
        for name in ("playbooks", "templates", "bin", "ci", "scripts", "tests", ".github"):
            shutil.copytree(source / name, clean / name)
        if lint(clean) != 0:
            print("selftest FAIL: clean copy does not lint")
            return 1
        print()
        for number, (expected, plant) in enumerate(cases):
            root = Path(raw) / f"case{number}"
            shutil.copytree(clean, root)
            plant(root)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = lint(root)
            caught = code == 1 and expected in output.getvalue()
            print(f"selftest {'ok  ' if caught else 'FAIL'} rejects: {expected}")
            failures += not caught
    print("\nselftest ok" if not failures else f"\nselftest FAILED, {failures} cases")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--root", default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    return lint(Path(args.root))


if __name__ == "__main__":
    sys.exit(main())
