# Debian 13, which Proxmox VE 9 is built on, with systemd running and a pretend Proxmox: only its version, and a sendmail that writes to a file
FROM debian:13-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update -q && apt-get install -yq --no-install-recommends systemd nftables iproute2 iputils-ping python3 python3-pyte openssh-client openssh-server openssl curl ca-certificates procps jq git >/dev/null
RUN set -e; mkdir -p /p/DEBIAN /p/usr/bin /p/usr/sbin; \
  printf 'Package: pve-manager\nVersion: 9.3.1\nArchitecture: all\nMaintainer: test <test@example.org>\nProvides: mail-transport-agent\nDescription: pretend\n' > /p/DEBIAN/control; \
  printf '#!/bin/sh\ncat /etc/pretend-version\n' > /p/usr/bin/pveversion; printf '#!/bin/sh\ncat >> /tmp/mail\n' > /p/usr/sbin/sendmail; chmod 755 /p/usr/bin/pveversion /p/usr/sbin/sendmail; \
  echo 'pve-manager/9.3.1/abc (running kernel: 7.0.14-36-pve)' > /etc/pretend-version; dpkg-deb --build /p /p.deb >/dev/null; dpkg -i /p.deb >/dev/null; rm -r /p
STOPSIGNAL SIGRTMIN+3
CMD ["/lib/systemd/systemd"]
