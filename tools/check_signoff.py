"""
Check that every commit of a fork pull request carries its author's Signed-off-by line.

Reads the pull request through the GitHub API with the workflow's read-only token. Nothing from
the pull request is run, and only commit ids are printed, so names and messages stay data.
"""

import json
import os
import re
import sys
import urllib.request

API = "https://api.github.com"
SIGNED_OFF = re.compile(r"^Signed-off-by: .*<([^<>\s]+)>\s*$", re.IGNORECASE | re.MULTILINE)


def unsigned_commits(pull: dict, commits: list[dict], owner: str) -> list[str]:
    """Return the ids of commits that need a sign-off but lack one; empty for a same-repository pull request."""
    head_repo = pull["head"]["repo"]
    if head_repo is not None and head_repo["full_name"] == pull["base"]["repo"]["full_name"]:
        return []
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


def _get(url: str, token: str) -> list | dict:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})  # noqa: S310 - fixed https API host
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https API host
        return json.load(response)


def main() -> int:
    token, repository, number, owner = (os.environ[name] for name in ("GITHUB_TOKEN", "REPOSITORY", "PR_NUMBER", "OWNER"))
    pull_url = f"{API}/repos/{repository}/pulls/{int(number)}"
    pull = _get(pull_url, token)
    commits: list[dict] = []
    page = 1
    while batch := _get(f"{pull_url}/commits?per_page=100&page={page}", token):
        commits.extend(batch)  # pyright: ignore[reportArgumentType]
        page += 1
    missing = unsigned_commits(pull, commits, owner)  # pyright: ignore[reportArgumentType]
    for sha in missing:
        print(f"missing Signed-off-by with the author's email: {sha}")
    if missing:
        print("See CONTRIBUTING.md: run `git commit -s` or add the sign-off to your branch.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
