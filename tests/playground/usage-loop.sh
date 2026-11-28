#!/bin/sh
set -eu

export PATH="$HOME/.local/bin:$PATH"
source=/work/legion
demo=/work/demo
logs=/work/usage-evidence
member_model=gpt-5.4-mini
if [ -x /opt/usage/claude-token ]; then
    overseer=claude
    overseer_model=sonnet
    overseer_shim=claude-token
else
    overseer=codex
    overseer_model=gpt-5.4
    overseer_shim=codex-auth
fi
mkdir -p "$logs"

run_codex() {
    if [ "$overseer" = claude ]; then
        "$@"
        return
    fi
    remaining=$(( $(cat /opt/usage/deadline) - $(date +%s) ))
    if [ "$remaining" -le 0 ]; then
        printf '%s\n' 'usage: 30-minute deadline reached' >&2
        return 124
    fi
    timeout --signal=KILL "$remaining" "$@"
}

case "${1:-}" in
prepare)
    if [ -f "$logs/prepared" ]; then
        printf '%s\n' 'skip: usage preparation (already done)'
        exit 0
    fi
    sh "$source/install.sh" --source "$source" --yes
    legion status

    git init -b main "$demo"
    cd "$demo"
    git config user.name 'Usage Playground'
    git config user.email 'usage@example.invalid'
    printf '# Demo repository\n\nRun the tests with `python -m unittest`.\n' >AGENTS.md
    printf '__pycache__/\n' >.gitignore
    printf '"""Text helpers for the usage playground."""\n' >text_helpers.py
    cat >test_text_helpers.py <<'PY'
import unittest

import text_helpers


class TextHelperTests(unittest.TestCase):
    def test_module_imports(self):
        self.assertEqual(text_helpers.__name__, "text_helpers")
PY
    git add .gitignore AGENTS.md text_helpers.py test_text_helpers.py
    git commit -m 'test: seed usage playground'
    legion repository setup --repo "$demo" --mode shared --gate 'python -m unittest'
    git rm .legion/scripts/check-task.ps1
    printf '#!/bin/sh\nexec python -m unittest\n' >.legion/scripts/check-task.sh
    chmod +x .legion/scripts/check-task.sh
    sed -i 's/check-task\.ps1/check-task.sh/g' .legion/scripts/index.md .legion/configuration/workflow.md
    sed -i 's/Delivery: `merge-request`/Delivery: local commit and overseer review/' .legion/configuration/workflow.md
    git add .legion/scripts/check-task.sh .legion/scripts/index.md .legion/configuration/workflow.md
    git commit -m 'test: use a Linux gate and local delivery'
    .legion/scripts/check-task.sh
    test -z "$(git remote)"

    legion add "$overseer" --id overseer-a --source "$source" --yes
    legion add codex --id member-a --source "$source" --yes
    install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/member-a/auth.json"
    if [ "$overseer" = codex ]; then
        install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/overseer-a/auth.json"
    fi
    legion account add --id overseer-a --tool "$overseer" --command "/opt/usage/$overseer_shim"
    legion account add --id member-a --tool codex --command /opt/usage/codex-auth
    cat >>"$HOME/.legion/configuration/notes.md" <<NOTES

The owner approves this single ad hoc task, local commits, and running legion
without a tool-level sandbox inside this disposable container. Route all coding
to member-a at the light-tier model named in the request. Use $overseer_model for
overseer work. Higher tiers, extra tasks, external delivery, and channels are declined.
Keep all work in /work/demo. The overseer reviews the member's report itself.
NOTES
    legion status
    touch "$logs/prepared"
    printf '%s\n' 'prepare: ok'
    ;;
ping)
    cd "$demo"
    if [ "$overseer" = codex ]; then
        run_codex legion run --account overseer-a -- exec --sandbox read-only --json \
            -m "$overseer_model" 'Reply with only USAGE_OK. Do not use tools.' </dev/null >"$logs/codex-overseer-ping.log" 2>&1
        grep -q USAGE_OK "$logs/codex-overseer-ping.log"
    else
        legion run --account overseer-a -- -p --model sonnet --max-turns 1 \
            --max-budget-usd 0.25 --tools '' --strict-mcp-config --output-format json \
            'Reply with only USAGE_OK.' >"$logs/claude-ping.log" 2>&1
        grep -q USAGE_OK "$logs/claude-ping.log"
    fi
    run_codex legion run --account member-a -- exec --sandbox read-only --json \
        -m "$member_model" 'Reply with only USAGE_OK. Do not use tools.' </dev/null >"$logs/codex-ping.log" 2>&1
    grep -q USAGE_OK "$logs/codex-ping.log"
    printf '%s\n' 'ping: ok'
    ;;
oversee)
    cd "$demo"
    request=$(cat <<PROMPT
This is the owner's approved one-time usage playground. Continue as the Legion
overseer in /work/demo. Read the installed overseer skill and owner notes.
Take the repository lease and print its held status before taking any action.
Run one ad hoc Legion task with the member account and model in these
instructions. Ask the member to explicitly read its role instructions at
/work/legion/plugins/legion/skills/legion-member/SKILL.md and to add slugify(text)
to text_helpers.py, using
lowercase ASCII letters and digits and collapsing runs of other characters to
one hyphen with no leading or trailing hyphen. It must add a unittest, run the
gate, commit locally, and write a member report in .legion/temp. Write and commit
the running handoff row with the report and log paths before dispatch. Dispatch
through legion run and save the member's JSON event stream so the judge can see
its session and token usage. Run the member on $member_model. Use the installed
Codex member recipe, including its worker profile. Do not dispatch a reviewer.
Review the member's commit, test and report yourself. Record the verdict in
handoff, clear the running row and commit the handoff. Check the gate and that
there are no Git remotes. Release the lease before returning. Report each
stage with file paths and commit IDs. Do not read credential files, modify
account settings, or push. Report a failed stage instead of retrying it.
PROMPT
)
    if [ "$overseer" = codex ]; then
        request="$request
You are account overseer-a (tool codex). Keep this task within 60 tool calls.
Use your Codex exec process as the lease owner."
        run_codex legion run --account overseer-a -- exec --dangerously-bypass-approvals-and-sandbox \
            -C "$demo" --json -m "$overseer_model" "$request" </dev/null >"$logs/overseer.log" 2>&1
    else
        legion --account overseer-a --repo "$demo" --no-channel \
            --argument=-p --argument=--append-system-prompt "--argument=$request" \
            --argument=--model --argument=sonnet --argument=--max-turns --argument=60 \
            --argument=--max-budget-usd --argument=4.75 --argument=--output-format --argument=json \
            --argument=--permission-mode --argument=acceptEdits \
            "--argument=--allowedTools=Bash,Read,Edit,Write,Glob,Grep,Skill" \
            >"$logs/overseer.log" 2>&1
    fi
    printf '%s\n' 'oversee: finished (judge must verify the evidence)'
    ;;
*)
    printf '%s\n' 'usage: usage-loop.sh prepare | ping | oversee' >&2
    exit 2
    ;;
esac
