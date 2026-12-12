#!/usr/bin/env bash
# List upstream Beautiful Rust commits that touch the parts this fork keeps (skills,
# lints, example checks) and are not merged yet. Merge them with `git merge upstream/main`
# and resolve conflicts in favor of this fork's trims.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
UPSTREAM_URL="https://github.com/morganlinton/BeautifulRust.git"

if ! git remote get-url upstream >/dev/null 2>&1; then
  git remote add upstream "$UPSTREAM_URL"
fi
git fetch --quiet --tags upstream main

# Upstream names its skills rust-best-practices, rust-review and rust-port.
PATHS=(skills lints scripts/check-examples.py scripts/check-lints.sh scripts/examples.json)
count="$(git rev-list --count HEAD..upstream/main -- "${PATHS[@]}")"
if [ "$count" = "0" ]; then
  echo "up to date with upstream $(git describe --tags --always upstream/main)"
  exit 0
fi
echo "$count upstream commit(s) to review (upstream at $(git describe --tags --always upstream/main)):"
git log --oneline --no-merges HEAD..upstream/main -- "${PATHS[@]}"
exit 1
