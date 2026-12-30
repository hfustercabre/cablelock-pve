# Which commits a release takes: the release workflow's own step, in a pretend repository, with GitHub's answers from a pretend gh
# shellcheck shell=bash
. tests/lib.sh
mkdir -p /tmp/bin; export PATH=/tmp/bin:$PATH GITHUB_REPOSITORY=o/r
cat > /tmp/bin/gh <<'G'
#!/bin/bash
echo "$*" > /tmp/asked
[ -s /tmp/answer ] || exit 1
jq -r "${@: -1}" /tmp/answer
G
chmod 755 /tmp/bin/gh
# answer [CONCLUSION|running ...]: how each full check of the commit ended, as GitHub will say it. APP: who ran them, NAME: another check
answer(){
  jq -n --arg app "${APP:-github-actions}" --arg name "${NAME:-Full check}" '{check_runs: [$ARGS.positional[] | {name: $name, app: {slug: $app}} + (if . == "running" then {status: "in_progress", conclusion: null} else {status: "completed", conclusion: .} end)]}' --args "$@" > /tmp/answer
}
# The step's lines, from the workflow
awk '/- name: From the right branch, and passed the full check/ { on = 1; next } on && /^      - / { exit } on && run { sub(/^          /, ""); print } on && /run: \|/ { run = 1 }' .github/workflows/release.yml > /tmp/step
is "the workflow's step is found" "$(grep -c commit-checked.sh /tmp/step)" 1
# GitHub's own patterns, where a + repeats and a dot is a dot: v1.0.0-rc1 starts nothing
is "the tags that start a release: a version, or a pre-release with its number" "$(grep '^    tags:' .github/workflows/release.yml)" "    tags: ['v[0-9]+.[0-9]+.[0-9]+', 'v[0-9]+.[0-9]+.[0-9]+-[a-z]+.[0-9]+']"
# allowed COMMIT TAG: yes or no
allowed(){ git checkout -q "$1"; GITHUB_REF_NAME=$2 bash -e /tmp/step >/tmp/o 2>&1 && echo yes || echo no; }
git init -q /tmp/repository; cp -R tests /tmp/repository/; cd /tmp/repository || exit 1
for c in in-main in-stg in-dev; do git add tests; git -c user.name=t -c user.email=t@example.org commit -q --allow-empty -m $c; git tag $c; done
for b in main stg dev; do git update-ref refs/remotes/origin/$b in-$b; done
answer success
is "a version: from main only" "$(allowed in-main v1.0.0) $(allowed in-stg v1.0.0) $(allowed in-dev v1.0.0)" "yes no no"
is "a release candidate or another pre-release: from stg or main" "$(allowed in-stg v1.0.0-rc.1) $(allowed in-stg v1.0.0-beta.12) $(allowed in-main v1.0.0-rc.1) $(allowed in-dev v1.0.0-rc.1)" "yes yes yes no"
is "asked about that commit" "$(grep -c "repos/o/r/commits/$(git rev-parse in-dev)/check-runs" /tmp/asked)" 1
for a in failure "success failure" cancelled running "success running" ""; do
  # shellcheck disable=SC2086
  answer $a; is "full check \"$a\": neither" "$(allowed in-main v1.0.0) $(allowed in-stg v1.0.0-rc.1)" "no no"
done
NAME="Not from dev" answer success; is "another check passed, not the full one: no" "$(allowed in-main v1.0.0)" no
APP=other answer success; is "passed, by something that isn't GitHub Actions: no" "$(allowed in-main v1.0.0)" no
: > /tmp/answer; is "GitHub doesn't answer: no" "$(allowed in-main v1.0.0)" no
answer success; git update-ref -d refs/remotes/origin/main
is "main can't be seen: no" "$(allowed in-main v1.0.0)" no
cd /src || exit 1
package/build.sh 1.0.0-rc.1 /tmp/rc >/dev/null; v=$(dpkg-deb -f /tmp/rc/cable-lock.deb Version)
is "the package of a release candidate is older than its version" "$v $(dpkg --compare-versions "$v" lt 1.0.0 && echo older)" "1.0.0~rc.1 older"
end
