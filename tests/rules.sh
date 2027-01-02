# Who gets through a locked cable and who doesn't
# shellcheck shell=bash
. tests/lib.sh
load(){ mkdir -p /var/lib/cable-lock; cat > /var/lib/cable-lock/confirmed.toml; systemctl restart cable-lock || { echo "BAD the rules don't load"; exit 1; }; }
SW=02:00:00:00:00:10 KVM=02:00:00:00:00:20 PC=02:00:00:00:00:30 X=02:00:00:00:00:66
cable nic1 1; cable nic2 2; cable nic3 3
is "without rules, a stranger passes" "$(passes nic1 1 $X 0) $(passes nic1 1 $X 20)" "yes yes"
load <<E
[cable.switch]
port = "nic1"
open_vlans = [90]
[cable.switch.device.sw]
mac = "$SW"
[cable.switch.device.kvm]
mac = "$KVM"
vlans = [0, 10]
[cable.switch.device.pc]
mac = "$PC"
vlans = [20]
[cable.free]
port = "nic2"
open_vlans = [0]
E
is "a known device on its VLAN: passes" "$(passes nic1 1 $PC 20)" yes
is "a known device on a VLAN that isn't its own or open: dropped" "$(passes nic1 1 $PC 10) $(passes nic1 1 $PC 0) $(passes nic1 1 $KVM 20)" "no no no"
is "a device of two VLANs, on both" "$(passes nic1 1 $KVM 0) $(passes nic1 1 $KVM 10)" "yes yes"
is "an open VLAN: a stranger and a known device pass" "$(passes nic1 1 $X 90) $(passes nic1 1 $KVM 90)" "yes yes"
is "a stranger: dropped untagged and on the devices' VLANs" "$(passes nic1 1 $X 0) $(passes nic1 1 $X 10) $(passes nic1 1 $X 20)" "no no no"
is "untagged open to anyone: a stranger passes, on a VLAN it doesn't" "$(passes nic2 2 $X 0) $(passes nic2 2 $X 20)" "yes no"
is "a port that isn't locked: a stranger passes" "$(passes nic3 3 $X 0)" yes
# a frame with only a priority (VLAN 0) counts as untagged
priority(){ # MAC [SECOND TAG] [FIRST TAG] [CABLE] [PORT]: frames dropped after one ARP request with these tags, VLAN 0 if not said
  python3 - "$1" "${2:-}" "${3:-8100a000}" "${4:-switch}" "${5:-nic1}" <<'P'
import subprocess, sys
d = lambda: int(subprocess.run(f"nft list chain netdev cable-lock cable-{sys.argv[4]} | sed -n 's/.*packets \\([0-9]*\\) .*/\\1/p'", shell=True, capture_output=True, text=True).stdout)
a = d(); m = bytes.fromhex(sys.argv[1].replace(':', ''))
subprocess.run(['ip', 'netns', 'exec', 'outside', 'python3', '-c', f"import socket; s=socket.socket(17,3); s.bind(('c-{sys.argv[5]}',0)); s.send({bytes([255]*6)+m+bytes.fromhex(sys.argv[3]+sys.argv[2]+'0806')+bytes(46)!r})"], check=True)
print(d() - a)
P
}
is "a frame with only a priority: the known device passes, a stranger doesn't" "$(priority $SW) $(priority $X)" "0 1"
is "a second VLAN tag behind the priority, or an outer 802.1ad one: dropped, also for the known device" "$(priority $SW 81000014) $(priority $SW 88a80014)  $(priority $SW '' 88a80014)" "1 1  1"
is "the same where untagged is open to anyone" "$(priority $X 81000014 8100a000 free nic2) $(priority $X '' 88a80014 free nic2) $(priority $X '' 8100a000 free nic2)" "1 1 0"
says(){ cable-lock status | tr -s ' '; }
is "status shows the drops of each cable" "$(says | grep -cE '^switch nic1 on, [1-9][0-9]* dropped|^free nic2 on, [1-9]')" 2
is "who was dropped is remembered, with its VLAN" "$(python3 - <<'P'
import sys; sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import change, network
s = network.seen(change.confirmed())['nic1']
print(sorted(s['02:00:00:00:00:66']), sorted(s['02:00:00:00:00:30']))
P
)" "[0, 10, 20] [0, 10]"
is "a second VLAN tag behind one that passes: dropped, on a device's VLAN and on an open one" "$(priority $PC '' 81000014) $(priority $PC 81000014 81000014) $(priority $PC 88a80014 81000014)  $(priority $X '' 8100005a) $(priority $X 81000014 8100005a)" "0 1 1  0 1"
# a bridge for each VLAN, as in vmbr10 with nic3.10
ip link add vmbr10 type bridge; ip link set vmbr10 up; ip addr del 10.110.3.1/24 dev nic3.10; ip link set nic3.10 master vmbr10; ip addr add 10.110.3.1/24 dev vmbr10
load <<E
[cable.third]
port = "nic3"
[cable.third.device.pc]
mac = "$PC"
vlans = [10]
E
is "one bridge per VLAN: stranger dropped, device passes" "$(passes nic3 3 $X 10) $(passes nic3 3 $PC 10)" "no yes"
is "the cables of the settings before are open again" "$(passes nic1 1 $X 0)" yes
# the same with Proxmox itself on a VLAN: that bridge remembers no VLAN, but the neighbours do
ip link add vmbr3 type bridge; ip link set vmbr3 up; ip link set nic1 master vmbr3; ip link add link vmbr3 name vmbr3.20 type vlan id 20; ip link set vmbr3.20 up; ip link del nic1.20; ip addr add 10.120.1.1/24 dev vmbr3.20
is "a device on VLAN 20 of a bridge without VLANs is seen on 20, not as untagged" "$(passes nic1 1 $PC 20) $(python3 - <<'P'
import sys; sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import network
print(network.heard()['nic1'].get('02:00:00:00:00:30'), network.ports()['nic1']['plain'], network.ports()['nic2']['plain'] or '-')
P
)" "yes {20: '10.120.1.2'} vmbr3 -"
ip link set nic1 nomaster
# a bridge with VLANs
ip link add vmbr1 type bridge vlan_filtering 1; ip link set vmbr1 up; ip addr del 10.99.2.1/24 dev nic2; ip link set nic2 master vmbr1; ip addr add 10.99.2.1/24 dev vmbr1
load <<E
[cable.second]
port = "nic2"
[cable.second.device.pc]
mac = "$PC"
E
is "a bridge with VLANs: stranger dropped, device passes" "$(passes nic2 2 $X 0) $(passes nic2 2 $PC 0)" "no yes"
is "a bridge, a VLAN interface: refused, they are no cables" "$(for p in vmbr1 nic2.20; do printf '[cable.x]\nport = "%s"\nopen_vlans = [0]\n' $p > $SET; cable-lock apply </dev/null 2>&1 | grep -c 'not a network port'; done | xargs)" "1 1"
# a port that came after the rules, on a kernel that doesn't lock it by itself
nft delete chain netdev cable-lock cable-second; s=$(passes nic2 2 $X 0); cable-lock check > /tmp/o; is "a port that came after the rules: locked at the next check" "$s $(passes nic2 2 $X 0) $(grep -c 'loaded again: second' /tmp/o)" "yes no 1"
systemctl stop cable-lock; cable-lock check >/dev/null; is "the service stopped on purpose: the check doesn't lock again" "$(passes nic2 2 $X 0)" yes; systemctl start cable-lock
# who is on a cable is known from what passed: whatever a bridge forgets, or the ARP says
nas(){ # PORT NUMBER
  load <<E
[cable.direct]
port = "$1"
[cable.direct.device.nas]
mac = "$PC"
check = "ssh"
address = "10.99.$2.2:22"
E
  mkdir -p /etc/cable-lock/keys; echo '10.99.0.0 ssh-ed25519 AAAA' > /etc/cable-lock/keys/nas; }
how(){ CABLE_LOCK_WAIT=1 python3 - <<'P'
import sys; sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import change, keys
print(keys.look(change.confirmed())['nas'])
P
}
nas nic1 1; ip neigh flush all; s=$(how)
ip netns exec outside python3 - $PC $X <<'P'
import socket, sys
m, x = (bytes.fromhex(a.replace(':', '')) for a in sys.argv[1:])
s = socket.socket(17, 3); s.bind(('c-nic1', 0))
s.send(bytes([255] * 6) + m + bytes.fromhex('0806' '0001' '0800' '0604' '0001') + x + bytes([10, 99, 1, 2]) + bytes(6) + bytes([10, 99, 1, 1]) + bytes(18))
P
sleep .2; is "a copied MAC that says another one in its ARP, on a port without a bridge: it is asked for its key" "$s, $(ip neigh show dev nic1 | grep -c $X), $(how)" "None, 1, no key"
is "who passed is not shown as dropped" "$(cable-lock status | grep -c '^direct .*on, 0 dropped') $(python3 -c "
import sys; sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import change, rules
print(rules.strangers(change.confirmed()))")" "1 {}"
ip -n outside link set c-nic1 down; sleep .2; s=$(how); ip -n outside link set c-nic1 up; is "unplugged: not connected at once, although it passed a moment ago" "$s" None
nas nic2 2; ip link set vmbr1 type bridge ageing_time 0; s=$(how); is "a bridge that forgets at once: the device is asked" "$s, $(passes nic2 2 $PC 0), $(how)" "None, yes, no key"
ip -n outside link set c-nic1 address $X; nas nic1 1; ip link add bond0 type bond; ip addr flush dev nic1; ip link set nic1 down; ip link set nic1 master bond0; ip link set bond0 up; ip link set nic1 up; ip neigh flush all; s=$(how)
sleep .5; passes nic1 1 $PC 0 >/dev/null; is "a port put in a bond after it was locked: the device is asked" "$s, $(how)" "None, no key"
ip link set nic1 nomaster; ip link del bond0; ip link set nic1 up; ip addr add 10.99.1.1/24 dev nic1
# a missing port
load <<E
[cable.gone]
port = "nic9"
[cable.gone.device.sw]
mac = "$SW"
[cable.first]
port = "nic1"
[cable.first.device.pc]
mac = "$PC"
E
rm -f /tmp/mail; for _ in 1 2 3 4; do systemctl start cable-lock-check.service; done      # as the timer does
is "missing port: the others drop a stranger, 1 email" "$(passes nic1 1 $X 0) $(passes nic1 1 $PC 0) $(grep -c ^Subject: /tmp/mail)" "no yes 1"
is "the email names the cable and the port" "$(grep -c '^Subject: cable-lock is off: gone$' /tmp/mail) $(grep -c 'A port is missing' /tmp/mail)" "1 1"
is "status names the missing port" "$(says | grep -c '^gone nic9 off: the port is missing')" 1
# an older kernel refuses all the rules because of it
mkdir /tmp/old; printf '#!/bin/sh\nt=$(cat); case "$t" in *nic9*) exit 1 ;; esac\nprintf "%%s\\n" "$t" | /usr/sbin/nft "$@"\n' > /tmp/old/nft; chmod +x /tmp/old/nft; nft delete table netdev cable-lock; s=$(passes nic1 1 $X 0)
PATH=/tmp/old:$PATH cable-lock load; is "missing port, on a kernel that refuses it: the others are locked all the same" "$s $(passes nic1 1 $X 0) $(passes nic1 1 $PC 0) $(nft list table netdev cable-lock | grep -c nic9)" "yes no yes 0"
# Debian's own service for nftables empties everything that nft has, also cable-lock's rules. A little later they are back: no matter how it was done, and only if they were there
settled(){ for _ in $(seq 100); do systemctl list-jobs | grep -q cable-lock || return 0; sleep .1; done; }
r=; for how in start reload restart stop; do systemctl $how nftables; settled; r+="$(nft list table inet filter 2>/dev/null | grep -c 'chain input') $(passes nic1 1 $X 0) $(passes nic1 1 $PC 0), "; done
is "Debian's nftables service started, reloaded, restarted and stopped: a stranger is dropped after each" "$r" "1 no yes, 1 no yes, 1 no yes, 0 no yes, "
systemctl stop cable-lock; systemctl start nftables; settled; s=$(systemctl is-active cable-lock); systemctl stop nftables; settled
is "the same with cable-lock stopped on purpose: it stays stopped" "$s $(systemctl is-active cable-lock) $(passes nic1 1 $X 0)" "inactive inactive yes"; systemctl start cable-lock
cp /var/lib/cable-lock/confirmed.toml $SET; echo broken > /var/lib/cable-lock/confirmed.toml; systemctl restart cable-lock 2>/dev/null; s=$(systemctl is-active cable-lock); python3 tests/terminal.py y; settled
systemctl start nftables; settled; is "a start that failed, put right by applying: then a stranger is dropped after it too" "$s $(passes nic1 1 $X 0) $(passes nic1 1 $PC 0)" "failed no yes"; systemctl stop nftables; settled
# the program as systemd removes the rules
systemctl stop cable-lock; is "the service stopped: open" "$(passes nic1 1 $X 0)" yes
systemctl start cable-lock; is "and started: locked" "$(passes nic1 1 $X 0)" no
end
