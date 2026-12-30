# Which commits stg and a release take: what full-check-passed.sh says of GitHub's answers, given here by a pretend gh
# shellcheck shell=bash
. tests/lib.sh
mkdir -p /tmp/bin; export PATH=/tmp/bin:$PATH
cat > /tmp/bin/gh <<'G'
#!/bin/bash
echo "$2" > /tmp/asked
[ -s /tmp/answer ] || exit 1
jq -r "${@: -1}" /tmp/answer
G
chmod 755 /tmp/bin/gh
# says APP [CONCLUSION|running ...]: yes or no
says(){
  local app=$1; shift
  jq -n --arg app "$app" '{check_runs: [$ARGS.positional[] | {app: {slug: $app}, conclusion: (if . == "running" then null else . end)}]}' --args "$@" > /tmp/answer
  tests/full-check-passed.sh abc123 >/dev/null && echo yes || echo no
}
is "passed: yes" "$(says github-actions success)" yes
is "asked about that commit and that check" "$(cat /tmp/asked)" "repos/{owner}/{repo}/commits/abc123/check-runs?check_name=Full%20check&per_page=100"
is "passed twice, or passed and cancelled: yes" "$(says github-actions success success) $(says github-actions success cancelled)" "yes yes"
is "never run, failed, cancelled, running: no" "$(says github-actions) $(says github-actions failure) $(says github-actions cancelled) $(says github-actions running)" "no no no no"
is "passed and failed, in any order: no" "$(says github-actions success failure) $(says github-actions failure success) $(says github-actions success timed_out)" "no no no"
is "passed and another still running: no" "$(says github-actions success running)" no
is "passed, by something that isn't GitHub Actions: no" "$(says other success)" no
: > /tmp/answer
is "GitHub doesn't answer: no" "$(tests/full-check-passed.sh abc123 >/dev/null 2>&1 && echo yes || echo no)" no
end
