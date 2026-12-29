# Brand book: gate-integrity

Name: `gate-integrity`. Tagline: "Green means the bar held." The name, colours, fonts and marks are one source,
[brand/brand.yaml](../brand/brand.yaml), with the master SVGs in [brand/masters/](../brand/masters/); this page is the
prose around them. The name is the package and command name.

## Mission

Name every change that makes a repo's gate easier to pass, until a commit records why.

## Vision

No gate is weakened without someone saying so in the project's history.

## Audience

Developers who keep a quality gate on a git repo, and AI agents that work in such a repo and must not get green by
lowering the bar.

## Values

1. **Name the change.** Each finding says which hook, test or line got weaker.
2. **A reason, not a veto.** A weakening is allowed once a `Gate-change:` line records why.
3. **Say what is left to review.** The tool lists what it cannot see instead of implying it checked everything.

## Voice

Plain and exact: say which change was found and what clears it. No blame, no marketing words.

| Do | Do not |
| --- | --- |
| Write "hook `ruff-check` moved to a later stage" | Write "cheating detected" |
| Keep the name in code type: `gate-integrity` | Capitalise it, translate it or add a logo-style suffix |

## Logo rules

The mark is a gate: two posts in the ink colour, a bar in the accent colour near the top, and a wedge under it that
points up and holds the bar. Use it as supplied, on the paper colour or a calm background; keep a quarter of its width
free on every side; 16 px is the smallest size (use the small mark there). Do not stretch, rotate, recolour or add
effects, and never draw the bar lower. The artwork licence is in
[brand/legal/all-rights-reserved.txt](../brand/legal/all-rights-reserved.txt).

## Rebuild

Edit `brand/brand.yaml` or a master SVG, never `brand/generated/`, then run `brandforge build .` and
`brandforge check . --strict`. The README banner is the content of `brand/generated/readme-header.md`.
