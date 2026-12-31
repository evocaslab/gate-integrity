# Architecture

Reviewed against the code on 2026-12-26.

A command-line check that a person, a hook or a landing script runs in a git repo, to see whether a change weakened
that repo's own gate.

Colours only repeat what the shapes and labels already say.

## Context

```mermaid
flowchart LR
    accTitle: Context
    accDescr: A person or a landing script runs gate-integrity, which reads the git repo it is run in.
    user(["Developer or landing script [person]"]) -->|"runs [CLI]"| system["gate-integrity [Python]"]
    system -->|"reads refs and files [git]"| repo[("checked repo [git]")]
    classDef person fill:#F2E6ED,stroke:#A8558A,stroke-width:2px,color:#1B1F24
    classDef service fill:#D9EAF3,stroke:#0072B2,stroke-width:2px,color:#1B1F24
    classDef store fill:#E0ECE0,stroke:#2E7D32,stroke-width:2px,color:#1B1F24
    class user person
    class system service
    class repo store
```

## Containers

```mermaid
flowchart TB
    accTitle: Containers
    accDescr: One process reads the repository through git and prints findings.
    subgraph host["Developer machine or CI runner"]
        app["gate-integrity [Python]<br/>compare two states, report weakenings"] -->|"git cat-file, git diff"| data[("repository [git]")]
    end
    classDef service fill:#D9EAF3,stroke:#0072B2,stroke-width:2px,color:#1B1F24
    classDef store fill:#E0ECE0,stroke:#2E7D32,stroke-width:2px,color:#1B1F24
    class app service
    class data store
```

## Codemap

- `packages/gate-integrity/src/gate_integrity/runs.py`: compares which checks the gate files run, and how often.
- `packages/gate-integrity/src/gate_integrity/units.py`: the recipes, scripts and workflow jobs of one state of the repo,
  and what each runs, itself or through another one.
- `packages/gate-integrity/src/gate_integrity/shell.py`: the commands of a shell script whose failure counts, each with
  the lines it cannot follow; `programs.py`: the programs that are checks.
- `packages/gate-integrity/src/gate_integrity/check.py`: the diff rules, and which files are compared; knows nothing
  about the CLI.
- `.../hooks.py`: compares two gate configs; `.../patterns.py` matches their patterns in a child process.
- `.../repo.py`: every git call; `.../finding.py`: one finding and its output line.
- `.../cli.py`: arguments, output, exit code; `.../records.py`: the `check-result/1` records.
- `.../hook_flow.py`: reads the hook flow manifest.

## Invariants

- It never writes to the checked repo.
- An unreadable config or manifest is a finding, never a pass (`tests/test_check.py`).
- The checked repo is untrusted: every git call goes through `repo.py`, which turns off configured programs; its
  patterns have a time limit, its YAML a size limit, and its text is escaped before it is printed.
