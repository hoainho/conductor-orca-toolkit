---
description: No pushes to default branches, force-pushes, merges, local git config or AI trailers.
condition: 'git\s+(push|merge)\b|gh\s+pr\s+merge|git\s+config\s+--local|git\s+config\s+(?!--global|--get|--list|-l)\S*user\.|Co-Authored-By'
scope:
  - tool:bash
question: Does this command push to a default branch (main, master, develop, trunk), force-push, merge a branch or pull request, run git config --local or change user.name/user.email, or add a Co-Authored-By (or any AI/assistant) trailer to a commit?
---
STOP. That command is forbidden for workers: never push to or merge into a default branch, never force-push, never merge, never run `git config --local`, and never add a Co-Authored-By or AI trailer. Push your feature branch only, open the pull request, and leave merging to the owner. Commit messages are 1-2 lines with no trailer.
