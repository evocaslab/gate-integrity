---
id: D-261223-rust-standalone-crate
status: accepted
date: 2026-12-23
reopen_when: the port cannot reach the findings of the Python command, or another tool offers the same comparison
---

# Port to a standalone Rust crate

## Context

The command is Python and needs uv where it runs. The maintainer decided on 2026-12-19 to publish the repo, port it to
Rust and then add checks. The open point was the shape: its own crate, or a subcommand of a development-flow checker.

## Drivers

- Runs where no Python is installed, and starts fast enough for a hook.
- A repo can use it without adopting anything else.

## Considered options

| Option | Fits the drivers | Cost | Hard to undo | Evidence |
| --- | --- | --- | --- | --- |
| **Standalone crate, library plus thin binary** (chosen) | yes | its own releases | no | [design](../design/rust-port-and-checks.md) |
| Only a subcommand of a flow checker | no: the user takes the whole checker | less release work | yes: a public name | same |
| Keep the Python command | no | none | no | `packages/gate-integrity/` |

## Decision

In the context of a check many repos run in hooks and CI, facing the choice of a home for the port, we chose a
standalone crate over a subcommand only, to achieve use with no other tool, accepting a release process of its own.

## Consequences

- Good: another tool can still reuse the library.
- Bad: two implementations exist until the port reaches parity.

## Confirmation

The parity cases described in the design, run against both implementations.

## Sources

- Consultation notes of 2026-12-19, summarised in the design.
