---
description: Edit only the files the task put in scope.
condition: '.'
scope:
  - tool:edit
  - tool:write
question: Does this edit touch a file that the task spec or context pack did not put in scope (a file outside the listed files in scope, a lockfile, CI or git config, or an unrelated refactor)?
---
STOP. This file was not in scope for the task. Revert the edit. If the change is truly needed, ask your coordinator to widen the scope (name the file and why) and wait for the answer before editing it.
