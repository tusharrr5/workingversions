#!/usr/bin/env bash
# Add this run's results to the newest data and push. Usage: publish.sh "commit message"
# Two runs can finish together. When the push is refused, start again from the latest data:
# git must never merge these generated files line by line.
set -euo pipefail

publish() {
  git config user.name "github-actions[bot]"
  git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  for _ in 1 2 3 4 5; do
    git fetch -q origin main
    git reset -q --hard origin/main
    if [ -n "${REFRESH:-}" ] && ! uv run --no-dev python -m compatlab.cli lab refresh; then
      echo "::warning::PyPI did not answer, so the version lists stay as they are"
      git checkout -q -- data
    fi
    uv run --no-dev python -m compatlab.cli lab merge --run "$GITHUB_RUN_ID"
    git add data
    if git diff --cached --quiet; then return 0; fi
    git commit -q -m "$1"
    if git push -q origin HEAD:main; then return 0; fi
    sleep "${PAUSE:-$((RANDOM % 10 + 5))}"
  done
  return 1
}

publish "$1"
exit
