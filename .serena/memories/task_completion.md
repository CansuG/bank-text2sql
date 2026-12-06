# Task completion
Run and report all three after every change:
- `uv run pytest`
- `uv run ruff check .`
- `uv run mypy app tests`

Working agreement with the user:
- Explain planned changes (what, which file, why) in Turkish and wait for approval before editing.
- Never `git commit`/`git push` unless asked; propose the commit message first and wait for approval.
- Update README Status / Known limitations when phase scope or limitations change.

Memory upkeep (same commit as the code change). Symbol info is live from the LSP; never mirror code into memories. Update only when:
- new module/layer or moved responsibility -> source map in `mem:core`
- new/removed dependency or version pin -> `mem:tech_stack`
- new security rule, limitation or invariant -> invariants in `mem:core`
- new command/script or changed flags -> `mem:suggested_commands`
- new code/test pattern -> `mem:conventions`
- change to components, request flow, safety layers, error codes or roadmap -> also `docs/architecture.md` (see `mem:core`)
Helpers, tests, bug fixes inside existing modules: no memory change. Run `serena memories check` after edits.
