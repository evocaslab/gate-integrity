# One module per area in just/; `just` lists every recipe.

set positional-arguments
set quiet

import 'just/quality.just'
import 'just/setup.just'
import 'just/release.just'

# List all recipes
[private]
@default:
    just --list --unsorted --justfile {{ justfile() }}
