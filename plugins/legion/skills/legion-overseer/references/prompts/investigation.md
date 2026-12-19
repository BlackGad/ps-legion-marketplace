Investigate the intermittent failure described in these observations: {OBSERVATIONS_OR_ATTACHMENT_BASENAME}. Read {RULES_FILE}, {PLAN} and {SPEC}. Base: {BASE}.
Read any named attachment by basename from `LEGION_INBOX`.

**Check command** {CHECK_COMMAND}. **Full suite** {FULL_SUITE_OWNER}.

Use the installed systematic-debugging skill when present. For a failure, recheck the test first. Examine its assumptions and waits before investigating production code. A loosened bound or longer timeout is allowed only with a stated cause. For a report-only brief, record the inspection findings and stop. Otherwise inspect the interleaving if needed and run only the reproduction and stress checks named above. For an assigned fix, add a deterministic reproducing test without sleeps, see it fail, fix the root cause and verify it with the named checks. If the symptom cannot be reproduced reasonably, leave its code unchanged and report what you tried and any counts. Commit only a verified fix.
