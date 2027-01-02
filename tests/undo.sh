# The automatic undo: every way of not saying yes brings the earlier rules back
# shellcheck shell=bash
. tests/lib.sh
cable nic1 1
A=02:00:00:00:00:0a B=02:00:00:00:00:0b
want(){ printf '[cable.one]\nport = "nic1"\n[cable.one.device.it]\nmac = "%s"\n' "$1" > $SET; }
state(){ echo "$(passes nic1 1 $A 0) $(passes nic1 1 $B 0)"; }
# a terminal of its own for each: say WHAT RUNS IT, with the answers typed after the question
ask(){ python3 tests/terminal.py "$@"; }
py(){ python3 -c "import sys; sys.path.insert(0, '/usr/lib/cable-lock'); from cable_lock import change; $1"; }
mkdir -p /etc/cable-lock
is "nothing set up: open" "$(state)" "yes yes"
want $A; ask kill; is "first rules, menu killed: in force meanwhile" "$(passes nic1 1 $B 0)" no
sleep 3.7; is "first rules without a yes: nothing locked again" "$(state)" "yes yes"
ask y; is "answered yes: the new rules stay" "$(state)" "yes no"
sleep 3.7; is "answered yes: they stay after the time too" "$(state)" "yes no"
want $B; ask kill; is "a second change: in force before the yes" "$(state)" "no yes"
is "another change meanwhile: refused" "$(cable-lock apply 2>&1 </dev/null | grep -c 'waiting for your answer')" 1
sleep 3.7; is "menu killed: earlier rules back after the time" "$(state)" "yes no"
is "the edited file is left as it is" "$(grep -c $B $SET) $(cable-lock status | grep -c 'changes that are not in use')" "1 1"
ask hangup; s=$(state); sleep 3.7; is "terminal closed: earlier rules back after the time" "$s, $(state)" "no yes, yes no"
CABLE_LOCK_SECONDS=60 ask n; is "answered no: earlier rules back at once" "$(state)" "yes no"
is "answered no: no countdown left" "$(systemctl list-units --all | grep -c cable-lock-undo)" 0
ask wait; is "no answer in time: earlier rules back" "$(state)" "yes no"
ask kill; systemctl kill -s KILL cable-lock-undo.service; s=$(state); sleep 3.7; is "the countdown itself killed: it starts again, and undoes" "$s, $(state)" "no yes, yes no"
# the undo fails again and again at first: it is tried until it works
ask kill; mv /usr/sbin/nft /usr/sbin/nft.gone; sleep 9; mv /usr/sbin/nft.gone /usr/sbin/nft; sleep 1.6; is "nft fails for a while: the undo is tried until it works" "$(state)" "yes no"
ask kill; sleep 1.5; systemctl daemon-reload; sleep 1.8; is "a package installed meanwhile: the countdown doesn't start again" "$(state)" "yes no"
restart(){ nft delete table netdev cable-lock; rm -rf /run/cable-lock; systemctl stop cable-lock-undo.service 2>/dev/null; systemctl reset-failed; systemctl stop cable-lock; systemctl start cable-lock; }
CABLE_LOCK_SECONDS=60 ask kill; restart; is "restart before the yes: earlier rules" "$(state)" "yes no"
restart; is "restart after editing by hand: earlier rules" "$(grep -c $B $SET) $(state)" "1 yes no"
CABLE_LOCK_SECONDS=60 ask kill; systemctl restart cable-lock; is "the service restarted during the countdown: earlier rules, nothing waiting" "$(state) $(ls /run/cable-lock/pending.json 2>/dev/null)" "yes no "
ask y; is "yes to the second change" "$(state)" "no yes"
echo y | cable-lock off >/dev/null; is "off: open" "$(state)" "yes yes"
rm /var/lib/cable-lock/off; systemctl restart cable-lock; want $A; CABLE_LOCK_SECONDS=2 ask kill; mount --bind /var/lib/cable-lock /var/lib/cable-lock; mount -o remount,ro,bind /var/lib/cable-lock
o=$(echo y | cable-lock off 2>&1); s=$(state); sleep 2.7; is "off with a disk that can't be written to: open, also after the countdown, and it says so" "$(grep -c 'lock again at the next start' <<<"$o") $s $(state)" "1 yes yes yes yes"
umount /var/lib/cable-lock; systemctl restart cable-lock; mv /usr/sbin/nft /usr/sbin/nft.gone; echo y | cable-lock off >/dev/null 2>&1; s=$?; mv /usr/sbin/nft.gone /usr/sbin/nft
is "off, and nft fails: an error, but it is off from the next start on" "$s $(systemctl restart cable-lock; state)" "1 yes yes"; rm /var/lib/cable-lock/off; systemctl restart cable-lock; is "and locked again at the next start" "$(state)" "no yes"; echo y | cable-lock off >/dev/null
restart 2>/dev/null; is "off: still open after a restart" "$(state)" "yes yes"
want $A; cable-lock apply </dev/null >/tmp/o; is "a change while off: saved, still off" "$(state) $(grep -c 'is off' /tmp/o)" "yes yes 1"
ask kill on; s=$(state); sleep 3.7; is "on without a yes: in force, then off again" "$s, $(state)" "yes no, yes yes"
ask y on; is "on with a yes" "$(state)" "yes no"
want zz; is "wrong settings: refused, the rules stay" "$(cable-lock apply 2>&1 </dev/null | grep -c 'line 4.*not a MAC') $(state)" "1 yes no"
want $B; mv /usr/bin/systemd-run /usr/bin/gone; printf '#!/bin/sh\nexit 1\n' > /usr/bin/systemd-run; chmod +x /usr/bin/systemd-run; is "no timer: nothing changes" "$(cable-lock apply 2>&1 </dev/null | grep -c 'countdown did not start') $(state)" "1 yes no"; mv /usr/bin/gone /usr/bin/systemd-run
key(){ printf '[cable.one]\nport = "nic1"\n[cable.one.device.it]\nmac = "%s"\ncheck = "%s"\naddress = "%s"\n' "$A" "$1" "$2" > $SET; hint; }
hint(){ cable-lock apply <<<y | grep -c 'still has the key'; }
mkdir -p /etc/cable-lock/keys; key ssh 192.0.2.9:22 >/dev/null; echo old > /etc/cable-lock/keys/it
echo k > /etc/cable-lock/unifi-api-key; key unifi 192.0.2.7:443 >/dev/null; s=$(cat /etc/cable-lock/unifi-api-key); sed -i s/$A/$B/ $SET
is "another MAC with UniFi: its key is not the device's, so nothing is said" "$(hint)" 0
key ssh 192.0.2.9:22 >/dev/null; is "the API key of UniFi: kept while a device uses it, deleted when none does" "$s $(ls /etc/cable-lock/unifi-api-key 2>/dev/null)" "k "
sed -i s/$A/$B/ $SET; is "another MAC by hand, checked by its SSH key: it is said" "$(hint)" 1
key ssh 192.0.2.9:22 >/dev/null
is "another kind of check by hand: says that the saved key is an old one, not for a new address alone" "$(key certificate 192.0.2.9:443) $(key certificate 192.0.2.8:443)" "1 0"
echo mine > /etc/cable-lock/keys/it; sed -i 's/device.it/device.that/' $SET; o=$(cable-lock apply </dev/null)
is "a device renamed by hand: its saved key goes with the name" "$(grep -c 'one: rename it to that' <<<"$o") $(grep -c 'no saved key' <<<"$o") $(ls /etc/cable-lock/keys) $(cat /etc/cable-lock/keys/that)" "1 0 that mine"
sed -i 's/device.that/device.it/; s/"certificate"/"ssh"/' $SET; cable-lock apply </dev/null >/dev/null; is "renamed by hand, with another kind of check: its key was for the other one" "$(ls /etc/cable-lock/keys)" ""
sed -i 's/device.it/device.that/' $SET; is "renamed without a saved key: no empty one, and it says so" "$(cable-lock apply </dev/null | grep -c 'no saved key') $(ls /etc/cable-lock/keys)" "1 "
echo mine > /etc/cable-lock/keys/that; py "change.apply(change.read(change.CONFIRMED).replace('device.that', 'device.it'), keys={'it': 'other\n'})"; is "renamed, with a new key: the new one is saved" "$(ls /etc/cable-lock/keys) $(cat /etc/cable-lock/keys/it)" "it other"
sed -i s/nic1/nic9/ $SET; ask y; s=$(grep -c nic9 /var/lib/cable-lock/confirmed.toml); sed -i s/nic9/nic1/ $SET; ask y; is "the port changed by hand, as when it got another name: the keys stay" "$s $(cat /etc/cable-lock/keys/it)" "1 other"
o=$(echo n | cable-lock off); is "off, answered no: still locked" "$? $(grep -c 'Nothing changed' <<<"$o") $(state)" "1 1 yes no"
two(){ printf '[cable.one]\nport = "nic1"\n[cable.one.device.%s]\nmac = "%s"\ncheck = "%s"\naddress = "192.0.2.9:22"\n[cable.two]\nport = "nic9"\n[cable.two.device.%s]\nmac = "%s"\n%s' "$1" $A "${KIND:-ssh}" "$2" $B "$3" > $SET; o=$(cable-lock apply <<<y); }
SSH=$'check = "ssh"\naddress = "192.0.2.8:22"\n'
two kvm box "$SSH"; echo K > /etc/cable-lock/keys/kvm; echo B > /etc/cable-lock/keys/box
two box other; is "renamed by hand to the name of a removed device: its own key, and no warning" "$(grep -c 'still has the key' <<<"$o") $(cat /etc/cable-lock/keys/box)" "0 K"
two kvm box "$SSH"; rm /etc/cable-lock/keys/kvm; echo B > /etc/cable-lock/keys/box
two box other; is "the same without a saved key: not that of the removed one, and it says so" "$(grep -c 'box has no saved key' <<<"$o") $(cat /etc/cable-lock/keys/box)" "1 "
two kvm box "$SSH"; echo K > /etc/cable-lock/keys/kvm; echo B > /etc/cable-lock/keys/box
cp $SET /tmp/before; KIND=certificate two box other >/dev/null; cp $SET /tmp/after; cp /tmp/before $SET; cable-lock apply <<<y >/dev/null; echo K > /etc/cable-lock/keys/kvm; echo B > /etc/cable-lock/keys/box
is "before it is applied, nobody is said to keep a key" "$(py "from cable_lock import keys, settings; print(keys.outdated(change.confirmed(), settings.parse(open('/tmp/after').read())))")" "[]"
KIND=certificate two box other; is "and with another kind of check: neither key" "$(grep -c 'box has no saved key' <<<"$o") $(grep -c 'still has the key' <<<"$o") $(cat /etc/cable-lock/keys/box)" "1 0 "
two kvm box "$SSH"; echo K > /etc/cable-lock/keys/kvm; echo B > /etc/cable-lock/keys/box
KIND=none two box other; is "and with only its MAC: neither, for when it gets a key check again" "$(grep -c 'rename kvm to box' <<<"$o") $(cat /etc/cable-lock/keys/box)" "1 "
systemctl stop cable-lock; want $B; ask n; for _ in $(seq 50); do systemctl is-active -q cable-lock && break; sleep .1; done; is "stopped, then a change answered no: locked again, and systemd knows it" "$(state) $(systemctl is-active cable-lock)" "yes no active"
is "on, when it is on already: refused" "$(cable-lock on 2>&1 </dev/null | grep -c 'already on') $(state)" "1 yes no"
: > $SET; ask kill; s=$(state); sleep 3.7; is "the last cable unlocked, without a yes: open, then locked again" "$s, $(state)" "yes yes, yes no"
ask y; sleep 3.7; is "and with a yes: open, and no rules left" "$(state) $(nft list tables | grep -c cable-lock)" "yes yes 0"
touch /var/lib/cable-lock/off; is "on, with no cable set up: refused" "$(cable-lock on 2>&1 </dev/null | grep -c 'No cable is set up yet')" 1; rm /var/lib/cable-lock/off
# a window that ends between its note and its rules, then a yes in another one
want $A; ask y; want $B
mkdir -p /tmp/dies; printf '#!/bin/sh\nkill -9 $PPID\n' > /tmp/dies/nft; chmod +x /tmp/dies/nft
PATH=/tmp/dies:$PATH CABLE_LOCK_SECONDS=60 cable-lock apply </dev/null >/dev/null 2>&1; is "(the rules of the change are not loaded)" "$(state)" "yes no"
py "t = change.pending()['until'] + 1; change.confirm(t); change.undo(t)"; is "a yes and a no to another change: this one still waits" "$(cable-lock status | grep -c waiting)" 1
py "change.confirm(change.pending()['until'])" 2>/dev/null; is "a yes to rules that never loaded, so that nobody tried: the earlier ones stay, and are what is saved" "$(state) $(grep -c $A /var/lib/cable-lock/confirmed.toml) $(cable-lock status | grep -c waiting)" "yes no 1 0"
is "nothing is left waiting" "$(cable-lock status | grep -c waiting)" 0
CABLE_LOCK_SECONDS=2 ask kill; cp /var/lib/cable-lock/confirmed.toml /tmp/c; printf 'broken\377' > /var/lib/cable-lock/confirmed.toml; sleep 3
is "the earlier settings can't be read at the undo: open, not locked by rules nobody confirmed" "$(state)" "yes yes"
is "status says that they are damaged" "$(cable-lock status 2>&1 | grep -c 'copy of the settings is damaged')" 1
printf 'broken\377' > /var/lib/cable-lock/confirmed.toml; want $A; printf '# caf\351\n' >> $SET; ask y; is "applying again puts them right, also with a comment in another encoding" "$(state) $(cable-lock status | grep -c '^one')" "yes no 1"
cp /tmp/c /var/lib/cable-lock/confirmed.toml; systemctl restart cable-lock; is "and back once they can" "$(state)" "yes no"
end
