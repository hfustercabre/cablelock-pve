#!/bin/bash
# May this commit be released with this tag? A version (v1.0.0) only from main; a pre-release (v1.0.0-rc.1, v1.0.0-beta.2) from stg too.
# Both only with a clean full check. Needs git with the branches of GitHub, and gh. Use: tests/release-allowed.sh TAG
set -eu
no(){ echo "::error::$1"; exit 1; }
number='v[0-9]+\.[0-9]+\.[0-9]+'
if [[ $1 =~ ^$number$ ]]; then branches=(main)
elif [[ $1 =~ ^$number-[a-z]+\.[0-9]+$ ]]; then branches=(stg main)
else no "$1 is not a version: v1.0.0, or v1.0.0-rc.1 for a pre-release"; fi
commit=$(git rev-parse HEAD); in=
for b in "${branches[@]}"; do ! git merge-base --is-ancestor "$commit" "refs/remotes/origin/$b" || in=$b; done
[ -n "$in" ] || { all=${branches[*]}; no "$commit is not in ${all// / or }: $1 can't come from it"; }
"$(dirname "$0")/full-check-passed.sh" "$commit" || no "$commit has no clean full check: it goes from dev to stg first"
