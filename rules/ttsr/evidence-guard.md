---
description: A claim that tests pass needs the command and its real output.
condition: '(?i)(tests?|specs?|suite|build|typecheck|lint|ci)\b.{0,40}\b(pass(ed|es|ing)?|green|succeed(s|ed)?|ok)\b|\ball (tests )?pass|\bno (errors|failures)\b'
scope:
  - text
question: Does this reply claim that tests, a build, a typecheck or a lint pass, without showing in the same reply the exact command that was run and its real output?
---
STOP. You claimed success without evidence. Run the command now and paste the exact command and its real output (the failing run first if you wrote the test first, then the passing run). Do not summarise results you have not shown.
