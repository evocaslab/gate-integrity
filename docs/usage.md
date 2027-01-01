# Using gate-integrity

Run it in the repo to check:

```bash
gate-integrity                      # merge base with origin/main against the working tree
gate-integrity <base> --head <ref>  # between two refs
gate-integrity --hooks-only         # only the hook set, no text patterns
gate-integrity --json               # one JSON object: base, head, findings, reason_recorded
gate-integrity --format check-result  # check-result/1 records, one JSON line each (unreleased; not in v0.4.0)
gate-integrity --version
```

Exit code 0: nothing weakened, or a reason is recorded. 1: findings without a reason. 2: a wrong argument, or git
cannot read what is needed: a `<base>` or `<ref>` that is not in the repo, or no `origin/main` to compare with; or the
command itself failed. Neither is a verdict.

`--format check-result` (unreleased; not in `v0.4.0`) prints
[`check-result/1`](https://github.com/evocaslab/ommascore/blob/main/docs/spec.md) records on stdout, check
`gate-integrity`, the subject being the name of the repo's top folder: one `pass` when nothing is weakened, else one
record per finding with its file as `part`. A finding is `fail`, or `unknown` when it is `cannot tell`; with a recorded
reason it is `warn`. A run that cannot check prints one `error` record. Stderr and the exit code are those of the text
run. It does not go together with `--json`.

## Use with AI agents

The repo ships one agent skill, [skills/gate-integrity/SKILL.md](../skills/gate-integrity/SKILL.md): when to run the check,
how to read `--json` and how to clear a finding without cheating. It runs no scripts and fetches nothing. Copy the
`skills/gate-integrity` folder into your agent's skills directory (for Claude Code, `.claude/skills/`). The rules for
agents that develop this repo are in [AGENTS.md](../AGENTS.md).
