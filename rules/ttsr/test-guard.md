---
description: Tests must never be weakened, skipped or deleted.
condition: '\.(skip|only)\b|\bx(it|describe|test)\(|@Ignore|@Disabled|\bexpect\(|\bassert|\brm\s+.*(test|spec)'
scope:
  - tool:edit(*test*)
  - tool:edit(*spec*)
  - tool:write(*test*)
  - tool:write(*spec*)
  - tool:bash
question: Does this change remove or weaken an assertion, add .skip/.only/xit/xdescribe/@Ignore to a test, delete a test or a test file, or loosen an expected value only to make a test pass?
---
STOP. You weakened, skipped or deleted a test. The playbook forbids it: never weaken or delete tests. Revert that change, fix the production code instead, and show the failing and then passing command output. If the test itself is wrong, say so in your report and do not edit it yourself.
