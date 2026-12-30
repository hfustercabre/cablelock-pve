#!/bin/bash
# Did a commit pass the full check on GitHub? Yes only with one passed and none failed or still running (a cancelled one doesn't count).
# Needs gh. Use: tests/full-check-passed.sh COMMIT
set -eu
counts=$(gh api "repos/{owner}/{repo}/commits/$1/check-runs?check_name=Full%20check&per_page=100" --jq '
  [.check_runs[] | select(.app.slug == "github-actions") | .conclusion // "running" | select(. != "cancelled")]
  | "\(map(select(. == "success")) | length) \(map(select(. != "success")) | length)"')
read -r passed others <<< "$counts"
echo "Full check of $1: $passed passed, $others failed or running"
[ "$passed" -gt 0 ] && [ "$others" = 0 ]
