#!/bin/bash
# Runs inside the container: installs the package, then one of the tests
set -u
[ -e /etc/pretend-version ] || { echo "Only inside the test container: use tests/run.sh"; exit 2; }
cd /src || exit 2
for _ in $(seq 100); do systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded' && break; sleep .1; done
package/build.sh 1.0.0 /tmp/v1 >/dev/null || { echo "BAD the package doesn't build"; exit 1; }
mkdir -p /etc/systemd/system.conf.d; printf '[Manager]\nDefaultEnvironment=CABLE_LOCK_PRETEND=veth CABLE_LOCK_SECONDS=%s\n' "3" > /etc/systemd/system.conf.d/test.conf; systemctl daemon-reexec
export CABLE_LOCK_PRETEND=veth CABLE_LOCK_SECONDS=3
case $1 in package|install) ;; *) apt-get install -yq /tmp/v1/cable-lock.deb >/tmp/apt 2>&1 || { cat /tmp/apt; exit 1; }; systemctl stop cable-lock-check.timer ;; esac
export CABLE_LOCK_CODE=/usr/lib/cable-lock PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
case $1 in menu) set -- menu setup ;; change|windows|limits) set -- menu "$1" ;; esac
if [ -e "tests/$1.py" ]; then python3 "tests/$1.py" "${@:2}"; else bash "tests/$1.sh"; fi
