---
description: Ask nano-brain before exploring the repo broadly.
condition: '.'
scope:
  - tool:grep
  - tool:find
  - tool:read
  - tool:ast_grep
question: Is this broad exploration (a recursive grep or find over the repo, or reading many files to learn the codebase) made before any nano-brain query (memory_query, memory_search, memory_symbols, memory_impact) was run in this session?
---
STOP. Query nano-brain first: `memory_query`, `memory_symbols` and `memory_impact` with the workspace name from your context pack, before broad grep or reading many files. Then read only the specific files it points to.
