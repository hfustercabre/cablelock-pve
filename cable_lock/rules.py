"""The nftables rules: made from the settings, loaded, and read back from the kernel."""
import json
import os
import subprocess

from . import settings

TABLE = 'cable-lock'
CHAIN = 'cable-'    # before the cable's name: a name alone could be a word of nft's own language


def run(*command, stdin='', timeout=30, **how):
    """Without a stdin it gets an empty one, never the terminal: what is typed there is not for it."""
    return subprocess.run(command, input=stdin, capture_output=True, text=True, errors='replace', timeout=timeout, **how)


def there(port):
    return os.path.exists('/sys/class/net/' + port)


def linked(port):
    """Is something connected to it, and on?"""
    try:
        with open(f'/sys/class/net/{port}/carrier') as f:
            return f.read().strip() == '1'
    except OSError:     # no such port, or it's down
        return False


def text(s, only=None):
    """The rules for these settings, as nft reads them. only: just the cables on these ports.
    The first two lines replace the old rules in one go, without a gap."""
    out = [f'table netdev {TABLE}', f'delete table netdev {TABLE}', f'table netdev {TABLE} {{']
    who = settings.passes(s)
    for c, x in s['cable'].items():
        if only is not None and x['port'] not in only:
            continue
        macs, passes = sorted(d['mac'] for d in x['device'].values()), 'accept'
        if macs:    # noted in a rule of its own: whatever happens there, the frame passes
            passes = f'goto pass-{c}'
            out += ['  # which of its devices sent something in the last 5 minutes, for the key check',
                    f'  set passed-{c} {{', '    type ether_addr; size 65535; flags dynamic,timeout; timeout 5m;', '  }',
                    f'  chain pass-{c} {{', f'    ether saddr {{ {", ".join(macs)} }} update @passed-{c} {{ ether saddr }}', '    accept', '  }']
        out += ['  # who was dropped in the last hour, for the menu',
                f'  set untagged-{c} {{', '    type ether_addr; size 256; flags dynamic,timeout; timeout 1h;', '  }',
                f'  set tagged-{c} {{', '    typeof ether saddr . vlan id; size 256; flags dynamic,timeout; timeout 1h;', '  }',
                f'  chain {CHAIN}{c} {{',
                f'    type filter hook ingress device "{x["port"]}" priority -500; policy accept;']
        for v, macs in sorted(who[x['port']].items()):
            allowed = '' if macs is None else 'ether saddr { ' + ', '.join(sorted(macs)) + ' } '
            if v == 0:      # untagged has two forms: no tag, or one with only a priority in it. A second tag behind that one would be the real VLAN
                out.append(f'    ether type != {{ 8021q, 8021ad }} {allowed}{passes}')
                out.append(f'    vlan id 0 vlan type != {{ 8021q, 8021ad }} {allowed}{passes}')
            else:
                out.append(f'    vlan id {v} vlan type != {{ 8021q, 8021ad }} {allowed}{passes}')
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


def _noted(s, *kinds):
    """[(kind, port, value)] of these kinds of sets"""
    port = {c: x['port'] for c, x in s['cable'].items()}
    names = [(q['name'].partition('-'), q) for q in read()['set']]
    return [(kind, port[c], e['elem']['val'] if 'elem' in e else e) for (kind, _, c), q in names if kind in kinds and c in port for e in q.get('elem', [])]


def strangers(s):
    """{port: {(MAC, VLAN)}} dropped in the last hour"""
    r = {}
    for kind, port, v in _noted(s, 'untagged', 'tagged'):
        r.setdefault(port, set()).add((v, 0) if kind == 'untagged' else tuple(v['concat']))
    return r


def passed(s):
    """{(MAC, port)}: the devices of the locked cables that sent something in the last 5 minutes"""
    return {(mac, port) for _, port, mac in _noted(s, 'passed')}
