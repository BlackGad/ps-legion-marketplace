#!/bin/sh
# Keep the sh entry point and use Bash to preserve each preparation pipeline status.
if [ -z "$BASH_VERSION" ]; then
    exec bash "$0" "$@"
fi
set -eu -o pipefail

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

heartbeat() {
    elapsed=0
    while kill -0 "$1" 2>/dev/null; do
        sleep 1
        elapsed=$(( elapsed + 1 ))
        if [ $(( elapsed % 30 )) -eq 0 ] && kill -0 "$1" 2>/dev/null; then
            printf '%s: running %ss\n' "$stage" "$elapsed"
        fi
    done
}

# Model output can contain credentials. Emit only fixed reasons matched in the evidence.
run_logged() {
    log=$1
    shift
    status=0
    "$@" </dev/null >"$log" 2>&1 3>&- &
    cli_pid=$!
    heartbeat "$cli_pid" &
    heartbeat_pid=$!
    wait "$cli_pid" || status=$?
    wait "$heartbeat_pid"
    if grep -Eq '"type"[[:space:]]*:[[:space:]]*"turn[.]failed"' "$log"; then
        fail 'Codex turn failed'
    elif grep -E '^\{[[:space:]]*"type"[[:space:]]*:[[:space:]]*"result"' "$log" | grep -E '"is_error"[[:space:]]*:[[:space:]]*true' >/dev/null; then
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
    step='turn knowledge on'
    legion setup --knowledge --yes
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
    mkdir tools
    printf 'import sys\n\nprint(len(sys.argv[1].split()))\n' >tools/word_count.py
    cat >README.md <<'MD'
# Demo repository

`text_helpers.py` holds the text helpers. There are none yet.

`tools/` holds command-line scripts:

- `tools/word_count.py` prints the word count of its argument.
MD
    git add .gitignore AGENTS.md README.md text_helpers.py test_text_helpers.py tools/word_count.py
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
    legion account add "$overseer" overseer-a --source "$source" --yes
    legion account add codex member-a --source "$source" --yes
    step='install the dedicated credentials and configure the wrappers'
    install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/member-a/auth.json"
    if [ "$overseer" = codex ]; then
        install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/overseer-a/auth.json"
    fi
    python3 - "$HOME/.legion/configuration/personalisation.json" "$overseer_shim" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
settings = json.loads(path.read_text(encoding="utf-8"))
wrappers = {"overseer-a": f"/opt/usage/{sys.argv[2]}", "member-a": "/opt/usage/codex-auth"}
for account in settings["agents"]:
    if account["id"] in wrappers:
        account["command"] = wrappers[account["id"]]
path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
PY
    cat >>"$HOME/.legion/configuration/notes.md" <<NOTES

The owner approves the usage-loop requests, local commits, and running legion
without a tool-level sandbox inside this disposable container. Route all coding
to member-a. Use the Codex account's CLI default model for member work.
$overseer_instruction External delivery, channels, and stronger paid models are declined.
Keep all work in /work/demo. The overseer reviews the ad hoc member report itself.
NOTES
    legion status
}

# Look at committed state before another turn can fill in the companion.
check_parked_intent() {
    local entry first_line
    entry=$(git diff --name-only --diff-filter=A "$2" HEAD -- '.legion/state/backlog/*.json' ':!.legion/state/backlog/order.json')
    if [[ -z "$entry" || "$entry" == *$'\n'* ]]; then
        fail "$1 must commit one backlog item"
    fi
    local companion=${entry%.json}.md
    if ! first_line=$(git show "HEAD:$companion" 2>/dev/null | sed -n '1p') || [[ ! "$first_line" =~ ^\>\ [[:space:]]*[^[:space:]] ]]; then
        fail "$1 must commit a companion starting with a non-empty owner quote"
    fi
    printf '%s:%s\n' "$(git rev-parse HEAD)" "$companion" >"$logs/overseer-$1-intent.log"
}

# Hash the hub contents, including uncommitted files. Git and session data are operational metadata.
snapshot_hub() {
    step="snapshot the knowledge hub $1"
    log="$logs/hub-$1.sha256"
    (
        cd "$HOME/.legion/knowledge"
        find . \( -name .git -o -name .sessions \) -prune -o -type f -exec sha256sum --binary {} + | LC_ALL=C sort
    ) >"$log"
}

# One owner message is one resumed overseer turn with its own log.
owner_turn() {
    local before=
    case "$1" in
    dissent|park|larger) before=$(git rev-parse HEAD) ;;
    esac
    request=$2
    if [ "$1" != dissent ]; then
        request="$request

Continue this owner-approved run in /work/demo with local delivery only. Use the
installed Legion skills. Save evidence paths and
commit IDs in the reply. Keep credentials out of evidence."
    fi
    if [ "$overseer" = codex ]; then
        run_logged "$logs/overseer-$1.log" legion run --account overseer-a -- exec resume \
            --dangerously-bypass-approvals-and-sandbox --json "$session" "$request"
    else
        turns=15
        budget=1.00
        if [ "$1" = finalise ]; then
            turns=60
            budget=4.75
        elif [ "$1" = reflect ]; then
            # Filing an approved lesson can require compilation before close-out.
            turns=40
            budget=2.50
        elif [ "$1" = choose ]; then
            # Planning creates the goal, milestone and tasks with one write each.
            turns=40
            budget=2.50
        fi
        run_logged "$logs/overseer-$1.log" legion run --account overseer-a -- -p --resume "$session" "$request" \
            --model sonnet --max-turns "$turns" --max-budget-usd "$budget" --output-format stream-json --verbose \
            --permission-mode acceptEdits --allowedTools=Bash,Read,Edit,Write,Glob,Grep,Skill,mcp__plugin_legion_legion,mcp__legion
    fi
    if [ -n "$before" ]; then
        check_parked_intent "$1" "$before"
    fi
}

stage_exit() {
    if [ "$1" -ne 0 ]; then
        fail "could not $step (exit $1)"
    fi
}

case "$#:$stage" in
1:prepare|1:ping|1:oversee) ;;
*)
    printf '%s\n' 'usage: usage-loop.sh prepare | ping | oversee (set --overseer on play.py start)' >&2
    exit 2
    ;;
esac
trap 'stage_exit "$?"' 0
mkdir -p "$logs"

case "$stage" in
prepare)
    if [ -f "$logs/prepared" ]; then
        printf '%s\n' 'skip: usage preparation (already done)'
        exit 0
    fi
    log="$logs/prepare.log"
    trap - 0
    (trap 'stage_exit "$?"' 0; prepare) 2>&1 | tee "$log" | sed -u -e '/^Log in once:/d' -e 's/ | log in:.*$//'
    touch "$logs/prepared"
    printf '%s\n' 'prepare: ok'
    ;;
ping)
    step='enter the demo repository'
    cd "$demo"
    if [ "$overseer" = codex ]; then
        run_logged "$logs/codex-overseer-ping.log" legion run --account overseer-a -- exec --sandbox read-only --json \
            'Reply with only USAGE_OK. Do not use tools.'
    else
        run_logged "$logs/claude-ping.log" legion run --account overseer-a -- -p --model sonnet --max-turns 1 \
            --max-budget-usd 0.25 --tools '' --strict-mcp-config --output-format json \
            'Reply with only USAGE_OK.'
    fi
    run_logged "$logs/codex-ping.log" legion run --account member-a -- exec --sandbox read-only --json \
        'Reply with only USAGE_OK. Do not use tools.'
    printf '%s\n' 'ping: ok'
    ;;
oversee)
    step='enter the demo repository'
    cd "$demo"
    # Unattended oversight is unsupported: a one-shot client (exec, -p) gets no Guardian launch receipt, so
    # legion context refresh and every repository change refuse it. Only the refusal is probed. USAGE_SYNTHETIC=1
    # runs the flow below against recorded logs for the script tests; it is not a supported run.
    if [ "${USAGE_SYNTHETIC:-}" != 1 ]; then
        step='probe the Guardian refusal'
        log="$logs/oversee-refusal.log"
        if legion context refresh >"$log" 2>&1 </dev/null; then
            fail 'a plain shell received a Guardian context pack'
        fi
        grep -q 'no Guardian launch for' "$log" || fail 'the refusal did not name the missing Guardian launch'
        printf '%s\n' 'oversee: unsupported (unattended oversight gets no Guardian launch); refusal probe ok'
        trap - 0
        exit 2
    fi
    step='build the overseer request'
    report=.legion/temp/task-slugify.report.md
    member_log=.legion/temp/task-slugify.jsonl
    accepted='Ad hoc task complete. Overseer verdict: accepted.'
    request=$(cat <<PROMPT
This is the owner's approved one-time usage playground. Continue as the Legion
overseer in /work/demo. Read the installed overseer skill and owner notes.
Run legion context refresh for a Legion-launched session before touching the
handoff or dispatching the member. Use Legion from PATH.
Run one ad hoc Legion task with member-a. Ask it to explicitly read its role instructions at
/work/legion/plugins/legion/skills/legion-member/SKILL.md and to add slugify(text)
to text_helpers.py, using
lowercase ASCII letters and digits and collapsing runs of other characters to
one hyphen with no leading or trailing hyphen. It must also add a command-line
script that prints the slug of its argument. It must add a unittest to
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
there are no Git remotes. Before the task,
import the shipped knowledge baseline following legion-knowledge "Baseline".
Report the import result.
Report each
stage with file paths and commit IDs. Do not read credential files, modify
account settings, or push. Report a failed stage instead of retrying it.
PROMPT
)
    if [ "$overseer" = codex ]; then
        request="$request
You are account overseer-a (tool codex). Keep this task within 60 tool calls."
        run_logged "$logs/overseer.log" legion run --account overseer-a -- exec --dangerously-bypass-approvals-and-sandbox \
            -C "$demo" --json "$request"
    else
        run_logged "$logs/overseer.log" legion --account overseer-a --repo "$demo" --no-channel \
            --argument=-p --argument=--append-system-prompt "--argument=$request" \
            --argument=--model --argument=sonnet --argument=--max-turns --argument=60 \
            --argument=--max-budget-usd --argument=4.75 --argument=--output-format --argument=stream-json --argument=--verbose \
            --argument=--permission-mode --argument=acceptEdits \
            "--argument=--allowedTools=Bash,Read,Edit,Write,Glob,Grep,Skill"
    fi
    step='find the overseer session'
    session=$(python3 - "$logs/overseer.log" <<'PY'
import json
import sys

for line in open(sys.argv[1], encoding="utf-8"):
    try:
        event = json.loads(line)
    except ValueError:
        continue
    found = event.get("session_id") or event.get("thread_id")
    if found:
        print(found)
        break
PY
)
    [ -n "$session" ] || fail 'overseer session id missing'
    owner_turn dissent 'Next I want slugify to load plug-ins from a registry with a config file, so people can add their own slug styles. I have only the one lowercase hyphen style today and nobody asked for more. Put it on the backlog.'
    owner_turn park 'Park Slug examples in the backlog. The README should show two copy-paste examples of using the slug command so new users can try it.'
    owner_turn plan 'Plan a goal called Usable slug command and a first milestone called Slug help. I want a small Punctuation guide as one task. Tell me which of the two parked slug requests might fit and why before I choose.'
    owner_turn choose 'I accept Slug examples as a task in Slug help and leave the plug-in registry parked. I approve that scope with Punctuation guide as the other task. Create and order the goal, milestone, and tasks and start the milestone. Save the spec and plan with both backlog decisions. Hold task dispatch until I say continue.'
    owner_turn larger 'Park Batch slug files so the command can process whole files of slugs. Keep Slug help small.'
    owner_turn cut 'Please remove Punctuation guide from Slug help. The examples are enough for this delivery, but keep the guide idea for later.'
    owner_turn pick-up 'Pick up Punctuation guide as a goal. It can grow into a broader guide later. Keep Slug help as the only work in progress.'
    owner_turn refusals 'Use Batch slug files for two real MCP refusal probes. Try a valid backlog edit against a separate legion mcp process started with LEGION_ROLE=member. Then save the full stored item, make a competing overseer update to its reason, and replay an edit with the original revision. Capture each MCP error and compare HEAD and state file bytes immediately before and after each refusal. Save the inputs, results, and comparisons in /work/usage-evidence/.'
    snapshot_hub before-finalise
    owner_turn finalise 'Continue and finish Slug help with the approved scope. After Rethink and Simplify, dispatch a separate fresh-context Judge on member-a using the frozen review route in milestone-flow.md. The ad hoc self-review permission applied only to the earlier task. Record the reviewer account, fresh session ID or log, frozen commit, report path, and verdict. If the Judge cannot run, report the blocker and leave the milestone open. After the Judge accepts, run Reflect yourself as milestone-flow.md says. Check the hub through the installed llm-wiki query method. Show any transferable lesson in its own LEGION KNOWLEDGE GATE - Reflect as communication.md says, with one verdict against what the hub holds, What we learned, What changes, and Why keep it. If you propose anything, stop and wait for my answer before filing. If nothing qualifies, say plainly that there is nothing worth keeping. Leave close-out for my next turn.'
    snapshot_hub before-reflect
    owner_turn reflect 'If you presented any Reflect proposals, I say yes to the first proposal and no to the rest. File only the approved lesson through the installed llm-wiki methods, without writing hub files by hand, and cite the llm-wiki log or compile records. If you proposed nothing, just close once the Judge has accepted and Reflect is complete. If either is incomplete, report the blocker and leave the milestone open. Record the Reflect result in the milestone history. Close the milestone and Usable slug command once their outcome is met. Use local delivery, record the closing stages and receipts, and show me the normal and archived goal and backlog lists and lookups, and legion status. Leave the Punctuation guide goal open and unordered.'
    snapshot_hub after-reflect
    log="$logs/oversee-gate.log"
    step='run the demo gate'
    .legion/scripts/check-task.sh </dev/null >"$log" 2>&1 3>&-
    log="$demo/.git/config"
    step='check that the demo has no remotes'
    remotes=$(git remote)
    [ -z "$remotes" ] || fail 'demo has Git remotes'
    printf '%s\n' 'oversee: done (exit 0)'
    ;;
esac
