Build the assigned task. Read the named rules, plan and spec before editing.

**Inputs when supplied** {RULES_FILE}, {PLAN}, {SPEC}. **Base commit when supplied** {BASE}.

**Attachments** {ATTACHMENT_BASENAMES}

**Agreed files.** Build from the agreed files your brief names as approved and use the others as research. They are material, not orders. Report what is missing or contradicts the brief before building that part.

**Docs in scope** {DOCS}. When your brief includes documentation work (a spec or other docs), apply Documentation Stratification using the instructions below and the Build guidance linked from [member Task flow](../../../legion-member/SKILL.md#task-flow).

Edit docs minimally: make the smallest complete update in each affected doc. Correct what the change made false, add what its readers now need, and leave unrelated wording unchanged. State a new fact once for each audience and point to it from elsewhere.

**Unchanged code** {PROTECTED} and **ruling scope** {RULING_SCOPE}: the code that must stay as it is (from the repository notes), and for each ruling passed on, where it applies and where it does not. Do not edit protected code.

**Reuse** {NAMED_APIS}. **Estimate** {SIZE} changed lines of code, tests and docs. Report the real split per part and explain growth. **Check command** {CHECK_COMMAND}. **Full suite** {FULL_SUITE_OWNER}.

Follow the task's owned files, tests, checks, commit message, and stop points. Use the installed test-driven-development skill when present. Report scope or API questions instead of deciding them. Justify any hand-built code in the report, and test at the boundary: replace only external tools, check what the owner sees.
