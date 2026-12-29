# Setting up a checkout.

# Create the environment and install the git hooks
[group('setup')]
setup-all:
    uv sync --all-packages --all-groups
    uv run prek install
