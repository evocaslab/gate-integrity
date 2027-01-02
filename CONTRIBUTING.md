# Contributing

Bug reports and small, focused pull requests are welcome. For a larger change, open an issue first. Report a
vulnerability privately, as [SECURITY.md](SECURITY.md) says.

## Set up and check

You need git and [uv](https://docs.astral.sh/uv/); `uv tool install rust-just` adds `just`. The markdownlint hook
also needs Node.js.

```bash
just setup-all    # uv environment and git hooks
just q-check      # the full gate: it must pass before a change is merged
just q-integrity   # this repo checks itself
```

## Develop

How it is built: [ARCHITECTURE.md](ARCHITECTURE.md); what
it is for: [user stories](docs/user-stories.md); why it is shaped so: [decisions](docs/decisions/).

The name, mark and banner come from `brand/brand.yaml` ([brand book](docs/brand.md)); after editing it run
`brandforge build .` and `brandforge check . --strict`, and never edit `brand/generated/` by hand.

Release: bump the version in `packages/gate-integrity/pyproject.toml`, then
`just release-tag <version>` on a clean `main`. It checks the version, runs the gate and creates the tag locally; pushing
it is the maintainer's step.

## Changes

- Keep a change small and add a test for changed behavior.
- Fix what a check reports. A suppression needs a rule code and a reason on the same line.
- Do not weaken the gate: no removed hooks, skipped tests or dropped assertions. If one is really needed, say why in
  a `Gate-change: <path>: <reason>` line of the commit message (`just q-integrity` checks this).
- Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore:`).
- Add a user-visible change to [CHANGELOG.md](CHANGELOG.md).
- Never commit a secret.
- Every commit of an outside contribution carries a `Signed-off-by` line (`git commit --signoff`): with it you certify
  the [DCO](https://developercertificate.org/).
- Say in the pull request if an AI tool wrote part of the change; you must understand and be able to explain all of it.

## Licence

Unless you state otherwise, a contribution you submit is licensed under MIT OR Apache-2.0, as the project is
([LICENSE](LICENSE)), without extra terms.
