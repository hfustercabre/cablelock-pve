#!/bin/bash
# commit-checked.sh [--on "<branch>..."] <commit> <check>...
#
# Did this commit pass these checks on GitHub Actions? For a step that runs
# no test because the same commit was checked before, e.g. a version's tag.
# - <commit>: its full sha. <check>: a job's name, as GitHub shows it.
# - Each check passed on that commit, and no other run of it failed or is
#   still going. A skipped or a cancelled run counts neither way (GitHub's
#   branch rules take a skipped one as passed). A failed run started again
#   (gh run rerun <id> --failed) counts as it ended last.
# - --on: the commit is also in one of these branches of origin, as last
#   fetched (in GitHub Actions: a checkout with fetch-depth: 0).
#
# Reads only. Run it in the checkout; needs gh, signed in (in GitHub
# Actions: GH_TOKEN, and the job's permissions: checks: read).
# Exit: 0 yes, 1 no (it says what is missing), 2 usage, or GitHub didn't say.
set -euo pipefail

usage() { awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"; }
die() { echo "commit-checked.sh: $*" >&2; exit 2; }

on=""
case "${1:-}" in
    -h | --help) usage; exit 0 ;;
    --on) [ -n "${2:-}" ] || die "--on needs a branch (--help)"; on="$2"; shift 2 ;;
esac
[ $# -ge 2 ] || die "a commit and at least one check (--help)"
commit="$1"; shift
[[ "$commit" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]] || die "not a commit's full sha: $commit"
repo="${GH_REPO:-${GITHUB_REPOSITORY:-}}"
[ -n "$repo" ] || repo="$(gh repo view --json nameWithOwner --jq .nameWithOwner)" || die "no GitHub repository here"

bad=0
if [ -n "$on" ]; then
    in="" gone=""
    for b in $on; do
        if ! git rev-parse -q --verify "refs/remotes/origin/$b" >/dev/null; then gone="$gone $b"
        elif git merge-base --is-ancestor "$commit" "refs/remotes/origin/$b" 2>/dev/null; then in="$b"; fi
    done
    if [ -n "$in" ]; then echo "$commit is in $in"
    else
        echo "$commit isn't in ${on// / or } on origin${gone:+ (not fetched here:$gone; in GitHub Actions, fetch-depth: 0)}" >&2; bad=1
    fi
fi

# A line for each run: how it ended (or running), a tab, the check's name.
runs="$(gh api --paginate "repos/$repo/commits/$commit/check-runs?per_page=100" --jq \
    '.check_runs[] | select(.app.slug == "github-actions") | [(if .status == "completed" then .conclusion else "running" end), .name] | @tsv')" ||
    die "GitHub didn't say which checks $commit passed"
for name in "$@"; do
    # Nothing when it passed, else why not.
    why="$(NAME="$name" awk -F '\t' '
        $2 != ENVIRON["NAME"] || $1 == "skipped" || $1 == "cancelled" { next }
        $1 == "success" { passed = 1; next }
        !seen[$1]++ { other = other (other ? ", " : "") $1 }
        END { print (other ? other : (passed ? "" : "not passed")) }' <<<"$runs")"
    if [ -z "$why" ]; then echo "$name: passed"; else echo "$name: $why" >&2; bad=1; fi
done
[ "$bad" = 0 ] || { echo "commit-checked.sh: refused: $commit" >&2; exit 1; }
