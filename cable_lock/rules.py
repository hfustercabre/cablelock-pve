"""The nftables rules: made from the settings, loaded, and read back from the kernel."""
import json
import os
import subprocess

from . import settings

TABLE = 'cable-lock'
CHAIN = 'cable-'    # before the cable's name: a name alone could be a word of nft's own language


def run(*command, stdin=None, timeout=30):
    return subprocess.run(command, input=stdin, capture_output=True, text=True, errors='replace', timeout=timeout)


def there(port):
    return os.path.exists('/sys/class/net/' + port)


def text(s, only=None):
    """The rules for these settings, as nft reads them. only: just the cables on these ports.
    The first two lines replace the old rules in one go, without a gap."""
    out = [f'table netdev {TABLE}', f'delete table netdev {TABLE}', f'table netdev {TABLE} {{']
    who = settings.passes(s)
    for c, x in s['cable'].items():
        if only is not None and x['port'] not in only:
            continue
        out += ['  # who was dropped in the last hour, for the menu',
                f'  set untagged-{c} {{', '    type ether_addr; size 256; flags dynamic,timeout; timeout 1h;', '  }',
                f'  set tagged-{c} {{', '    typeof ether saddr . vlan id; size 256; flags dynamic,timeout; timeout 1h;', '  }',
                f'  chain {CHAIN}{c} {{',
                f'    type filter hook ingress device "{x["port"]}" priority -500; policy accept;']
        for v, macs in sorted(who[x['port']].items()):
            allowed = '' if macs is None else 'ether saddr { ' + ', '.join(sorted(macs)) + ' } '
            if v == 0:      # untagged has two forms: no tag, or one with only a priority in it. A second tag behind that one would be the real VLAN
                out.append(f'    ether type != {{ 8021q, 8021ad }} {allowed}accept')
                out.append(f'    vlan id 0 vlan type != {{ 8021q, 8021ad }} {allowed}accept')
            else:
                out.append(f'    vlan id {v} vlan type != {{ 8021q, 8021ad }} {allowed}accept')
        out += [f'    ether type != 8021q update @untagged-{c} {{ ether saddr }}',
                f'    ether type 8021q update @tagged-{c} {{ ether saddr . vlan id }}',
                '    counter drop', '  }']
    return '\n'.join([*out, '}']) + '\n'


def load(s):
    """Puts the rules of these settings in the kernel. A port that is missing doesn't leave the others open.
    Newer kernels take the name of a missing port, and lock it when it appears; older ones refuse all the rules because of it."""
    r = run('nft', '-f', '-', stdin=text(s))
    if r.returncode:
        r = run('nft', '-f', '-', stdin=text(s, [x['port'] for x in s['cable'].values() if there(x['port'])]))
    if r.returncode:
        raise OSError('nft: ' + r.stderr.strip()[:300])


def unload():
    r = run('nft', '-f', '-', stdin=f'table netdev {TABLE}\ndelete table netdev {TABLE}\n')
    if r.returncode:
        raise OSError('nft: ' + r.stderr.strip()[:300])


def read():
    """Everything of our table that the kernel has, by kind: chains, rules and sets."""
    r = run('nft', '-j', 'list', 'ruleset', 'netdev')   # not only our table: without it, that would be an error like any other
    if r.returncode:
        raise OSError('nft: ' + r.stderr.strip()[:300])
    all_ = json.loads(r.stdout)['nftables']
    return {kind: [x[kind] for x in all_ if kind in x and x[kind]['table'] == TABLE] for kind in ('chain', 'rule', 'set')}


def dropped(s):
    """{cable: frames dropped since its rules were loaded, or None if its port is missing, or its rules are missing or don't end by dropping the rest}"""
    t = read()
    on = {(c['name'], c.get('dev')) for c in t['chain']}
    drops, last = {}, {}
    for q in t['rule']:
        if {'drop': None} in q['expr']:
            drops[q['chain']] = drops.get(q['chain'], 0) + sum(e['counter']['packets'] for e in q['expr'] if 'counter' in e)
        last[q['chain']] = [list(e) for e in q['expr']]
    r = {}
    for c, x in s['cable'].items():
        n = CHAIN + c
        r[c] = drops[n] if (n, x['port']) in on and last.get(n) == [['counter'], ['drop']] and there(x['port']) else None
    return r


def unhooked(s):
    """The cables whose port is there, but came after the rules: older kernels don't lock it by themselves. Nothing if none of our rules is loaded: that is on purpose, or needs an email."""
    r = run('nft', '-j', 'list', 'table', 'netdev', TABLE)
    if r.returncode:
        return []
    on = {(x['chain']['name'], x['chain'].get('dev')) for x in json.loads(r.stdout)['nftables'] if 'chain' in x}
    return [c for c, x in s['cable'].items() if there(x['port']) and (CHAIN + c, x['port']) not in on]


def strangers(s):
    """{port: {(MAC, VLAN)}} dropped in the last hour"""
    r = {}
    port = {c: x['port'] for c, x in s['cable'].items()}
    for q in read()['set']:
        kind, _, c = q['name'].partition('-')
        if c not in port:
            continue
        for e in q.get('elem', []):
            v = e['elem']['val'] if 'elem' in e else e
            r.setdefault(port[c], set()).add((v, 0) if kind == 'untagged' else tuple(v['concat']))
    return r
