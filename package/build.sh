#!/bin/bash
# Builds the Debian package. Use: package/build.sh VERSION FOLDER   gives FOLDER/cable-lock.deb and its checksum
set -euo pipefail
cd "$(dirname "$0")/.."
version=${1/-/'~'} out=$2     # 1.0.0-rc.1 is 1.0.0~rc.1 for Debian: older than 1.0.0
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+([~+][a-z0-9.]+)?$ ]] || { echo "Not a version: $version" >&2; exit 2; }
root=$(mktemp -d); trap 'rm -rf "${root:?}"' EXIT; chmod 755 "$root"
install -D -m 755 cable-lock "$root/usr/sbin/cable-lock"
install -D -m 644 -t "$root/usr/lib/cable-lock/cable_lock" cable_lock/*.py
install -D -m 644 -t "$root/usr/lib/systemd/system" package/systemd/*
install -D -m 644 package/nftables.conf "$root/usr/lib/systemd/system/nftables.service.d/cable-lock.conf"
install -D -m 644 -t "$root/usr/share/doc/cable-lock" README.md package/grafana.json
install -D -m 644 LICENSE "$root/usr/share/doc/cable-lock/copyright"
mkdir "$root/DEBIAN" "$root/etc" "$root/etc/cable-lock"
install -m 755 package/preinst package/postinst package/prerm package/postrm "$root/DEBIAN"
sed "s/@VERSION@/$version/" package/control > "$root/DEBIAN/control"
mkdir -p "$out"
dpkg-deb --root-owner-group --build "$root" "$out/cable-lock.deb" >/dev/null
(cd "$out" && sha256sum cable-lock.deb > cable-lock.deb.sha256)
echo "$out/cable-lock.deb"
