# Which commits stg and a release take: full-check-passed.sh with GitHub's answers from a pretend gh, and release-allowed.sh in a pretend repository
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
# answer APP [CONCLUSION|running ...]: what GitHub will say
answer(){
  local app=$1; shift
  jq -n --arg app "$app" '{check_runs: [$ARGS.positional[] | {app: {slug: $app}, conclusion: (if . == "running" then null else . end)}]}' --args "$@" > /tmp/answer
}
# says APP [CONCLUSION|running ...]: yes or no
says(){ answer "$@"; tests/full-check-passed.sh abc123 >/dev/null && echo yes || echo no; }
is "passed: yes" "$(says github-actions success)" yes
is "asked about that commit and that check" "$(cat /tmp/asked)" "repos/{owner}/{repo}/commits/abc123/check-runs?check_name=Full%20check&per_page=100"
is "passed twice, or passed and cancelled: yes" "$(says github-actions success success) $(says github-actions success cancelled)" "yes yes"
is "never run, failed, cancelled, running: no" "$(says github-actions) $(says github-actions failure) $(says github-actions cancelled) $(says github-actions running)" "no no no no"
is "passed and failed, in any order: no" "$(says github-actions success failure) $(says github-actions failure success) $(says github-actions success timed_out)" "no no no"
is "passed and another still running: no" "$(says github-actions success running)" no
is "passed, by something that isn't GitHub Actions: no" "$(says other success)" no
: > /tmp/answer
is "GitHub doesn't answer: no" "$(tests/full-check-passed.sh abc123 >/dev/null 2>&1 && echo yes || echo no)" no

# allowed COMMIT TAG: yes or no
allowed(){ git checkout -q "$1"; /src/tests/release-allowed.sh "$2" >/tmp/o 2>&1 && echo yes || echo no; }
answer github-actions success
git init -q /tmp/repository; cd /tmp/repository || exit 1
for c in in-main in-stg in-dev; do git -c user.name=t -c user.email=t@example.org commit -q --allow-empty -m $c; git tag $c; done
for b in main stg dev; do git update-ref refs/remotes/origin/$b in-$b; done
is "a version: from main only" "$(allowed in-main v1.0.0) $(allowed in-stg v1.0.0) $(allowed in-dev v1.0.0)" "yes no no"
is "a release candidate or another pre-release: from stg or main" "$(allowed in-stg v1.0.0-rc.1) $(allowed in-stg v1.0.0-beta.12) $(allowed in-main v1.0.0-rc.1) $(allowed in-dev v1.0.0-rc.1)" "yes yes yes no"
is "it says why" "$(grep -c '^::error::.* is not in stg or main' /tmp/o)" 1
is "a tag that isn't a version: no" "$(for t in v1.0 v1.0.0-rc1 v1.0.0-RC.1 v1.0.0-rc.1-x v1.0.0-rc.1/x 1.0.0 ''; do allowed in-main "$t"; done | sort | uniq -c | xargs)" "7 no"
answer github-actions success failure
is "without a clean full check: neither, and it says why" "$(allowed in-main v1.0.0) $(allowed in-stg v1.0.0-rc.1) $(grep -c '^::error::.* has no clean full check' /tmp/o)" "no no 1"
answer github-actions success; git update-ref -d refs/remotes/origin/main
is "main can't be seen: no" "$(allowed in-main v1.0.0)" no
cd /src || exit 1
package/build.sh 1.0.0-rc.1 /tmp/rc >/dev/null; v=$(dpkg-deb -f /tmp/rc/cable-lock.deb Version)
is "the package of a release candidate is older than its version" "$v $(dpkg --compare-versions "$v" lt 1.0.0 && echo older)" "1.0.0~rc.1 older"
end
