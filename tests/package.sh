# The package: installing locks nothing, an update never opens the cables, and removing it leaves nothing behind
# shellcheck shell=bash
. tests/lib.sh
files(){ find / -xdev \( -path /proc -o -path /sys -o -path /tmp -o -path /run -o -path /src -o -path /var/lib/dpkg -o -path /var/log -o -path /var/cache -o -path /var/lib/systemd -o -path /var/lib/apt \) -prune -o -print | sort; find /run -name '*cable-lock*'; }
get(){ apt-get install -yq "$1" >/tmp/apt 2>&1; }
cable nic1 1; K=02:00:00:00:00:0a X=02:00:00:00:00:66
mkdir -p /var/lib/prometheus/node-exporter; files > /tmp/before
echo 'pve-manager/8.4.1/x' > /etc/pretend-version; get /tmp/v1/cable-lock.deb; is "Proxmox VE 8: refused" "$? $(grep -c 'needs Proxmox VE 9' /tmp/apt) $(dpkg-query -W -f '${db:Status-Status}' cable-lock 2>/dev/null)" "100 1 not-installed"
echo 'pve-manager/9.3.1/x' > /etc/pretend-version; get /tmp/v1/cable-lock.deb; is "installed, and says what to do next" "$? $(tr -d '\r' < /tmp/apt | grep -c '^Run cable-lock to set it up.$')" "0 1"
is "installing locks nothing" "$(passes nic1 1 $X 0) $(nft list ruleset | wc -l)" "yes 0"
is "on at every start" "$(systemctl is-enabled cable-lock.service cable-lock-check.timer | xargs) $(systemctl is-active cable-lock-check.timer)" "enabled enabled active"
is "starts after Debian's own service for nftables, which empties all rules" "$(systemctl show cable-lock.service -p After --value | tr ' ' '\n' | grep -cx nftables.service)" 1
is "it checks again before a bridge forgets a device, which is after 5 minutes" "$(systemctl show cable-lock-check.timer -p TimersMonotonic | grep -o 'OnUnitActiveUSec=[^ ]*') $(systemctl show cable-lock-check.timer -p AccuracyUSec --value)" "OnUnitActiveUSec=4min 1s"
is "no failed units" "$(systemctl --failed --no-legend | grep -c cable-lock)" 0
printf '[cable.one]\nport = "nic1"\n[cable.one.device.it]\nmac = "%s"\n' $K > $SET
python3 tests/terminal.py y; is "locked" "$(passes nic1 1 $K 0) $(passes nic1 1 $X 0)" "yes no"
nft delete chain netdev cable-lock cable-one; systemctl start cable-lock-check.service; is "the check, as systemd runs it: loads the rules of a late port again" "$(passes nic1 1 $K 0) $(passes nic1 1 $X 0)" "yes no"
is "and writes the numbers" "$(grep -c '^cable_lock_rules{cable="one"} 1$' /var/lib/prometheus/node-exporter/cable-lock.prom)" 1
# a stranger sends the whole time; what gets in is counted by a rule of the test, after ours
nft -f - <<E
table netdev watch { chain c { type filter hook ingress device "nic1" priority 0; policy accept; ether saddr $X counter comment "in"
}
}
E
ip -n outside link set c-nic1 address $X; ip -n outside addr add 10.99.1.2/24 dev c-nic1; ip -n outside neigh replace 10.99.1.1 lladdr "$(cat /sys/class/net/nic1/address)" dev c-nic1
came(){ nft list table netdev watch | sed -n 's/.*packets \([0-9]*\) .*/\1/p'; }
ip netns exec outside ping -i .002 -q 10.99.1.1 >/dev/null 2>&1 & P=$!
sleep .3; package/build.sh 1.1.0 /tmp/v2 >/dev/null; get /tmp/v2/cable-lock.deb; r=$?; sleep .3
sent=$(nft list chain netdev cable-lock cable-one | sed -n 's/.*packets \([0-9]*\) .*/\1/p')
is "update: a stranger was dropped the whole time" "$r $(dpkg-query -W -f '${Version}' cable-lock) $(came) $([ "$sent" -gt 20 ] && echo many || echo "only $sent")" "0 1.1.0 0 many"
nft flush chain netdev cable-lock cable-one; sleep .2; is "(the test sees it when the rules do have a gap)" "$([ "$(came)" -gt 0 ] && echo seen)" seen
kill $P; wait $P 2>/dev/null; ip -n outside addr del 10.99.1.2/24 dev c-nic1; nft delete table netdev watch; systemctl reload cable-lock
printf '[cable.one]\nport = "nic1"\n[cable.one.device.it]\nmac = "%s"\n' $X > $SET
CABLE_LOCK_SECONDS=20 python3 tests/terminal.py kill; get /tmp/v1/cable-lock.deb; apt-get install -yq --allow-downgrades /tmp/v1/cable-lock.deb >/tmp/apt 2>&1
is "an update during the countdown: it says that the new version's rules aren't in use yet" "$(tr -d '\r' < /tmp/apt | grep -c 'systemctl reload cable-lock')" 1
s=$(passes nic1 1 $X 0); for _ in $(seq 60); do [ "$(passes nic1 1 $X 0)" = yes ] || break; sleep .5; done; is "an update during the countdown: it goes on, and undoes" "$s $(passes nic1 1 $X 0) $(passes nic1 1 $K 0)" "yes no yes"
# a link instead of the folder of the numbers: what it points to stays
mkdir /tmp/other; echo mine > /tmp/other/cable-lock.prom; mv /var/lib/prometheus/node-exporter /tmp/real; ln -s /tmp/other /var/lib/prometheus/node-exporter
apt-get remove -yq cable-lock >/dev/null 2>&1; rm /var/lib/prometheus/node-exporter; mv /tmp/real /var/lib/prometheus/node-exporter; is "removed: only its own numbers are deleted" "$(cat /tmp/other/cable-lock.prom)" mine
is "removed: open, settings kept" "$(passes nic1 1 $X 0) $(nft list ruleset | wc -l) $(ls $SET)" "yes 0 $SET"
get /tmp/v1/cable-lock.deb; is "installed again: nothing locked until it is turned on, and it says so" "$(passes nic1 1 $X 0) $(cable-lock status | grep -c 'cable-lock is off') $(tr -d '\r' < /tmp/apt | grep -c '^cable-lock is off. To lock the cables again')" "yes 1 1"
python3 tests/terminal.py y on; is "turned on: as before" "$(passes nic1 1 $K 0) $(passes nic1 1 $X 0)" "yes no"
CABLE_LOCK_SECONDS=30 python3 tests/terminal.py kill; apt-get purge -yq cable-lock >/dev/null 2>&1
is "purged during a countdown: open, and no countdown" "$(passes nic1 1 $X 0) $(systemctl list-units --all | grep -c cable-lock)" "yes 0"
files > /tmp/after; diff /tmp/before /tmp/after > /tmp/diff; is "purge: no file left" "$(grep '^>' /tmp/diff | xargs)" ""
end
