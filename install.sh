#!/bin/bash
# Installs or updates CableLock PVE on Proxmox VE 9: downloads the latest package and its checksum, compares them, and installs it.
# Use, in the Shell of the Proxmox machine:
#   bash -c "$(curl -fsSL https://github.com/hfustercabre/cablelock-pve/releases/latest/download/install.sh)"
set -euo pipefail
from=${CABLE_LOCK_FROM:-https://github.com/hfustercabre/cablelock-pve/releases/latest/download}

stop(){ echo "cable-lock: $1. Nothing was installed." >&2; exit 1; }

[ "$(id -u)" = 0 ] || stop "run it as root"
# An update is let through on a later Proxmox, as the package itself does
case "$(dpkg-query -W -f '${db:Status-Status}' cable-lock 2>/dev/null)" in
  ''|not-installed|config-files) [[ "$(pveversion 2>/dev/null)" == pve-manager/9.* ]] || stop "this is not Proxmox VE 9" ;;
esac
folder=$(mktemp -d); trap 'rm -rf "${folder:?}"' EXIT
chmod 755 "$folder"     # apt reads the package as another user
cd "$folder"
curl -fsSL --remote-name-all "$from/cable-lock.deb" "$from/cable-lock.deb.sha256" || stop "the download failed"
sha256sum --status -c cable-lock.deb.sha256 || stop "the package doesn't match its checksum"
apt-get install -y -q "$folder/cable-lock.deb" || { echo "cable-lock: apt failed, its messages are above" >&2; exit 1; }
if [ -t 0 ] && [ -t 1 ]; then cable-lock; fi
