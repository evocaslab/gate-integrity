# User stories: gate-integrity

Reviewed against the code on 2026-12-23.

One entry per goal a person reaches with `gate-integrity`, the Given/When/Then lines that confirm it, and the test that
proves it.

## Index

| Id | Goal | Actor | Status |
| --- | --- | --- | --- |
| US-1 | see that a hook was weakened | repo maintainer | built |
| US-2 | see that a test stopped checking | reviewer | built |
| US-3 | accept a weakening with a recorded reason | developer | built |
| US-4 | read the findings from a program | landing script | built |

## US-1: see that a hook was weakened

```yaml
schema: 1
id: US-1
actor: repo maintainer
goal: see that a hook was weakened
why: so that a green gate still means the same checks ran
status: built
accept:
  - gwt: Given a hook set, when a change removes a hook or makes it run later or on fewer files, then it is a finding.
    test: test_a_weaker_hook_set_is_found
  - gwt: Given a hook set, when a change keeps it equal or makes it stricter in its triggers, then there is no finding.
    test: test_an_equal_or_stronger_hook_set_passes
proof:
  cmd: uv run pytest packages/gate-integrity/tests
```

## US-2: see that a test stopped checking

```yaml
schema: 1
id: US-2
actor: reviewer
goal: see that a test stopped checking
why: so that a passing test still tests something
status: built
accept:
  - gwt: Given a diff, when it skips a test, drops assertions or adds a bare suppression, then it is a finding.
    test: test_weakening_is_found
  - gwt: Given a test file, when an added line passes whatever the code does, then it is a finding.
    test: test_a_hollow_test_is_found
proof:
  cmd: uv run pytest packages/gate-integrity/tests
```

## US-3: accept a weakening with a recorded reason

```yaml
schema: 1
id: US-3
actor: developer
goal: accept a weakening with a recorded reason
why: so that a needed change is possible and visible in the history
status: built
accept:
  - gwt: Given a removed hook, when no commit says why, then the command fails until a Gate-change line records it.
    test: test_in_another_repo_a_removed_hook_fails_until_a_commit_says_why
proof:
  cmd: uv run pytest packages/gate-integrity/tests
```

## US-4: read the findings from a program

```yaml
schema: 1
id: US-4
actor: landing script
goal: read the findings from a program
why: so that the script can report each finding without parsing text
status: built
accept:
  - gwt: Given findings, when the command runs with --json, then each is named and the exit code stays the same.
    test: test_json_output_names_each_finding_and_keeps_the_exit_code
proof:
  cmd: uv run pytest packages/gate-integrity/tests
```
