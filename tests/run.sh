#!/bin/bash
# Runs the tests in containers of Debian 13 with pretend cables: nothing of this machine is touched. Needs Docker.
# Use: tests/run.sh [rules|undo|settings|menu|package|install|keys|gate ...]   all of them without a name, each in its own container
set -u
cd "$(dirname "$0")/.." || exit 2
[ $# -gt 0 ] || set -- rules undo settings menu package install keys gate
parts=(); for t in "$@"; do parts+=("$t"); [ "$t" != menu ] || parts+=(change windows limits); done      # the menu's tests are long: four parts, side by side
set -- "${parts[@]}"
docker build -q -t cable-lock-test tests >/dev/null || exit 2
out=$(mktemp -d); trap 'rm -rf "${out:?}"' EXIT
one(){
  local box="cable-lock-test-$1-$$" r
  docker run -d --rm --name "$box" --privileged --cgroupns=private --tmpfs /run --tmpfs /tmp:exec cable-lock-test >/dev/null || return 2
  # Copied, not mounted: the container never sees the folder itself
  COPYFILE_DISABLE=1 tar --exclude __pycache__ -cf - . | docker exec -i "$box" sh -c 'mkdir /src && tar -xf - -C /src --no-same-owner 2>/dev/null'
  docker exec "$box" timeout 300 bash /src/tests/inside.sh "$1"; r=$?
  docker rm -f "$box" >/dev/null 2>&1
  return $r
}
for t in "$@"; do
  { one "$t" > "$out/$t" 2>&1; echo $? > "$out/$t.exit"; } &
done
wait
good=0; all=0; bad=0
for t in "$@"; do
  echo "== $t"; cat "$out/$t"
  read -r g a < <(sed -n 's/^RESULT \([0-9]*\) of \([0-9]*\)$/\1 \2/p' "$out/$t" | tail -1)
  good=$((good+${g:-0})); all=$((all+${a:-0})); [ "$(cat "$out/$t.exit")" = 0 ] && [ -n "${a:-}" ] || { bad=1; echo "BAD $t did not end well"; }
  g=; a=
done
[ $# = 1 ] || echo "RESULT $good of $all"
exit $bad
