#!/usr/bin/env python3
"""Backlog reference gate: markdown links must resolve, prose mentions must not be mistaken for them.

Added after the restructure audit produced three "broken" hits that were not broken:
`apps/sentiment/tests_scoring.py` (an app deleted later, named in archived prose),
`apps/users/views.py` (a bug description from before a rename) and HomeServer's
`docs/runbooks/minio.md` (another repository's path). Rewriting verbatim archive text to
satisfy a link checker would be the wrong trade, and a gate that reports those as failures
gets ignored, which is worse than no gate. So: only Markdown links and index pointers are
required to resolve, and the check can still fail -- `--self-test` proves it.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INDEX = REPO / "BACKLOG.md"
ARCHIVE = REPO / "BACKLOG_ARCHIVE.md"
EXTERNAL_REPOS = ("HomeServer",)

LINK_RE = re.compile(r"\[[^\]]*\]\((?!https?://|mailto:|#[^)])([^)#]+)")
ISSUE_RE = re.compile(r"#(\d+)")
CODE_REF_RE = re.compile(r"`(apps/[A-Za-z0-9_/.]+|docs/[A-Za-z0-9_/.]+|scripts/[A-Za-z0-9_/.]+)`")
ROW_HEAD_RE = re.compile(r"^\|\s*\[#(\d+)\]")


def markdown_link_failures(text, source):
    failures = []
    for target in LINK_RE.findall(text):
        candidate = (REPO / target.strip()).resolve()
        if not candidate.exists():
            failures.append(f"{source}: markdown link target missing: {target}")
    return failures


def index_pointer_failures(text, source):
    """In the thin index, a backticked path is a live pointer and must exist.

    In the archive it is quoted history and is deliberately not checked, because the file
    it names may have been deleted by the very change the entry describes.
    """
    failures = []
    for reference in CODE_REF_RE.findall(text):
        if any(external in reference for external in EXTERNAL_REPOS):
            continue
        if "*" in reference:
            continue
        if not (REPO / reference).exists():
            failures.append(f"{source}: index pointer missing: {reference}")
    return failures


def referring_files_failure():
    """Every document that points at BACKLOG.md must point at a file that exists."""
    failures = []
    for path in REPO.rglob("*.md"):
        if path.name.startswith("BACKLOG"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for target in LINK_RE.findall(text):
            if "BACKLOG" in target and not (path.parent / target).resolve().exists() \
               and not (REPO / target).exists():
                failures.append(f"{path.relative_to(REPO)}: dangling pointer to the backlog: {target}")
    return failures


def issue_state_failures(text, source, states):
    """Table rows must not present a CLOSED issue as open work.

    Only table rows are checked. ``BACKLOG.md``'s own convention is that a closing issue's
    row leaves the file, so a row naming a closed issue is drift; prose that records history
    (for example the sentence about what closed on 2026-11-18) is not. That distinction is the
    whole design, not a detail.
    """
    failures = []
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        for number in ISSUE_RE.findall(line):
            if states.get(int(number)) == "CLOSED":
                failures.append(
                    f"{source}: closed issue #{number} is still listed as open work: "
                    f"{line.strip()[:100]}"
                )
    return failures


def missing_open_row_failures(text, states):
    """Every OPEN issue must head a table row.

    The forward check (``--check-issue-state``) catches a closed issue still listed as
    work; this is the other direction — an open issue with no row at all, which the
    forward check cannot see because there is nothing to judge. Only a row whose first
    cell links the issue counts: an incidental mention inside another row's prose (for
    example "#136 blocks #137") must not satisfy it.
    """
    row_heads = set()
    for line in text.splitlines():
        match = ROW_HEAD_RE.match(line.lstrip())
        if match:
            row_heads.add(int(match.group(1)))
    return [
        f"open issue #{number} has no table row in the index"
        for number, state in sorted(states.items())
        if state == "OPEN" and number not in row_heads
    ]


def fetch_issue_states():
    """One call, not one per issue. Fails loudly: a networking check that skips itself is not a check."""
    proc = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--limit", "500",
         "--json", "number,state"],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise SystemExit(
            "--check-issue-state needs gh on PATH and an authenticated session; refusing to "
            f"silently skip. gh said: {proc.stderr.strip()[:200]}"
        )
    return {item["number"]: item["state"] for item in json.loads(proc.stdout)}


def self_test():
    """The gate must be able to fail. Each fixture is a defect that has to be caught."""
    fixtures = [
        ("dangling markdown link", "see [the issue](docs/does-not-exist.md)"),
        ("dangling index pointer", "handled in `apps/core/no_such_module.py`"),
    ]
    caught = 0
    for label, text in fixtures:
        found = markdown_link_failures(text, "fixture") + index_pointer_failures(text, "fixture")
        if found:
            caught += 1
            print(f"  caught: {label} -> {found[0].split(': ', 1)[1]}")
        else:
            print(f"  MISSED: {label}")
    # And the case that must NOT fail: the real archive, which quotes paths that were
    # deleted after the entries were written. Asserted against the file itself, so the
    # fixture cannot drift into checking something the gate never does.
    archive_text = ARCHIVE.read_text(encoding="utf-8")
    prose_mentions = CODE_REF_RE.findall(archive_text)
    missing_in_reality = [reference for reference in prose_mentions if not (REPO / reference).exists()]
    if not missing_in_reality:
        print("  VACUOUS: the archive no longer names any deleted path, so this proves nothing")
        return False
    link_only_failures = markdown_link_failures(archive_text, ARCHIVE.name)
    print(
        f"  archive prose: {len(missing_in_reality)} deleted-path mention(s) present "
        f"(e.g. {missing_in_reality[0]}), flagged as link failures: {len(link_only_failures)}"
    )
    # Issue-state fixtures use a fake map, so the self-test stays offline.
    closed_row = "| [#141](https://example.invalid/141) | still treated as open work | |"
    if issue_state_failures(closed_row, "fixture", {141: "CLOSED"}):
        caught += 1
        print("  caught: closed issue listed as open work")
    else:
        print("  MISSED: closed issue listed as open work")
    if issue_state_failures(closed_row, "fixture", {141: "OPEN"}):
        print("  MISSED: an open issue was flagged as closed")
        return False
    if issue_state_failures("Prose: #141 closed 2026-11-18 via PR #174.",
                            "fixture", {141: "CLOSED"}):
        print("  MISSED: prose history was treated as an open-work row")
        return False
    # Reverse direction: an OPEN issue with no row must be caught.
    if missing_open_row_failures("| [#2](https://example.invalid/2) | a | |",
                                 {1: "OPEN", 2: "OPEN"}):
        caught += 1
        print("  caught: open issue with no row")
    else:
        print("  MISSED: open issue with no row")
    # Controls that must NOT fail: a closed issue without a row, and a row head that
    # carries the issue while its prose mentions another one.
    if missing_open_row_failures("| [#2](https://example.invalid/2) | a | |",
                                 {1: "CLOSED", 2: "OPEN"}):
        print("  MISSED: a closed issue without a row was reported")
        return False
    if missing_open_row_failures(
            "| [#1](https://example.invalid/1) | a | |\n| [#2](https://example.invalid/2) | see #1 | |",
            {1: "OPEN", 2: "OPEN"}):
        print("  MISSED: an issue with its own row was reported missing")
        return False
    return caught == len(fixtures) + 2 and not link_only_failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true", help="prove the gate can fail")
    parser.add_argument(
        "--check-issue-state", action="store_true",
        help="networked and opt-in: fail when a BACKLOG table row names a closed issue. "
             "Not run in CI, which has no network at this step.",
    )
    parser.add_argument(
        "--check-missing-open", action="store_true",
        help="networked and opt-in: fail when an OPEN issue heads no BACKLOG table row. "
             "The reverse of --check-issue-state; also not run in CI.",
    )
    args = parser.parse_args()

    if args.self_test:
        print("running gate self-test", flush=True)
        return 0 if self_test() else 1

    failures = []
    for path in (INDEX, ARCHIVE):
        text = path.read_text(encoding="utf-8")
        failures += markdown_link_failures(text, path.name)
        if path == INDEX:
            failures += index_pointer_failures(text, path.name)
    failures += referring_files_failure()
    if args.check_issue_state or args.check_missing_open:
        states = fetch_issue_states()
        index_text = INDEX.read_text(encoding="utf-8")
        if args.check_issue_state:
            failures += issue_state_failures(index_text, INDEX.name, states)
        if args.check_missing_open:
            failures += missing_open_row_failures(index_text, states)

    print(f"backlog reference gate: {len(failures)} failure(s)", flush=True)
    for failure in failures:
        print(f"  {failure}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
