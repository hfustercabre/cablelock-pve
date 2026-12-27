"""What this machine's network looks like: its ports, and the devices seen on each. Only reads."""
import json
import os

from . import rules, settings

# The tests' pretend cables are of this kind; a real port has none
PRETEND = os.environ.get('CABLE_LOCK_PRETEND', '')


def ask(*command):
    r = rules.run(*command)
    if r.returncode:
        raise OSError(f'{command[0]}: ' + r.stderr.strip()[:300])
    return json.loads(r.stdout or '[]')


def links():
    return {l['ifname']: l for l in ask('ip', '-j', '-d', 'link', 'show')}


def kind(l):
    return l.get('linkinfo', {}).get('info_kind', '')


def _on(port, all_):
    """{interface: its VLAN, or None}: the port itself, and the VLAN interfaces made on it, such as nic1.10"""
    r = {port: None}
    for n, l in all_.items():
        if kind(l) == 'vlan' and l.get('link') == port:
            r[n] = l['linkinfo']['info_data']['id']
    return r


def _plain(all_):
    """the bridges that don't look at VLANs, so they don't remember them either"""
    return {n for n, l in all_.items() if kind(l) == 'bridge' and not l['linkinfo'].get('info_data', {}).get('vlan_filtering')}


def heard():
    """{port: {MAC: {VLAN: IP address or ''}}} of what is remembered now: some minutes for the bridges. VLAN 0 is untagged"""
    all_ = links()
    pvid = {b['ifname']: next((v['vlan'] for v in b.get('vlans', []) if 'PVID' in v.get('flags', [])), 1) for b in ask('bridge', '-j', 'vlan', 'show')}
    own = {l.get('address') for l in all_.values()}
    known = [n for n in ask('ip', '-j', 'neigh', 'show') if n.get('lladdr') and not set(n.get('state', [])) & {'FAILED', 'INCOMPLETE', 'NOARP'}]
    ip = {}
    for n in sorted(known, key=lambda n: ':' in n['dst']):     # an IPv4 address first
        ip.setdefault(n['lladdr'], n['dst'])
    # On those bridges only Proxmox's own VLAN interfaces, such as vmbr0.10, tell the VLAN of a device
    plain, behind = _plain(all_), {}
    for n in known:
        l = all_.get(n['dev'], {})
        if n['dev'] in plain:
            behind.setdefault((n['dev'], n['lladdr']), set()).add(0)
        elif kind(l) == 'vlan' and l.get('link') in plain:
            behind.setdefault((l['link'], n['lladdr']), set()).add(l['linkinfo']['info_data']['id'])
    where, r = {}, {}
    for port, l in all_.items():
        if port != 'lo' and kind(l) in ('', PRETEND):
            r[port] = {}
            for i, vlan in _on(port, all_).items():
                where[i] = port, vlan

    def add(i, mac, vlan):
        if i in where and mac not in own:
            port, tag = where[i]
            r[port].setdefault(mac, {})[tag if tag is not None else vlan] = ip.get(mac, '')

    for e in ask('bridge', '-j', 'fdb', 'show'):
        if e.get('state') != 'permanent' and 'self' not in e.get('flags', []):
            v = e.get('vlan')
            for tag in behind.get((e.get('master'), e['mac']), {0}) if v is None else {0 if v == pvid.get(e['ifname']) else v}:
                add(e['ifname'], e['mac'], tag)
    for n in known:         # a port without a bridge
        add(n['dev'], n['lladdr'], 0)
    return r


def ports():
    """{port: {'bridge', 'manage', 'cable', 'plain', 'why'}}. plain: the bridge that hides the VLANs of its devices, or ''. why: the reason it can't be locked, or ''. manage: Proxmox's own address is there"""
    all_ = links()
    addressed = {a['ifname'] for a in ask('ip', '-j', 'addr', 'show') if any(i.get('scope') == 'global' for i in a.get('addr_info', []))}
    for n in list(addressed):       # an address on vmbr0.10 is reached through vmbr0
        while n in all_ and kind(all_[n]) == 'vlan':
            n = all_[n].get('link')
            addressed.add(n)
    r = {}
    for port, l in all_.items():
        if port == 'lo' or kind(l) not in ('', PRETEND):
            continue
        on = _on(port, all_)
        masters = sorted({all_[i]['master'] for i in on if all_[i].get('master')})
        kinds = {kind(all_[m]) for m in masters if m in all_}
        why = 'in a bond: not supported' if 'bond' in kinds else 'in Open vSwitch: not supported' if 'openvswitch' in kinds or 'ovs-system' in masters else ''
        if not why and not settings.PORT.fullmatch(port):
            why = 'its name is not supported'
        r[port] = {'bridge': ', '.join(masters), 'manage': bool(addressed & {*on, *masters}), 'cable': 'LOWER_UP' in l.get('flags', []), 'plain': l['master'] if l.get('master') in _plain(all_) else '', 'why': why}
    return r


def seen(s):
    """{port: {MAC: {VLAN: IP address or ''}}}: what is heard, and who was dropped by the rules in the last hour"""
    r = heard()
    for port, who in rules.strangers(s).items():
        for mac, vlan in who:
            r.setdefault(port, {}).setdefault(mac, {}).setdefault(vlan, '')
    return r
