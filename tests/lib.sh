# Shared by the shell tests: the results, and pretend cables between this machine and another one ("outside")
# shellcheck shell=bash
good=0; bad=0; n=0
is(){ if [ "$2" = "$3" ]; then good=$((good+1)); echo "OK  $1"; else bad=$((bad+1)); echo "BAD $1: $2, expected $3"; fi; }
end(){ echo "RESULT $good of $((good+bad))"; [ $bad = 0 ]; exit; }
# shellcheck disable=SC2034      # for the tests that read this file
SET=/etc/cable-lock/settings.toml
ip netns add outside
# No IPv6 there: it sends frames nobody asked for, and one more dropped frame is a wrong count
ip netns exec outside sysctl -qw net.ipv6.conf.default.disable_ipv6=1 || exit 1
# cable NAME NUMBER: a port with an address on each VLAN (10.1VLAN.NUMBER.1); the other end is c-NAME
cable(){
  ip link add "$1" type veth peer name "c-$1" netns outside; ip link set "$1" up; ip -n outside link set "c-$1" up; ip addr add "10.99.$2.1/24" dev "$1"
  for v in 10 20 90; do ip link add link "$1" name "$1.$v" type vlan id $v; ip link set "$1.$v" up; ip addr add "10.1$v.$2.1/24" dev "$1.$v"; done
}
# passes CABLE NUMBER MAC VLAN(0: none): yes or no
passes(){
  local d=c-$1 a=10.99.$2 r=no; n=$((n+1))
  ip -n outside link set "c-$1" address "$3"
  if [ "$4" != 0 ]; then d=t$n; a=10.1$4.$2; ip -n outside link add link "c-$1" name "$d" type vlan id "$4"; ip -n outside link set "$d" up; fi
  ip -n outside addr add "$a.2/24" dev "$d"; ip neigh flush all; ip -n outside neigh flush all
  ip netns exec outside ping -c1 -W.4 -q "$a.1" >/dev/null 2>&1 && r=yes
  ip -n outside addr del "$a.2/24" dev "$d"; [ "$4" = 0 ] || ip -n outside link del "$d"
  echo $r
}
