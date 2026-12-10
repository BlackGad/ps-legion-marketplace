# Contributing

Thank you for helping. Contributions come under the project's [MIT license](LICENSE). You keep your copyright, and the maintainer decides what is merged.

## Sign your commits

Every commit needs a `Signed-off-by: Your Name <you@example.com>` line, which `git commit -s` adds. It confirms the [Developer Certificate of Origin 1.1](https://developercertificate.org/): you wrote the code or otherwise have the right to submit it under the project's license, and you answer for it. That covers code owned by your employer (get their permission), code copied from elsewhere (its license must allow this) and code written with AI tools (you check it and stand behind it).

The email must match the commit's author email. Pull requests from forks are checked for this.

Missing a sign-off? On your own branch:

```sh
git commit --amend -s --no-edit                  # the last commit
git rebase --signoff origin/main                 # every commit of the branch
git push --force-with-lease                      # only if already pushed
```

Rewriting your own branch and force-pushing it is fine.

## How to work

- For a large change, open an issue first and agree on the idea.
- Keep a pull request to one subject.
- Title it as a conventional commit, for example `fix(install): handle spaces in paths`.
- Before you push, run `uv run --no-project python tools/check.py` from the repository root.

[AGENTS.md](AGENTS.md) holds the rest of the repository rules.
