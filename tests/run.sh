#!/bin/bash
# Runs the tests in containers of Debian 13 with pretend cables: nothing of this machine is touched. Needs Docker.
# Use: tests/run.sh [rules|undo|settings|menu|package|install|keys|gate ...]   all of them without a name, each in its own container
set -u -o pipefail
cd "$(dirname "$0")/.." || exit 2
[ $# -gt 0 ] || set -- rules undo settings menu package install keys gate
parts=(); for t in "$@"; do parts+=("$t"); [ "$t" != menu ] || parts+=(change windows limits); done      # the menu's tests are long: four parts, side by side
set -- "${parts[@]}"
docker build -q -t cable-lock-test tests >/dev/null || exit 2
out=$(mktemp -d)
# Stopped halfway too, nothing of this run is left. The folder goes first: a container still starting then sees it gone, and goes too
tidy(){ local n=("${@/%/-$$}"); rm -rf "${out:?}"; docker rm -f "${n[@]/#/cable-lock-test-}" >/dev/null 2>&1; }
trap 'tidy "$@"' EXIT; trap 'exit 1' INT TERM HUP
one(){
  local box="cable-lock-test-$1-$$" r
  docker run -d --rm --name "$box" --privileged --cgroupns=private --tmpfs /run --tmpfs /tmp:exec cable-lock-test >/dev/null || return 2
  [ -d "$out" ] || { docker rm -f "$box" >/dev/null 2>&1; return 1; }
  # Copied, not mounted: the container never sees the folder itself
  COPYFILE_DISABLE=1 tar --no-xattrs --exclude __pycache__ --exclude .git -cf - . | docker exec -i "$box" sh -c 'mkdir /src && tar -xf - -C /src --no-same-owner' &&
    docker exec "$box" timeout 300 bash /src/tests/inside.sh "$1"; r=$?
  docker rm -f "$box" >/dev/null 2>&1
  return $r
}
set -m      # each part apart: Ctrl-C reaches this script alone, and a part still starting can remove its container
for t in "$@"; do
  { one "$t" > "$out/$t" 2>&1; echo $? > "$out/$t.exit"; } 2>/dev/null &
done
set +m
wait
good=0; all=0; bad=0
for t in "$@"; do
  echo "== $t"; cat "$out/$t"
  # Its last line says how many went well: a part that ends before it, or without a test, did not
  g=0; a=0; [[ $(tail -n1 "$out/$t") =~ ^RESULT\ ([0-9]+)\ of\ ([0-9]+)$ ]] && { g=${BASH_REMATCH[1]}; a=${BASH_REMATCH[2]}; }
  good=$((good+g)); all=$((all+a)); [ "$(cat "$out/$t.exit")" = 0 ] && [ "$g" = "$a" ] && [ "$a" -gt 0 ] || { bad=$((bad+1)); echo "BAD $t did not end well"; }
done
worse=; [ $bad = 0 ] || worse=", but $bad of the $# parts did not end well"
[ $# = 1 ] || echo "RESULT $good of $all$worse"
[ $bad = 0 ]
