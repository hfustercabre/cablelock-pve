# The one line: what it refuses, and that it installs
# shellcheck shell=bash
. tests/lib.sh
export CABLE_LOCK_FROM=file:///tmp/v1
there(){ dpkg-query -W -f '${db:Status-Status}' cable-lock 2>/dev/null || echo no; }
line(){ bash -c "$(cat install.sh)" </dev/null >/tmp/o 2>&1; echo $?; }
echo 'pve-manager/8.4.1/x' > /etc/pretend-version; is "not Proxmox VE 9: nothing installed" "$(line) $(grep -c 'not Proxmox VE 9. Nothing was installed' /tmp/o) $(there)" "1 1 no"
mv /usr/bin/pveversion /tmp/; is "not Proxmox at all: nothing installed" "$(line) $(there)" "1 no"; mv /tmp/pveversion /usr/bin/
echo 'pve-manager/9.0.3/x' > /etc/pretend-version
cp -R /tmp/v1 /tmp/bad; echo x >> /tmp/bad/cable-lock.deb; is "wrong checksum: nothing installed" "$(CABLE_LOCK_FROM=file:///tmp/bad line) $(grep -c "doesn't match its checksum" /tmp/o) $(there)" "1 1 no"
is "no download: nothing installed" "$(CABLE_LOCK_FROM=file:///tmp/none line) $(grep -c 'download failed' /tmp/o) $(there)" "1 1 no"
is "not root: nothing installed" "$(setpriv --reuid 1000 bash -c "$(cat install.sh)" </dev/null 2>&1 | grep -c 'as root') $(there)" "1 no"
is "the right package: installed" "$(line) $(there)" "0 installed"
printf '#!/bin/sh\n/usr/bin/apt-get.real "$@"; exit 100\n' > /tmp/apt; mv /usr/bin/apt-get /usr/bin/apt-get.real; install -m 755 /tmp/apt /usr/bin/apt-get
is "apt fails for another package: not called uninstalled" "$(line) $(grep -c 'Nothing was installed' /tmp/o) $(grep -c 'apt failed' /tmp/o)" "1 0 1"; mv /usr/bin/apt-get.real /usr/bin/apt-get
is "the same line again: still there" "$(line) $(there)" "0 installed"
echo 'pve-manager/10.0.1/x' > /etc/pretend-version; package/build.sh 1.1.0 /tmp/v2 >/dev/null
is "a later version on a later Proxmox: it still updates" "$(CABLE_LOCK_FROM=file:///tmp/v2 line) $(dpkg-query -W -f '${Version}' cable-lock)" "0 1.1.0"
dpkg --unpack /tmp/v2/cable-lock.deb >/dev/null 2>&1; is "the same after an update that stopped half-way" "$(there) $(CABLE_LOCK_FROM=file:///tmp/v2 line) $(there)" "unpacked 0 installed"
apt-get remove -yq cable-lock >/dev/null 2>&1; is "but doesn't install there" "$(line) $(grep -c 'not Proxmox VE 9. Nothing was installed' /tmp/o) $(there)" "1 1 config-files"
is "no file left behind in /tmp" "$(find /tmp -maxdepth 1 -name 'tmp.*' | wc -l)" 0
of(){ grep -o 'bash -c "$(curl [^)]*)"' "$1"; }
is "the README's line is the script's own, from the latest release, which holds it" "$([ "$(of README.md)" = "$(of install.sh)" ] && echo same) $(of README.md | grep -c '/releases/latest/download/install.sh)') $(grep -c '^ *gh release create .* install.sh$' .github/workflows/release.yml)" "same 1 1"
end
