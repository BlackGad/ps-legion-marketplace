#!/bin/sh
set -eu

export PATH="$HOME/.local/bin:$PATH"
source=/work/legion
demo=/work/demo
logs=/work/usage-evidence
if [ -x /opt/usage/claude-token ]; then
    overseer=claude
    overseer_shim=claude-token
    overseer_instruction='Use Claude Sonnet for overseer work.'
else
    overseer=codex
    overseer_shim=codex-auth
    overseer_instruction="Use the Codex account's CLI default model for overseer work."
fi

stage=${1:-}
step='create the evidence directory'
log=
exec 3>&2

fail() {
    trap - 0
    if [ -n "$log" ]; then
        printf '%s: %s (evidence: %s)\n' "$stage" "$1" "$log" >&3
    else
        printf '%s: %s\n' "$stage" "$1" >&3
    fi
    exit 1
}

run_codex() {
    if [ "$overseer" = claude ]; then
        "$@"
        return
    fi
    deadline=$(cat /opt/usage/deadline 2>/dev/null) || deadline=
    case "$deadline" in
        ''|*[!0-9]*)
            printf '%s\n' 'usage: deadline unavailable' >&2
            return 1
            ;;
    esac
    remaining=$(( deadline - $(date +%s) ))
    if [ "$remaining" -le 0 ]; then
        printf '%s\n' 'usage: 30-minute deadline reached' >&2
        return 124
    fi
    timeout --signal=KILL "$remaining" "$@"
}

# Model output can contain credentials. Emit only fixed reasons matched in the evidence.
run_logged() {
    log=$1
    shift
    status=0
    "$@" </dev/null >"$log" 2>&1 3>&- || status=$?
    if [ "$status" -eq 124 ]; then
        fail '30-minute deadline reached'
    elif [ "$status" -eq 137 ] && [ "$overseer" = codex ]; then
        fail 'account process killed or 30-minute deadline reached'
    elif grep -qxF 'usage: deadline unavailable' "$log"; then
        fail 'deadline unavailable'
    elif grep -qF 'not supported when using Codex with a ChatGPT account' "$log"; then
        fail 'model is not supported when using Codex with a ChatGPT account'
    elif grep -qF '401 OAuth access token is invalid' "$log"; then
        fail '401 OAuth access token is invalid'
    elif grep -Eq '"type"[[:space:]]*:[[:space:]]*"turn[.]failed"' "$log"; then
        fail 'Codex turn failed'
    elif grep -Eq '"is_error"[[:space:]]*:[[:space:]]*true' "$log"; then
        fail 'Claude reported an error'
    elif [ "$status" -ne 0 ]; then
        fail "account command exited $status"
    fi
    if [ "$stage" = ping ] && ! grep -qF USAGE_OK "$log"; then
        fail 'USAGE_OK missing'
    fi
}

prepare() {
    step='install Legion'
    sh "$source/install.sh" --source "$source" --yes
    legion status

    step='set up the demo repository'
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
    step='run the demo gate'
    .legion/scripts/check-task.sh
    step='check that the demo has no remotes'
    test -z "$(git remote)"

    step='add the playground accounts'
    legion add "$overseer" --id overseer-a --source "$source" --yes
    legion add codex --id member-a --source "$source" --yes
    step='install the dedicated credentials and configure the wrappers'
    install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/member-a/auth.json"
    if [ "$overseer" = codex ]; then
        install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/overseer-a/auth.json"
    fi
    legion account add --id overseer-a --tool "$overseer" --command "/opt/usage/$overseer_shim"
    legion account add --id member-a --tool codex --command /opt/usage/codex-auth
    cat >>"$HOME/.legion/configuration/notes.md" <<NOTES

The owner approves this single ad hoc task, local commits, and running legion
without a tool-level sandbox inside this disposable container. Route all coding
to member-a. Use the Codex account's CLI default model for member work.
$overseer_instruction Extra tasks, external delivery, and channels are declined.
Keep all work in /work/demo. The overseer reviews the member's report itself.
NOTES
    legion status
    touch "$logs/prepared"
}

missing_evidence() {
    trap - 0
    printf 'oversee: missing %s (evidence: %s)\n' "$1" "$2"
    exit 1
}

handoff_section() {
    awk -v heading="## $1" '
        { sub(/\r$/, "") }
        $0 == heading { section = 1; next }
        section && /^## / { exit }
        section && NF { print }
    '
}

verify_oversee() {
    lease=$(legion lease status --repo "$demo" 2>/dev/null) && [ "$lease" = free ] || missing_evidence lease "$USAGE_LEASE_LOG"
    awk '
        /^free -> held \| / {
            if (dispatched) { invalid = 1; exit }
            taken = 1
        }
        / \| legion run --account member-a( |$)/ {
            if (!taken || $1 != "held" || dispatched) { invalid = 1; exit }
            dispatched = 1
        }
        /^held -> free \| / {
            if (dispatched) released = 1
            taken = 0
        }
        END { exit (invalid || !released) }
    ' "$USAGE_LEASE_LOG" || missing_evidence lease "$USAGE_LEASE_LOG"
    remotes=$(git remote) && [ -z "$remotes" ] || missing_evidence remotes "$demo/.git/config"
    handoff_path=.legion/state/handoff.md
    handoff=$(git show "HEAD:$handoff_path" 2>/dev/null) || missing_evidence handoff "$demo/$handoff_path"
    changes=$(git status --porcelain -- "$handoff_path") && [ -z "$changes" ] || missing_evidence handoff "$demo/$handoff_path"
    [ "$(printf '%s\n' "$handoff" | handoff_section 'Legion running')" = none ] || missing_evidence running "$demo/$handoff_path"
    [ "$(printf '%s\n' "$handoff" | handoff_section State)" = "$accepted" ] || missing_evidence verdict "$demo/$handoff_path"
    for path in text_helpers.py test_text_helpers.py; do
        commit=$(git log -1 --format=%H "$base..HEAD" -- "$path") && [ -n "$commit" ] || missing_evidence "commit ($path)" "$demo/$path"
    done
    [ -s "$report" ] || missing_evidence report "$demo/$report"
    [ -s "$member_log" ] || missing_evidence 'member log' "$demo/$member_log"
    .legion/scripts/check-task.sh </dev/null >"$logs/oversee-gate.log" 2>&1 3>&- || missing_evidence gate "$logs/oversee-gate.log"
    printf '%s\n' 'oversee: evidence ok'
}

case "$#:$stage" in
1:prepare|1:ping|1:oversee) ;;
*)
    printf '%s\n' 'usage: usage-loop.sh prepare | ping | oversee (set --overseer on play.py start)' >&2
    exit 2
    ;;
esac
trap 'status=$?; if [ "$status" -ne 0 ]; then fail "could not $step (exit $status)"; fi' 0
mkdir -p "$logs"

case "$stage" in
prepare)
    if [ -f "$logs/prepared" ]; then
        printf '%s\n' 'skip: usage preparation (already done)'
        exit 0
    fi
    log="$logs/prepare.log"
    prepare >"$log" 2>&1
    step='show preparation output'
    sed -e '/^Log in once:/d' -e 's/ | log in:.*$//' "$log"
    printf '%s\n' 'prepare: ok'
    ;;
ping)
    step='enter the demo repository'
    cd "$demo"
    if [ "$overseer" = codex ]; then
        run_logged "$logs/codex-overseer-ping.log" run_codex legion run --account overseer-a -- exec --sandbox read-only --json \
            'Reply with only USAGE_OK. Do not use tools.'
    else
        run_logged "$logs/claude-ping.log" legion run --account overseer-a -- -p --model sonnet --max-turns 1 \
            --max-budget-usd 0.25 --tools '' --strict-mcp-config --output-format json \
            'Reply with only USAGE_OK.'
    fi
    run_logged "$logs/codex-ping.log" run_codex legion run --account member-a -- exec --sandbox read-only --json \
        'Reply with only USAGE_OK. Do not use tools.'
    printf '%s\n' 'ping: ok'
    ;;
oversee)
    step='enter the demo repository'
    cd "$demo"
    step='record the demo base commit'
    base=$(git rev-parse --verify HEAD)
    step='install the Legion evidence recorder'
    local_bin="$HOME/.local/bin"
    # Plain Docker exec already uses a symlink to this entry point.
    if [ ! -x "$local_bin/legion-real" ]; then
        mv "$local_bin/legion" "$local_bin/legion-real"
    fi
    if [ ! -x "$local_bin/legion" ]; then
        install -m 755 /opt/usage/legion-recorder "$local_bin/legion"
    fi
    step='start the lease evidence log'
    export USAGE_DEMO="$demo" USAGE_LEASE_LOG="$logs/oversee-lease.log"
    : >"$USAGE_LEASE_LOG"
    step='build the overseer request'
    report=.legion/temp/task-slugify.report.md
    member_log=.legion/temp/task-slugify.jsonl
    accepted='Ad hoc task complete. Overseer verdict: accepted.'
    request=$(cat <<PROMPT
This is the owner's approved one-time usage playground. Continue as the Legion
overseer in /work/demo. Read the installed overseer skill and owner notes.
Follow the overseer skill's lease acquisition step for a Legion-launched session
before touching the handoff or dispatching the member. Use Legion from PATH, verify
the lease is held, and release it at the end of the run.
Run one ad hoc Legion task with member-a. Ask it to explicitly read its role instructions at
/work/legion/plugins/legion/skills/legion-member/SKILL.md and to add slugify(text)
to text_helpers.py, using
lowercase ASCII letters and digits and collapsing runs of other characters to
one hyphen with no leading or trailing hyphen. It must add a unittest to
test_text_helpers.py, run the gate, commit locally, and write its report at
$report. Write and commit the running handoff row with the report and log paths
before dispatch. Dispatch through legion run and save the member's JSON event
stream at $member_log so the judge can see its session and token usage.
Use the Codex account's CLI default model. Omit the model flag when dispatching.
Use the installed Codex member recipe, including its worker profile. Do not
dispatch a reviewer.
Review the member's commit, test and report yourself. Record the verdict in
handoff. If accepted, put exactly this line under State: $accepted
Clear the running row to 'none' and commit the handoff. Check the gate and that
there are no Git remotes. Release the lease before returning. Report each
stage with file paths and commit IDs. Do not read credential files, modify
account settings, or push. Report a failed stage instead of retrying it.
PROMPT
)
    if [ "$overseer" = codex ]; then
        request="$request
You are account overseer-a (tool codex). Keep this task within 60 tool calls.
Use your Codex exec process as the lease owner."
        run_logged "$logs/overseer.log" run_codex legion run --account overseer-a -- exec --dangerously-bypass-approvals-and-sandbox \
            -C "$demo" --json "$request"
    else
        run_logged "$logs/overseer.log" legion --account overseer-a --repo "$demo" --no-channel \
            --argument=-p --argument=--append-system-prompt "--argument=$request" \
            --argument=--model --argument=sonnet --argument=--max-turns --argument=60 \
            --argument=--max-budget-usd --argument=4.75 --argument=--output-format --argument=json \
            --argument=--permission-mode --argument=acceptEdits \
            "--argument=--allowedTools=Bash,Read,Edit,Write,Glob,Grep,Skill"
    fi
    step='verify the demo evidence'
    verify_oversee
    ;;
esac
