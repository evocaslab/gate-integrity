"""What the shell reader says of a script is held against what bash does with it."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from gate_integrity.shell import Shell, read

BASH = shutil.which("bash") or "bash"
SCRIPTS = r"""cargo test
set +e; cargo test; echo x
set +e; cargo test
cargo test && echo ok; echo y
cargo test && echo ok
cd /; cargo test
x=$(cargo test)
echo $(cargo test)
echo "$(cargo test)"
local x=$(cargo test)
export X=$(cargo test)
(cargo test)
(cargo test) || true
{ cargo test; } || true
{ cargo test; echo z; } || exit 1
f() { cargo test; echo z; }; f
f() { cargo test; echo z; }; f || exit 1
f() { cargo test; echo z; }; if f; then echo; fi
f() { cargo test || return 1; }; f
f() { cargo test || return 1; }; f || true
die() { echo "$1"; exit 1; }; cargo test || die no
die() { echo "$1"; }; cargo test || die no
step() { local n=$1; shift; echo "$n"; "$@"; }; step a cargo test
step() { local n=$1; shift; "$@" || true; }; step a cargo test
! cargo test
if ! cargo test; then echo; exit 1; fi
if ! cargo test; then exit 0; fi
if ! cargo test; then echo; fi
if cargo test; then echo ok; else exit 3; fi
if cargo test; then echo ok; else echo no; fi
while cargo test; do break; done
until cargo test; do break; done
cargo test | cat
cargo test |& cat; echo
set +o pipefail; cargo test | cat
cargo test & wait
cargo test; exit
set +e; cargo test; exit
set +e; cargo test; exit $?
set +e; cargo test; exit 0
set +e; cargo test; rc=$?; echo; exit $rc
exec cargo test
exec true; cargo test
trap 'exit 0' EXIT; cargo test
trap -- 'exit 0' EXIT; cargo test
trap 'echo bye' EXIT; cargo test
cargo test || { echo bad; exit 1; }
cargo test || { echo bad; }
cargo test || (exit 1)
cargo test || false
cargo test || false || true
cargo test || echo a || exit 1
true || cargo test
false && cargo test
true && cargo test
bash -c 'cargo test'
bash -c 'cargo test; echo'
bash -ec 'cargo test; echo'
bash -ce 'cargo test; echo'
bash -o pipefail -c 'cargo test | cat'
bash -ceo pipefail 'cargo test | cat'
bash -c -e 'cargo test; echo'
bash -c -- 'cargo test'
bash -c 'cargo test' || true
case a in a) cargo test;; esac
time cargo test
cargo test > /dev/null 2>&1
cargo test 2>&1 >/dev/null || exit 1
return 0 2>/dev/null; cargo test
exit 0; cargo test
echo a; ( exit 0 ); cargo test
f() { return 0; cargo test; }; f
f() { return 0; }; f; cargo test
f() { exit 0; }; f; cargo test
f() { set +e; }; f; cargo test; echo
(set +e); cargo test; echo
eval "cargo test"
command cargo test
env cargo test
cargo() { :; }; cargo test
unset x; cargo test
[ 1 = 1 ] && cargo test
[[ 1 = 1 && 2 = 2 ]] && cargo test
(( 1 )) && cargo test
a=(1 2); cargo test
printf '%s' "it's"; cargo test
cargo test # || true
: "${X:=1}"; cargo test
{ cargo test; } | cat
if true; then exit 0; fi; cargo test
if true; then :; fi; cargo test
for i in 1; do cargo test; done
for i in; do cargo test; done
set -n; cargo test
false || cargo test
wait; cargo test || exit $?
if ! cargo test; then exit $?; fi
cargo test || exit "$?"
cargo test && exit 0
""".splitlines()


def counts(folder: Path, script: str) -> bool:
    """Say whether bash passes when `cargo` passes and fails when it fails."""
    cargo = folder / "cargo"
    codes: list[int] = []
    for code in (0, 7):
        _ = cargo.write_text(f"#!/bin/sh\nexit {code}\n")
        cargo.chmod(0o755)
        env = {"PATH": f"{folder}{os.pathsep}{os.defpath}{os.pathsep}/usr/bin"}
        argv = [BASH, "-c", script]
        codes.append(subprocess.run(argv, env=env, cwd=folder, capture_output=True, check=False).returncode)  # noqa: S603 - fixed scripts
    return codes[0] == 0 and codes[1] != 0


DOCUMENTS = [
    "cat <<EOF\ncargo test\nEOF",
    "cat <<'E-F'\nexit 0\nE-F\ncargo test",
    "cat <<\\EOF\nexit 0\nEOF\ncargo test",
    'cat <<"E F"\nexit 0\nE F\ncargo test',
    "cat <<EOF\n  EOF\nexit 0\nEOF\ncargo test",
    "cat <<-EOF\n\texit 0\n\tEOF\ncargo test",
    "cat <<A <<B\nA\nexit 0\nB\ncargo test",
    "cat <<A; cat <<B\nA\nexit 0\nB\ncargo test",
    ": $((1<<2))\ncargo test",
    'echo "a <<EOF"\ncargo test',
    "echo '<<EOF'\ncargo test",
    "cat <<< EOF\ncargo test",
    'x="$(cat <<EOF\nexit 0\nEOF\n)"\ncargo test',
]


@pytest.mark.parametrize("script", [*SCRIPTS, *DOCUMENTS])
def test_the_reader_never_says_what_bash_does_not_do(tmp_path: Path, script: str) -> None:
    text = f"set -euo pipefail\n{script}\n"
    found = [step for step in read(text, Shell()) if {"cargo", "test"} <= set(step.words)]
    if counts(tmp_path, text):
        assert found, "it counts, and the reader says it does not"
    else:
        assert all(step.conditions for step in found), "it does not count, and the reader says it does"
