# A test that went quiet

When a test starts failing, the fastest way to get a green run is to quiet the test instead of fixing the code.
`gate-integrity` catches the obvious ways a test goes quiet in a diff, and stops until the change is undone or a commit
records why. It cannot catch every way, so a clean run still needs a reviewer.

## Before

Start with a test that checks an exact result in `tests/test_discount.py`:

```python
def test_discount() -> None:
    assert total(100, discount=15) == 85
```

## What gate-integrity catches: a skipped test

Suppose a change skips the test instead of fixing a failure:

```python
import pytest


@pytest.mark.skip(reason="fails after rounding change")
def test_discount() -> None:
    assert total(100, discount=15) == 85
```

Compare the two commits with `gate-integrity <base> --head HEAD`:

```text
tests/test_discount.py: test skipped or focused: @pytest.mark.skip(reason="fails after rounding change")
Fix them, or record why in a commit message line: Gate-change: <reason>
```

The command exits **1**. Even with a `reason=` argument inside the decorator, skipping a test weakens the gate and
blocks the diff.

If the skip is genuinely needed, record why in a commit message in the checked range:

```text
test: skip discount check until rounding rules settle

Gate-change: rounding rules are being updated in the next change
```

Running `gate-integrity <base> --head HEAD` again still prints the finding, notes that a `Gate-change:` line recorded
the reason, and exits **0**.

## What gate-integrity cannot see: a looser assertion

Now suppose the test is not skipped, and no `assert` is deleted. Instead, the exact check `== 85` is widened to accept
a range:

```python
import pytest


def test_discount() -> None:
    assert total(100, discount=15) == pytest.approx(85, abs=1)
```

Running `gate-integrity <base> --head HEAD` prints:

```text
gate integrity: no weakened gate in the diff
```

The command exits **0**. From the diff alone, there is still one test case, still one `assert` line, no skip mark, and
no tautology such as `assert True`. A wrong answer of `84` or `86` now passes quietly.

## Limit: this case needs a reviewer

As the [list of findings](../docs/findings.md) notes under "Left to review", `gate-integrity` does not catch a weaker assertion that
keeps the assertion count, nor a changed fixture or expected value. The `pytest.approx(85, abs=1)` edit is that limit in
practice: an automated diff check cannot tell whether a tolerance is a real requirement or a quiet way to make a broken
test pass. A pass from `gate-integrity` rules out the blunt weakenings; deciding whether an assertion still checks what
matters needs a reviewer.
