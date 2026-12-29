# Why gate-integrity

A quality gate only means something while it stays as strict as it was. The cheapest way to make a failing check pass
is to weaken it: remove a hook, skip a test, drop an assertion, add a bare suppression. A person in a hurry or a coding
agent told to get green can do that in one line, and the line is easy to miss in a large diff.

So the check compares two states of a repo and names each such change. It does not forbid them: some are right. It asks
for one thing, a `Gate-change: <reason>` line in a commit message, so the choice is visible in the history.

Where it is going: [the design of the Rust port and the next checks](docs/design/rust-port-and-checks.md).
