# Instructions for AI agents

[CONTRIBUTING.md](CONTRIBUTING.md) holds the rules for any change; this file adds what an agent needs.

- Keep it simple: make the smallest change that solves the task.
- Never edit on `main`: work in a branch inside a worktree under `.claude/worktrees/`.
- Change repo files with the Edit and Write tools, never `cat >`, `sed -i` or a heredoc through a shell.
- Keep `ARCHITECTURE.md` current: a change that adds or removes a container, store or external system updates it and
  its "Reviewed against the code on" date in the same commit.
- Update `README.md` or its page (`docs/usage.md`, `docs/findings.md`, `CONTRIBUTING.md`) in the same commit as any
  change to a command, recipe, config key or check.
- A new need of the repo (tool, service, network) goes into `needs.yaml`; `needs render` updates `docs/needs.md`.
- Python checks run in their strictest mode: fix, don't silence. A test is never skipped or weakened to get green.

## Layout

- `packages/gate-integrity/`: the only package (src layout, tests in its `tests/`).
- `pyproject.toml`: the uv workspace and the settings of ruff, basedpyright and pytest.
- `justfile`: imports one module per area from `just/`; `just` lists every recipe.
- `docs/`: the brand book, user stories, design notes, the site page and the model of the development flow.
- `skills/gate-integrity/`: the agent skill for people who use the command; keep it true to `cli.py`.

| Prefix | Group | Module | Area |
| --- | --- | --- | --- |
| `q-` | `quality` | `just/quality.just` | the gate, tests, gate integrity, secrets |
| `setup-` | `setup` | `just/setup.just` | setting up a checkout |
| `release-` | `release` | `just/release.just` | cutting a release tag |

## Development flow

This repo is a tool: released by a `vX.Y.Z` tag, no environments and no deploy. The model is in
`docs/architecture/dev-flow/`; change it with the hooks, recipes or workflows it describes.

- Conformance: edit-rule-present, dev-flow
- Development flow: [docs/dev-flow.md](docs/dev-flow.md); the tiers are declared in `dev-flow.toml`.
- Changelog: a user-visible change adds a line to `CHANGELOG.md`.
- T0 commit: `git commit` (the maintainer's agents: `hq repos-commit`), with the hooks of `.pre-commit-config.yaml`.
  T1 push: `just q-check`, advisory (the pre-push hook runs `basedpyright`). T2 landing: the maintainer's `hq
  repos-ship evocaslab/gate-integrity <branch>` (runs `just q-check` on the merged tree); a contributor opens a pull
  request instead. T3 after merge: the workflow `dev-flow`. T4 nightly: none. A red T3 blocks a release tag, never a
  landing.
- A refusal at commit or landing is fixed at its cause on the branch, then run again. Never `--no-verify` or `SKIP=`,
  never a hand-written push to main; a weakened gate needs a `Gate-change:` line.
- WIP is committed and pushed to the work branch too. An unlanded or WIP branch merges `origin/main` first, then
  continues, and lands only by the dev flow.
