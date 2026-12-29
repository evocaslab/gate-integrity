# Going public: what is left

Status: open list, 2026-12-26, checked at `3d10e94`. Nothing here is done yet. Making the repository public is the
maintainer's decision and step.

The `public-ready` check fails on the first two points and passes on everything else it reads: secrets in the history,
e-mail addresses, licence, brand, documents, agent skill. The other points were found by reading.

## The check fails

1. **Names of private repositories in the history** (`private-paths`, 56 places). The output was cut after five; those
   five are all in old commits, among them versions of `README.md`, `AGENTS.md` and `.github/dependabot.yml`. A new
   commit does not remove them. First read the full list. Then choose: a fresh repository with one first commit and
   this one kept private, or a rewritten history, which breaks every clone and tag.
2. **Runner choice** (`self-hosted`): `.github/workflows/dev-flow.yml:15` and `.github/workflows/release.yml:22` and
   `:52` read the `RUNNER` variable. They fall back to `ubuntu-latest` in a public repository, but the check refuses
   the variable itself. Write `ubuntu-latest` in the change that goes with the switch.

## Found by reading

1. **The install command** in `README.md` points at this repository, so nobody outside can use it before the switch.
   PyPI has no package `evocaslab-gate-integrity`, and there is no GitHub release, only tags. After the switch, run the
   command once without credentials.
2. **The full check on pull requests**: done at the switch (2026-12-29). `ci.yml` and `pages.yml` moved from
   `.github/workflow-drafts/` to `.github/workflows/`; the job `gate` is the required check.
3. **A recipe needs a tool outsiders cannot get**: `q-ommascan` (`just/quality.just:26-29`), whose tool is not
   public. Say so in its comment, or publish the tool first.
4. **Commands only the maintainer has**: `AGENTS.md` and `docs/dev-flow.md` name `hq` commands. `AGENTS.md` already
   tells a contributor to open a pull request instead; the T2 row of `docs/dev-flow.md` does not.
5. **Language.** Our public command-line tools are written in Rust, or say in one line why not. This one is Python with
   [a design for a Rust port](rust-port-and-checks.md). Decide whether it goes public before the port, and write that
   line if it does.

## Settings, by the maintainer after the switch

Secret scanning, push protection, a ruleset on `main`, private vulnerability reporting, approval for workflows from
forks, and GitHub Pages.
