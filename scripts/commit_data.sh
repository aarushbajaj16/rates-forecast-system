#!/usr/bin/env bash
# Commit files under data/ as the GitHub Actions bot and push, retrying if
# another data-writing run pushed first. Usage: scripts/commit_data.sh "message"
set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data/
if git diff --cached --quiet; then
  echo "nothing to commit"
  exit 0
fi
git commit -m "$1"
for i in 1 2 3 4 5; do
  if git push; then exit 0; fi
  sleep $((i * 5))
  git pull --rebase
done
echo "push failed after retries" >&2
exit 1
