"""The settings file: read, checked and written.

In memory it is what tomllib gives: {'cable': {NAME: {'port', 'open_vlans', 'device': {NAME: {...}}}}}, with every default filled in.
"""
import os
import re
import tomllib

ETC = os.environ.get('CABLE_LOCK_ETC', '/etc/cable-lock')
FILE = os.path.join(ETC, 'settings.toml')
CHECKS = ('ssh', 'certificate', 'unifi', 'none')
RESERVED = ('cable-lock', 'cable-lock-check')   # what the emails call the rules and the check itself
FIRST_LINE = '# Written by cable-lock. Comments added by hand are lost when its menu saves.'

NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,23}')
PORT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,14}')
MAC = re.compile(r'([0-9a-f]{2}:){5}[0-9a-f]{2}')
ADDRESS = re.compile(r'[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?:([0-9]{1,5})')


class Wrong(Exception):
    """The settings can't be used: the message says where and why."""


def name(x):
    if not isinstance(x, str) or not NAME.fullmatch(x):
        raise Wrong('a name has 1 to 24 letters, digits, - or _, and starts with a letter or digit')
    if x in RESERVED:
        raise Wrong(f'the name {x} is taken by the program')
    return x


def port(x):
    if not isinstance(x, str) or not PORT.fullmatch(x):
        raise Wrong('not the name of a port')
    return x


def mac(x):
    x = x.strip().lower().replace('-', ':') if isinstance(x, str) else ''
    if not MAC.fullmatch(x):
        raise Wrong('not a MAC address, such as 02:00:00:00:00:10')
    if int(x[:2], 16) & 1 or x == '00:00:00:00:00:00':
        raise Wrong('not the MAC address of one device')
    return x


def vlans(x):
    if not isinstance(x, list) or any(type(v) is not int or not 0 <= v <= 4094 for v in x):
        raise Wrong('a list of VLANs from 0 to 4094 is needed, such as [20]')
    return sorted(set(x))


def address(x):
    m = ADDRESS.fullmatch(x) if isinstance(x, str) else None
    if not m or not 1 <= int(m[2]) <= 65535:
        raise Wrong('an address with its port is needed, such as 192.0.2.20:22')
    return x


def check(x):
    if x not in CHECKS:
        raise Wrong('one of these is needed: ' + ', '.join(CHECKS))
    return x


def line(text, path, key=None):
    """'line 7: ' for a key of a section, or for the section itself. '' if the file is written in some other way."""
    at = None
    for n, l in enumerate(text.splitlines(), 1):
        l = l.strip()
        if l.startswith('['):
            here = [p.strip().strip('"\'') for p in l.split(']')[0].strip('[').split('.')]
            if at and key:
                break
            if here == path:
                at = n
        elif at and key and re.match(rf'["\']?{re.escape(key)}["\']?\s*=', l):
            return f'line {n}: '
        if at and not key:
            break
    return f'line {at}: ' if at else ''


def parse(text):
    """The settings in a text, checked and complete, or Wrong."""
    try:
        t = tomllib.loads(text)
    except tomllib.TOMLDecodeError as x:
        raise Wrong(str(x)) from None

    def wrong(why, path=(), key=None):
        where = '.'.join([*path, key] if key else path)
        where = re.sub(r'[^ -~]', '?', where)[:80]        # it comes from the file: nothing that could move the cursor
        return Wrong(line(text, list(path), key) + (where + ': ' if where else '') + str(why))

    def table(x, path):
        if not isinstance(x, dict):
            raise wrong('a section is needed', path)
        return x

    def fields(x, path, known):
        """each known key with its checked value; an unknown one is refused"""
        for k in x:
            if k not in known and k != 'device':
                raise wrong('unknown word', path, str(k))
        r = {}
        for k, (test, default) in known.items():
            try:
                if k in x:
                    r[k] = test(x[k])
                elif default is not None:
                    r[k] = default() if callable(default) else default
            except Wrong as e:
                raise wrong(e, path, k) from None
        return r

    for k in t:
        if k != 'cable':
            raise wrong('unknown word', (), str(k))
    s = {'cable': {}}
    ports, names = {}, set()
    for c, x in table(t.get('cable', {}), ('cable',)).items():
        here = ('cable', c)
        table(x, here)
        try:
            name(c)
        except Wrong as e:
            raise wrong(e, here) from None
        r = fields(x, here, {'port': (port, None), 'open_vlans': (vlans, list)})
        if 'port' not in r:
            raise wrong('its port is missing', here)
        if r['port'] in ports:
            raise wrong(f"{r['port']} is already the port of {ports[r['port']]}", here, 'port')
        ports[r['port']] = c
        r['device'] = {}
        macs = {}
        for d, y in table(x.get('device', {}), (*here, 'device')).items():
            there = (*here, 'device', d)
            table(y, there)
            if 'device' in y:
                raise wrong('unknown word', there, 'device')
            try:
                name(d)
            except Wrong as e:
                raise wrong(e, there) from None
            if d in names:
                raise wrong('another device has this name', there)
            names.add(d)
            v = fields(y, there, {'mac': (mac, None), 'vlans': (vlans, lambda: [0]), 'check': (check, 'none'),
                                  'address': (address, None), 'behind': (name, None)})
            if 'mac' not in v:
                raise wrong('its mac is missing', there)
            if v['mac'] in macs:
                raise wrong(f"{macs[v['mac']]} has the same MAC", there, 'mac')
            macs[v['mac']] = d
            if not v['vlans']:
                raise wrong('at least one VLAN is needed; 0 is untagged', there, 'vlans')
            if v['check'] != 'none' and 'address' not in v:
                raise wrong(f"check = \"{v['check']}\" needs an address", there)
            r['device'][d] = v
        for d, v in r['device'].items():
            there, seen, b = (*here, 'device', d), {d}, v.get('behind')
            while b:
                if b not in r['device']:
                    raise wrong(f'{b} is not a device of this cable', there, 'behind')
                if b in seen:
                    raise wrong('devices behind each other in a circle', there, 'behind')
                if r['device'][b]['check'] == 'none':
                    raise wrong(f'{b} has no key check, so nothing would warn', there, 'behind')
                seen.add(b)
                b = r['device'][b].get('behind')
        if not r['device'] and not r['open_vlans']:
            raise wrong('nobody could use this cable: a device or an open VLAN is needed', here)
        s['cable'][c] = r
    return s


def text(s):
    """The settings as a file. Every value was checked, so none needs escaping."""
    out = [FIRST_LINE]
    for c, x in s['cable'].items():
        out += ['', f'[cable.{c}]', f'port = "{x["port"]}"']
        if x['open_vlans']:
            out.append(f'open_vlans = {x["open_vlans"]}')
        for d, v in x['device'].items():
            out += ['', f'[cable.{c}.device.{d}]', f'mac = "{v["mac"]}"']
            if v['vlans'] != [0]:
                out.append(f'vlans = {v["vlans"]}')
            out += [f'{k} = "{v[k]}"' for k in ('check', 'address', 'behind') if v.get(k)]
    return '\n'.join(out) + '\n'


def devices(s):
    """{name: (its settings, its cable, the cable's port)}"""
    return {d: (v, c, x['port']) for c, x in s['cable'].items() for d, v in x['device'].items()}


def with_unifi(all_):
    """those of devices() that are checked through UniFi: {name: UniFi's address}"""
    return {n: d['address'] for n, (d, _, _) in all_.items() if d['check'] == 'unifi'}


def passes(s):
    """Who passes where, and nothing else: {port: {vlan: None for anyone, or the set of MACs}}. Equal means the same rules."""
    r = {}
    for x in s['cable'].values():
        p = r[x['port']] = {v: None for v in x['open_vlans']}
        for d in x['device'].values():
            for v in d['vlans']:
                if p.setdefault(v, set()) is not None:
                    p[v].add(d['mac'])
    return r


def vlan(v):
    return f'VLAN {v}' if v else 'untagged'


def same_devices(old, new):
    """{its new name: its old one} of the devices that only got another name: the same MAC on the same port"""
    before, r = {x['port']: x['device'] for x in old['cable'].values()}, {}
    for x in new['cable'].values():
        gone = {v['mac']: d for d, v in before.get(x['port'], {}).items() if d not in x['device']}
        r |= {d: gone[v['mac']] for d, v in x['device'].items() if v['mac'] in gone and d not in before[x['port']]}
    return r


def checked(v):
    return f"check {v['check']} at {v['address']}" if v['check'] != 'none' else 'MAC only'


def changes(old, new):
    """What is different, one line for each thing, as the user reads it before applying."""
    r = []
    for c, x in old['cable'].items():
        if x['port'] not in [y['port'] for y in new['cable'].values()]:
            r.append(f"{c}: unlock {x['port']}")
    before, renamed = {x['port']: (c, x) for c, x in old['cable'].items()}, same_devices(old, new)
    for c, x in new['cable'].items():
        o, y = before.get(x['port'], (None, {'open_vlans': [], 'device': {}}))
        if o is None:
            r.append(f"{c}: lock {x['port']}")
        elif o != c:
            r.append(f'{o}: rename to {c}')
        r += [f'{c}: anyone on {vlan(v)}' for v in x['open_vlans'] if v not in y['open_vlans']]
        r += [f'{c}: {vlan(v)} only for its devices' for v in y['open_vlans'] if v not in x['open_vlans']]
        gone = {d: v for d, v in y['device'].items() if d not in x['device']}
        for d, v in x['device'].items():
            was = y['device'].get(d)
            if was is None:
                same = renamed.get(d)
                if same:
                    was = gone.pop(same)
                    r.append(f'{c}: rename {same} to {d}')
                else:
                    r.append(f"{c}: add {d}, {v['mac']}, " + ', '.join([*map(vlan, v['vlans']), checked(v), *(f'behind {b}' for b in [v.get('behind')] if b)]))
                    continue
            if was['mac'] != v['mac']:
                r.append(f"{d}: MAC {was['mac']} to {v['mac']}")
            if was['vlans'] != v['vlans']:
                r.append(f'{d}: ' + ', '.join(map(vlan, v['vlans'])))
            if (was['check'], was.get('address')) != (v['check'], v.get('address')):
                r.append(f'{d}: {checked(v)}')
            if was.get('behind') != v.get('behind'):
                r.append(f'{d}: ' + (f"behind {v['behind']}" if v.get('behind') else 'behind no other device'))
        r += [f"{c}: remove {d}, {v['mac']}" for d, v in gone.items()]
    return r
