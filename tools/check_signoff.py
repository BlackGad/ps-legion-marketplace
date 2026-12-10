"""
Check that every commit of a fork pull request carries its author's Signed-off-by line.

Reads the commits through `gh api` with the workflow's read-only token (`GH_TOKEN`). Nothing from
the pull request is run, and only commit ids are printed, so names and messages stay data.
"""

import json
import os
import re
import subprocess
import sys

SIGNED_OFF = re.compile(r"^Signed-off-by: .*<([^<>\s]+)>\s*$", re.IGNORECASE | re.MULTILINE)


def unsigned_commits(commits: list[dict], owner: str) -> list[str]:
    """Return the ids of commits that need a sign-off but lack one."""
    missing = []
    for commit in commits:
        author = commit["author"] or {}
        if len(commit["parents"]) > 1 or author.get("login") == owner:
            continue
        email = commit["commit"]["author"]["email"].lower()
        signed = {found.lower() for found in SIGNED_OFF.findall(commit["commit"]["message"])}
        if email not in signed:
            missing.append(commit["sha"][:12])
    return missing


def read_commits(repository: str, number: str) -> list[dict]:
    """List the pull request's commits; a failed `gh` call raises and fails the check."""
    command = ["gh", "api", "--paginate", f"repos/{repository}/pulls/{int(number)}/commits", "--jq", ".[]"]
    output = subprocess.run(command, capture_output=True, text=True, check=True).stdout  # noqa: S603 - fixed command, no shell
    return [json.loads(line) for line in output.splitlines()]


def main() -> int:
    repository, number, owner = (os.environ[name] for name in ("REPOSITORY", "PR_NUMBER", "OWNER"))
    missing = unsigned_commits(read_commits(repository, number), owner)
    for sha in missing:
        print(f"missing Signed-off-by with the author's email: {sha}")
    if missing:
        print("See CONTRIBUTING.md: run `git commit -s` or add the sign-off to your branch.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
