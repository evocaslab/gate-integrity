# Development flow

The path of a change from commit to release. The tiers are declared in [dev-flow.toml](../dev-flow.toml), drawn as a
model in [architecture/dev-flow/](architecture/dev-flow/atlas.yaml), and checked by the `dev-flow` hook.

| Tier | When | What runs |
| --- | --- | --- |
| T0 | commit | the hooks of `.pre-commit-config.yaml` |
| T1 | push | `basedpyright` (pre-push hook); run `just q-check` before asking for review |
| T2 | before a merge | `hq repos-ship`, which runs `just q-check` on the merged tree |
| T3 | pull request and `main` | the workflow `dev-flow`: the flow rules only |
| T4 | periodic | none |

A release is a `vX.Y.Z` tag cut with `just release-tag <version>`. A red T3 blocks a release, not a merge. A pushed tag
starts the workflow `release` (tag check, the gate, the build, a GitHub release) in a public repo; a private copy skips
it.
