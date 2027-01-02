"""The menu and the guided setup."""
import concurrent.futures
import copy
import re
import sys
import threading
import time

from . import change, keys, network, rules, screen, settings
from .screen import BACK, NEXT, TICK, Row

FAIL = (*keys.FAIL, change.Refused, settings.Wrong)
STEPS = ('Ports', 'Devices', 'VLANs', 'Keys', 'Test email', 'Summary')
PORTS = {'ssh': (22,), 'certificate': (443, 8006, 8007)}       # where a key is looked for


def tags(v):
    return ', '.join('untagged' if x == 0 else str(x) for x in v) if 0 in v else 'VLAN ' + ', '.join(map(str, v))


def numbers(text):
    try:
        v = settings.vlans([int(x) for x in text.replace(',', ' ').split()])
    except ValueError:
        v = []
    if not v:
        raise settings.Wrong('Numbers from 0 to 4094, such as 20 or 0, 20')
    return v


KEPT = 'Your changes are still here, not applied.'
GONE = 'The other changes that you had here are gone.'


class Restart(Exception):
    """Other settings are in use than this question began with: back to the menu, which shows them."""


class Watch(threading.Thread):
    """How the cables and the devices are, asked apart so that the menu never waits for them."""
    def __init__(self):
        super().__init__(daemon=True)
        self.dropped, self.devices, self.ports, self.error, self.again = None, None, {}, '', threading.Event()

    def run(self):
        asked, wanted = 0, False
        while True:
            wanted |= self.again.is_set()
            self.again.clear()
            try:
                self.ports = network.ports()        # first: they are there too when the saved settings can't be read
                s = change.confirmed()
                self.dropped, self.error = keys.locked(s) if not change.is_off() else ({}, '')
                if wanted or time.monotonic() - asked > 60:
                    self.devices = keys.look(s) if not change.is_off() else {}
                    asked, wanted = time.monotonic(), False
            except FAIL as x:
                self.dropped, self.error = None, keys.short(x)
            self.again.wait(2)


class Menu:
    def __init__(self, ui):
        self.ui = ui
        self.watch = Watch()
        self.watch.start()
        self.fresh()
        ui.state = self.state

    def fresh(self):
        """what is in use, and no changes"""
        self.seen_in_use = change.in_use()
        self.base = change.confirmed_or_none()
        self.s = copy.deepcopy(self.base)
        self.refused_api = False            # UniFi didn't accept the saved API key
        self.keys, self.api = {}, ''        # new keys, by device, and a new UniFi API key: saved together with the settings
        self.trusted = set()                # {(address, certificate)} of UniFi, trusted here and not saved yet
        self.watch.devices = self.watch.dropped = None
        self.watch.again.set()

    # What the screen says

    def is_new(self, name):
        """Is there a key for this device that isn't the saved one?"""
        return name in self.keys and self.keys[name] != keys.saved(name)

    def changes(self):
        r = settings.changes(self.base, self.s)
        r += [f'{n}: new key' if self.keys[n] else f'{n}: no saved key' for n in self.new_keys() if n in settings.devices(self.base) and self.is_new(n)]
        return r + ['A new UniFi API key'] * bool(self.new_api())

    def new_api(self):
        """the new UniFi API key, if a device needs it"""
        return self.api if settings.with_unifi(settings.devices(self.s)) else ''

    def state(self):
        p = change.pending()
        if p:
            return 'loading the rules' if p.get('loading') else 'waiting for your yes', 'yellow'
        n = len(self.changes())
        more = f'{n} change{"s" * (n > 1)} not applied   ' if n else ''
        if change.is_off():
            return more + '○ off', 'red'
        if not self.base['cable']:
            return more + '○ nothing locked', 'yellow'
        if self.watch.error and not self.watch.dropped:
            return more + '● ' + self.watch.error[:40], 'red'
        if self.watch.dropped is None:
            return more + '…', 'dim'
        off = [c for c, x in self.watch.dropped.items() if x is None]
        return (more + '● off: ' + ', '.join(off), 'red') if off else (more + '● all cables on', 'yellow' if more else 'green')

    def why(self, name, d):
        """how a device is, and its colour"""
        if d['check'] == 'none':
            return 'MAC only', ''
        if self.is_new(name) or settings.devices(self.base).get(name, (None,))[0] != d:
            return 'not applied', 'yellow'
        r = self.watch.devices
        if r is None:
            return 'asking…', 'dim'
        if name not in r:
            return 'not checked', 'yellow'
        return keys.say(r[name]).split(' (')[0], 'dim' if r[name] is None else 'red' if r[name] else 'green'

    def mark(self, c):
        x = self.s['cable'][c]
        if self.base['cable'].get(c, {}).get('port') != x['port']:
            return 'new', 'yellow'
        if change.is_off():
            return '○', 'red'
        if c not in (self.watch.dropped or {}):      # not asked yet
            return '…', 'dim'
        if self.watch.dropped[c] is None:
            return '● off', 'red'
        return ('● key', 'red') if any(self.why(n, d)[1] == 'red' for n, d in x['device'].items()) else ('●', 'green')

    def items(self):
        """the left column of the menu"""
        used = {x['port'] for x in self.s['cable'].values()}
        r = [(('Cables', '', 'bold'), None)]
        r += [((c, *self.mark(c)), ('cable', c)) for c in self.s['cable']]
        r += [((p, '○', '') if not x['why'] else (p, '', 'dim'), ('port', p)) for p, x in sorted(self.watch.ports.items()) if p not in used]
        n = len(self.changes())
        r += [(('', '', ''), None)] + [((f'Apply {n} change{"s" * (n > 1)}', '', 'yellow'), ('apply', ''))] * bool(n)
        r += [(('Test email', '', ''), ('mail', '')), (('Turn on' if change.is_off() else 'Turn off', '', ''), ('switch', ''))]
        return r

    def right(self, item):
        """the right column for a line of the left one"""
        what, x = item
        if what == 'cable':
            return self.cable_rows(x)
        if what == 'port':
            return self.port_rows(x)
        return {'apply': [Row(l) for l in self.changes()], 'mail': [Row('Sends an email to root, through the notifications of Proxmox.')],
                'switch': [Row('Locks the cables again, with the countdown.' if change.is_off() else 'Unlocks every cable, also after a restart, and checks nothing.')]}[what]

    def cable_rows(self, c):
        x = self.s['cable'][c]
        mark, colour = self.mark(c)
        n = (self.watch.dropped or {}).get(c)
        r = [Row(f"{c}   {x['port']}   " + {'●': 'on', '● key': 'on', '○': 'off', '● off': 'off: its rules are missing' if rules.there(x['port']) else 'off: its port is missing', 'new': 'not applied yet'}.get(mark, '')
                 + (f'   {n} dropped' if n is not None and mark != 'new' else ''), colour=colour if colour != 'dim' else ''), Row(), Row('Devices', colour='bold')]
        for m, d in x['device'].items():
            text, colour = self.why(m, d)
            r.append(Row(f"{m:<20} {tags(d['vlans'])[:14]:<14} {text}", ('device', m), colour))
        r += [Row('none')] * (not x['device']) + [Row('Add a device', ('add', ''))]
        r += [Row(), Row('Open to anyone', colour='bold'), Row(tags(x['open_vlans']) if x['open_vlans'] else 'nothing', ('vlans', ''))]
        return r + [Row(), Row('Rename', ('rename', '')), Row('Unlock this cable', ('unlock', ''))]

    def about(self, p):
        x = self.watch.ports.get(p, {})
        return ', '.join([x.get('bridge') or 'no bridge', 'cable connected' if x.get('cable') else 'no cable'])

    def port_rows(self, p):
        x = self.watch.ports.get(p, {'why': 'gone'})
        if x['why']:
            return [Row(f'{p}   {x["why"]}')]
        return [Row(f'{p}   not locked: any device works on it', colour='bold'), Row(self.about(p)), *self.yours(p), Row(), Row('Lock it', ('lock', ''))]

    def no_vlans(self, p):
        b = self.watch.ports.get(p, {}).get('plain')
        return [Row(f"{b} doesn't keep VLANs, so a device that uses one shows as untagged here: type that one, with its VLAN.", colour='yellow')] * bool(b)

    def yours(self, p):
        return [Row('You manage Proxmox through this one.', colour='yellow')] * bool(self.watch.ports.get(p, {}).get('manage'))

    # Changing the settings in memory

    def set(self, do):
        """Makes a change, if the settings are still right with it. If not, says why and leaves them as they were."""
        new = copy.deepcopy(self.s)
        try:
            do(new)
            self.s = settings.parse(settings.text(new))
            return True
        except settings.Wrong as x:
            self.ui.say('It can\'t be done:', re.sub(r'^(line \d+: )?(cable\S*: )?', '', str(x)), colour='red')
            return False

    def free_name(self, own=''):
        def test(x):
            settings.name(x)
            if x != own and x in settings.devices(self.s):
                raise settings.Wrong('Another device has this name')
            return x
        return test

    def free_cable(self, own=''):
        def test(x):
            settings.name(x)
            if x != own and x in self.s['cable']:
                raise settings.Wrong('Another cable has this name')
            return x
        return test

    # The countdown and applying

    def countdown(self):
        """The new rules are in use: does everything still work? Nothing but y or n is an answer."""
        def rows():
            p = change.pending()
            t = change.left(p['until']) if p else 0
            until[0] = p['until'] if p else until[0]
            if p and p.get('loading'):
                return [Row('The new rules are loading.', colour='bold'), Row(), Row('If this stays here, they never loaded, and there is nothing to keep.'), Row(), Row('  n - undo the change now'), Row(),
                        Row(f'Undoing in {t // 60}:{t % 60:02}', colour='yellow')]
            return [Row('The new rules are in use.', colour='bold'), Row(), Row('Does everything still work?'), Row(), Row('  y - yes, keep them'), Row('  n - no, undo them now'), Row(),
                    Row(f'Undoing in {t // 60}:{t % 60:02}', colour='yellow'), Row(), Row(f'Without an answer, or if this window closes, {back}.')]
        until = [0]
        before, back = change.in_use(), 'it is off again' if change.is_off() else 'nothing stays locked' if change.damaged() else 'the earlier rules come back'
        while True:
            self.ui.forget_typed()      # a y from before would keep rules that nobody tried
            loading = (change.pending() or {}).get('loading')       # nobody can have tried them yet, so there is no yes
            k, _ = self.ui.pick(rows, 'n - no' if loading else 'y - yes   n - no', also=('n',) if loading else ('y', 'n'), cancel=False,
                                tick=lambda was=loading: None if (p := change.pending()) and p.get('loading') == was else True)
            if k == 'y':
                self.ui.busy('Saving…')
                if change.confirm(until[0]):
                    if self.adopt():
                        self.ui.say('Saved.', GONE)
                    return True
            elif k == 'n':
                self.ui.busy('Undoing…')
                r = change.undo(until[0])
                if r:
                    self.watch.again.set()
                    self.ui.say(f'Undone: {r}.', *[KEPT] * bool(self.changes()))
                    return False
            if k in ('y', 'n', TICK) and not change.pending():       # it was answered elsewhere, or the time is over. If another change waits by now, the question is about that one
                if change.confirmed_since(before):
                    self.ui.say('It was confirmed in another window.', *[GONE] * self.adopt())
                    return True
                self.watch.again.set()
                self.ui.say(('No answer in time: ' if time.monotonic() >= until[0] else 'It was undone elsewhere: ') + f'{change.after_undo()}.', *[KEPT] * bool(self.changes()))
                return False

    def new_keys(self):
        """the new keys that are saved with the settings: a device may be gone, or have no key check any more"""
        named = settings.devices(self.s)
        return {n: k for n, k in self.keys.items() if n in named and named[n][0]['check'] != 'none'}

    def same_settings(self):
        """Was cable-lock only turned on or off since this window looked, or not even that? Then its changes stay."""
        now = change.in_use()
        if now[0] != self.seen_in_use[0]:
            return False
        if now != self.seen_in_use:
            self.seen_in_use = now
            self.watch.devices = self.watch.dropped = None
            self.watch.again.set()
        return True

    def adopt(self):
        """After a change was confirmed, here or elsewhere: shows what is in use now. True if changes of this window are lost by that."""
        if self.same_settings():
            return False
        had, s, new, api = self.changes(), self.s, self.new_keys(), self.new_api()
        self.fresh()
        return bool(had) and (s != self.base or any(keys.saved(n) != k for n, k in new.items()) or api not in ('', keys.api_key()))

    def moved(self):
        """If the settings were changed in another window, this one starts again from those."""
        if self.same_settings():
            return
        self.fresh()
        self.ui.say('The settings were changed in another window.', 'They are shown as they are now, without the changes that you had here.', colour='yellow')
        raise Restart

    def apply(self):
        """The changes in a list, then the rules with their countdown. True if they are in use and saved."""
        self.moved()
        lines = self.changes()
        if not lines:
            return True
        moves = settings.passes(self.s) != settings.passes(self.base) and not change.is_off()
        gone = [x['port'] for x in self.s['cable'].values() if not rules.there(x['port'])]
        rows = [*[Row('The saved copy of the settings is damaged: without your yes, nothing stays locked.', colour='red'), Row()] * (moves and change.damaged()), Row('These changes will be applied:', colour='bold'), Row(), *(Row('  ' + l) for l in lines), Row(), *(Row(f"{p} isn't there now.", colour='yellow') for p in gone),
                *(Row(f'{n} keeps the key saved before. To save another: Accept the key that it shows now.', colour='yellow') for n in keys.outdated(self.base, self.s) if n not in self.keys),
                Row(f'They are undone in {change.how_long()} unless you confirm them.' if moves else 'cable-lock is off: they are saved for when you turn it on.' if change.is_off() else 'No rule changes: they are saved at once.'),
                Row(), Row('Apply', 'yes')]
        k, _ = self.ui.pick(rows)
        if k != NEXT:
            return False
        self.ui.busy('Applying…')
        try:
            waits = change.apply(settings.text(self.s), keys={n: k and k + '\n' for n, k in self.new_keys().items()}, api_key=self.new_api(), base=self.seen_in_use)
        except change.Changed:
            self.moved()
            return self.apply()         # only turned on or off meanwhile: the list again, with what happens now
        except change.NotLoaded as x:
            self.fresh()
            self.ui.say('It didn\'t work:', str(x), colour='red')
            raise Restart from None
        except FAIL as x:
            self.ui.say('It was not applied:', str(x), colour='red')
            return False
        if waits is not None:
            return self.countdown()
        self.fresh()
        return True

    # Devices

    def seen(self, port):
        self.ui.busy(f'Looking at who is on {port}…')
        try:
            return network.seen(self.base).get(port, {})
        except FAIL as x:
            self.ui.say("Can't see the devices:", keys.short(x), colour='red')
            return {}

    def type_device(self, vlans=(0,)):
        """(MAC, {VLAN: ''}, True) typed by the user, or None. vlans: what is offered"""
        mac = self.ui.ask(['The MAC address is on the device\'s label or in its network settings.'], 'MAC', test=settings.mac)
        v = mac and self.ui.ask(['On which VLAN? 0 is untagged. Several: 0, 20'], 'VLAN', ', '.join(map(str, vlans)), numbers)
        return (mac, dict.fromkeys(v, ''), True) if v else None

    def one_device(self, port, title, vlans=(0,)):
        """one device that isn't on this cable yet, from those seen or typed: (MAC, {VLAN: IP}, was it typed), or None"""
        used = {d['mac'] for x in self.s['cable'].values() if x['port'] == port for d in x['device'].values()}
        found = {m: v for m, v in self.seen(port).items() if m not in used}
        rows = [Row(title, colour='bold'), Row('Seen on this cable, also if it was blocked in the last hour:'), *self.no_vlans(port), Row(), *(Row(self.line(m, v), m) for m, v in found.items()), Row('Type its MAC', 'type'), Row('Look again', 'again')]
        k, x = self.ui.pick(rows)
        if k != NEXT:
            return None
        return self.type_device(vlans) if x == 'type' else self.one_device(port, title, vlans) if x == 'again' else (x, found[x], False)

    @staticmethod
    def line(mac, v):
        return f"{mac}  {next((i for i in v.values() if i), ''):<15}  {tags(sorted(v))}"

    def key_check(self, name, mac, ip='', now=None):
        """How to check the key of a device: (check, address, key), or None to go back. now: what it has already."""
        head = [Row(f'How can {name} show that it is itself?', colour='bold'), Row(f'{mac}  {ip}'), Row()]
        host = ip or (now or {}).get('address', '').rsplit(':', 1)[0] * ((now or {}).get('check') != 'unifi')
        host *= host.count(':') < 2         # an IPv6 address can't be asked
        found = self.answers(host) if host else []
        while True:
            rows = head + [Row(('SSH key' if how == 'ssh' else 'Certificate') + f' at {a}', (how, a, k)) for how, a, k in found if k]
            rows += [Row(f'SSH at {a}: {keys.Unproven()}', colour='yellow') for _, a, k in found if not k]
            rows += [Row('Nothing answered at ' + host)] * bool(host and not found) + [Row("Only its IPv6 address is known, which can't be asked.")] * (not host and ':' in ip)
            rows += [Row('Ask at another address', 'ask'), Row('UniFi says if it is online (only for UniFi devices)', 'unifi'), Row('No key: only its MAC is checked', 'none'), Row(),
                     Row('An email warns when the key is another one. With only the MAC, a copy of it is not noticed.')]
            p, x = self.ui.pick(rows)
            if p != NEXT:
                return None
            if x == 'none':
                return 'none', '', ''
            if x == 'ask':
                a = self.ui.ask(['Its address, with a port if it isn\'t the usual one, such as 192.0.2.20 or 192.0.2.20:2222.'], 'Address', host, lambda t: settings.address(t if ':' in t else t + ':1') and t)
                if a:
                    host, found = a, self.answers(a)
                continue
            r = self.unifi(name, mac) if x == 'unifi' else x if self.trust(name, *x) else None
            if r:
                return r

    def answers(self, host):
        """[(check, address, key)] of what answers there with a key that it really has. '' for an SSH key that it can't prove"""
        self.ui.busy(f'Asking {host} for a key…')
        ask = [(how, host if ':' in host else f'{host}:{p}') for how, ports in PORTS.items() for p in (ports if ':' not in host else (0,))]

        def one(how, a):
            try:
                return how, a, keys.proven(how, a)
            except keys.Unproven:
                return how, a, ''
            except keys.FAIL:
                return None
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            return [r for r in pool.map(lambda x: one(*x), ask) if r]

    def unifi(self, name, mac):
        """the same, through UniFi. The API key goes only to a certificate that the user trusts, now or before"""
        known = settings.with_unifi(settings.devices(self.s))
        a = self.ui.ask(['The address of UniFi, not of the device, with its port: 443 on a UniFi console, 11443 on UniFi OS Server.'], 'Address', next(iter(known.values()), ''), settings.address)
        if not a:
            return None
        self.ui.busy('Asking UniFi…')
        try:
            k = keys.show('unifi', a)
        except keys.FAIL as x:
            self.ui.say('It didn\'t work:', keys.short(x), colour='red')
            return None
        if (a, k) not in self.trusted and (a, k) not in {(b, self.keys.get(n) or keys.saved(n)) for n, b in known.items()}:
            if not self.trust(name, 'unifi', a, k):
                return None
            self.trusted.add((a, k))
        while True:
            api = self.api or ('' if self.refused_api else keys.api_key())
            if not api:
                api = self.ui.ask(['An API key of UniFi. You make it in UniFi, in Integrations. It is saved on this machine, for root only.'], 'API key', secret=True, test=self.some)
                self.api = api or ''
            if not api:
                return None
            self.ui.busy('Asking UniFi…')
            why = keys.by_unifi(a, k, mac, api)
            if not why:
                return 'unifi', a, k
            self.ui.say('It didn\'t work:', why, *["UniFi doesn't accept this API key."] * keys.api_refused(why), colour='red')
            if not keys.api_refused(why):
                return None
            self.api, self.refused_api = '', True       # so it asks for another one

    @staticmethod
    def some(x):
        if not x or not x.isprintable() or ' ' in x:
            raise ValueError('Paste the whole key')
        return x

    def trust(self, name, how, address, key):
        f, unifi = keys.fingerprint(how, key), how == 'unifi'
        rows = [Row(f"{'UniFi' if unifi else name} shows its {'SSH key' if how == 'ssh' else 'certificate'}:", colour='bold'), Row(), *(Row('  ' + f[i:i + 50]) for i in range(0, len(f), 50)), Row(),
                Row(f"If you can, compare it with the one {'that your browser shows for UniFi' if unifi else 'on the device'}. From now on, another one gives an email."), *[Row('Only this one gets the API key.')] * unifi,
                *[Row('If the device renews its certificate by itself, each renewal gives one too.')] * (how == 'certificate'), Row(), Row('Trust it', 'yes')]
        self.ui.forget_typed()      # an Enter from before would trust it unseen
        return self.ui.pick(rows)[0] == NEXT

    def put_check(self, s, name, r):
        d = settings.devices(s)[name][0]
        d['check'] = r[0]
        d.pop('address', None)
        if r[1]:
            d['address'] = r[1]
        if r[0] == 'none':          # nothing would warn about the ones behind it
            for x in s['cable'].values():
                for v in x['device'].values():
                    if v.get('behind') == name:
                        del v['behind']

    def add(self, c):
        x = self.s['cable'][c]
        found = self.one_device(x['port'], f'Which device may use {c}?')
        name = found and self.ui.ask([self.line(*found[:2])], 'Name', self.suggest(), self.free_name())
        r = name and self.key_check(name, found[0], next((i for i in found[1].values() if i), ''))
        if not r:
            return

        def do(s):
            s['cable'][c]['device'][name] = {'mac': found[0], 'vlans': sorted(found[1]), 'check': 'none'}
            self.put_check(s, name, r)
        if self.set(do) and r[2]:
            self.keys[name] = r[2]

    def suggest(self, taken=()):
        used = {*settings.devices(self.s), *taken}
        return next(f'device-{i}' for i in range(1, 9999) if f'device-{i}' not in used)

    def device(self, c, name):
        """the screen of one device"""
        at = None
        while True:
            d = self.s['cable'][c]['device'][name]
            text, colour = self.why(name, d)
            others = [n for n, x in self.s['cable'][c]['device'].items() if n != name and x['check'] != 'none']     # look() warns only about those
            rows = [Row(name, colour='bold'), Row(f"MAC      {d['mac']}"), Row('Network  ' + tags(d['vlans'])), *(Row('Behind   ' + b) for b in [d.get('behind')] if b),
                    Row('Key      ' + text + ('' if d['check'] == 'none' else f", {d['check']} at {d['address']}"), colour=colour if colour != 'dim' else ''), Row(),
                    Row('Replace it: another device in its place', 'replace'), *[Row('Accept the key that it shows now', 'learn')] * (d['check'] != 'none'), Row('Change how it is checked', 'check'),
                    Row('Change its VLANs', 'vlans'), *[Row('Behind which device', 'behind')] * bool(others), Row('Rename', 'rename'), Row('Remove', 'remove')]
            k, at = self.ui.pick(rows, start=at)
            if k == BACK:
                return
            if at == 'replace':
                found = self.one_device(self.s['cable'][c]['port'], f'Which device takes the place of {name}?', d['vlans'])
                r = found and self.key_check(name, found[0], next((i for i in found[1].values() if i), ''))
                if r:
                    def do(s, found=found, r=r, d=d):
                        s['cable'][c]['device'][name].update(mac=found[0], vlans=sorted({*found[1], *(() if found[2] else d['vlans'])}))
                        self.put_check(s, name, r)
                    self.new_check(name, do, r)
            elif at == 'check':
                r = self.key_check(name, d['mac'], now=d)
                if r:
                    self.new_check(name, lambda s, r=r: self.put_check(s, name, r), r)
            elif at == 'learn':
                self.ui.busy(f"Asking {d['address']}…")
                try:
                    key = keys.proven(d['check'], d['address'])
                except FAIL as x:
                    self.ui.say('No key:', keys.short(x), colour='red')
                    continue
                if key == (self.keys.get(name) or keys.saved(name)):
                    self.ui.say('It is the key that was saved already.')
                elif self.trust(name, d['check'], d['address'], key):
                    self.keys[name] = key
            elif at == 'vlans':
                v = self.ui.ask(['0 is untagged. Several: 0, 20'], 'VLAN', ', '.join(map(str, d['vlans'])), numbers)
                if v:
                    self.set(lambda s, v=v: s['cable'][c]['device'][name].update(vlans=v))
            elif at == 'behind':
                k, b = self.ui.pick([Row(f'{name} reaches this cable only through:', colour='bold'), Row('If that one is missing and this one is there, an email warns. Only devices with a key check are here.'), Row(), Row('no other device', ''), *(Row(o, o) for o in others)], start=d.get('behind', ''))
                if k == NEXT:
                    self.set(lambda s, b=b: s['cable'][c]['device'][name].update(behind=b))
            elif at == 'rename':
                new = self.ui.ask([f'Now: {name}'], 'Name', name, self.free_name(name))
                if new and new != name:
                    key = self.keys.pop(name) if name in self.keys else keys.saved(name) if d['check'] != 'none' else ''

                    def do(s, new=new):
                        x = s['cable'][c]
                        x['device'] = {new if n == name else n: v for n, v in x['device'].items()}
                        for v in x['device'].values():
                            if v.get('behind') == name:
                                v['behind'] = new
                    if self.set(do):
                        name = new
                    if key or keys.saved(name):     # an empty one over that of a removed device with the same name
                        self.keys[name] = key
            elif at == 'remove' and self.ui.yes(f'Remove {name}? It will be blocked on this cable.'):
                def do(s):
                    x = s['cable'][c]['device']
                    del x[name]
                    for v in x.values():
                        if v.get('behind') == name:
                            del v['behind']
                if self.set(do):
                    self.keys.pop(name, None)
                    return

    def new_check(self, name, do, r):
        if self.set(do):
            self.keys.pop(name, None)
            if r[2]:
                self.keys[name] = r[2]

    # Cables

    @staticmethod
    def vlan_rows(vlans, open_, devices):
        """each VLAN of a cable and who may use it. devices: {name: its VLANs}"""
        def who(v):
            names = [n for n, x in devices.items() if v in x]
            return 'anyone' if v in open_ else 'only ' + ', '.join(names) if names else 'nobody'
        return [Row(f"{'untagged' if v == 0 else f'VLAN {v}':<10} {who(v)}", v, space=True) for v in vlans]

    def vlans(self, port, open_, devices, also=(), done='Continue'):
        """Changes open_, a set. True to go on, False for back. done: the line that goes on"""
        extra, at = set(also), None
        while True:
            all_ = sorted({*extra, *open_, *(v for x in devices.values() for v in x)})
            rows = [Row(f'Who may use each VLAN of {port}?', colour='bold'), Row('Anyone: for a Wi-Fi or a guest network. If not, only its devices.'), Row(), *self.vlan_rows(all_, open_, devices), Row('Another VLAN', 'more'), Row(), Row(done, 'go')]
            k, at = self.ui.pick(rows, start=at)
            if k == BACK or at == 'go':
                return k == NEXT
            if at == 'more':
                v = self.ui.ask(['Which VLAN may anyone use? 0 is untagged.'], 'VLAN', test=numbers)
                extra.update(v or ())
                open_.update(v or ())
                at = v[0] if v else at
            else:
                open_ ^= {at}
                extra.add(at)

    def cable(self, c):
        """the right column of a locked cable"""
        at = None
        while c in self.s['cable']:
            self.ui.left = [a for a, _ in self.items()]     # with "Apply" as soon as there is something to apply
            k, at = self.ui.pick(lambda: self.cable_rows(c), '↑↓ - move   Enter - choose   ← - back', at, ('left',), lambda: change.pending() and True)
            if k != NEXT:
                return
            what, x = at
            if what == 'device':
                self.device(c, x)
            elif what == 'add':
                self.add(c)
            elif what == 'vlans':
                here = self.s['cable'][c]
                open_ = set(here['open_vlans'])
                seen = {v for x in self.seen(here['port']).values() for v in x}
                self.vlans(here['port'], open_, {n: d['vlans'] for n, d in here['device'].items()}, seen, 'Done')
                self.set(lambda s: s['cable'][c].update(open_vlans=sorted(open_)))
            elif what == 'rename':
                new = self.ui.ask([f'Now: {c}'], 'Name', c, self.free_cable(c))
                if new and new != c and self.set(lambda s: s.update(cable={new if n == c else n: v for n, v in s['cable'].items()})):
                    c = new
            elif what == 'unlock' and self.ui.yes(f'Unlock {c}? Any device will work on it.'):
                self.set(lambda s: s['cable'].pop(c))
                return

    # The guided setup: each step gives True to go on, False to go back

    def ask_ports(self, chosen):
        at = None
        try:
            heard = network.heard()
        except FAIL:
            heard = {}

        def rows():
            ports = dict(sorted((self.watch.ports or network.ports()).items()))
            chosen[:] = [p for p in chosen if p in ports and not ports[p]['why']]
            r = [Row('Which ports do you want to lock?', colour='bold'), Row('Only the devices that you choose will work on them.'), Row('To find a port, unplug its cable, but not your own.'), Row()]
            for p, x in ports.items():
                n = len(heard.get(p, {}))
                if x['why']:
                    r.append(Row(f'    {p:<15} {x["why"]}', colour='dim'))
                else:
                    r.append(Row(f"[{'x' if p in chosen else ' '}] {p:<15} {x['bridge'][:10]:<10} " + (f'{n} device{"s" * (n != 1)}' if x['cable'] else 'no cable'), p, space=True))
                    if x['manage']:
                        r.append(Row('    you manage Proxmox through this one', colour='yellow'))
            n = len(chosen)
            return r + [Row(), Row(f'Continue with {n} port{"s" * (n > 1)}', 'go') if n else Row('Choose at least one port to continue.', colour='dim')]
        while True:
            k, at = self.ui.pick(rows, '↑↓ - move   Enter - choose', start=at)
            if k == BACK or at == 'go':
                return k == NEXT
            if at in chosen:
                chosen.remove(at)
                self.drafts.pop(at, None)       # its names are free again
            elif at:
                chosen.append(at)

    def ask_name(self, d):
        def test(x):
            if x in [o['name'] for o in self.drafts.values() if o is not d]:
                raise settings.Wrong('Another cable has this name')
            return self.free_cable()(x)
        n = self.ui.ask([f"{d['port']}: {self.about(d['port'])}", 'A name for this cable, such as switch or nas.'], 'Name', d['name'] or (d['port'] if settings.NAME.fullmatch(d['port']) else ''), test)
        d['name'] = n or d['name']
        return bool(n)

    def ask_devices(self, d):
        found, at, hint = self.seen(d['port']), None, self.no_vlans(d['port'])
        while True:
            for m, x in d['devices'].items():       # what was seen of it since it was chosen counts too
                if m in found and not x['typed']:
                    x['seen'] = {**x['seen'], **{v: i or x['seen'].get(v, '') for v, i in found[m].items()}}
            all_, n = {**found, **{m: x['seen'] for m, x in d['devices'].items()}}, len(d['devices'])
            rows = [Row(f"Which devices belong on {d['name']}?", colour='bold'), Row("A device that is off now isn't in this list, and will be blocked. The switch or access point at the other end counts too."), *hint, Row(),
                    *(Row(f"[{'x' if m in d['devices'] else ' '}] {self.line(m, v)}", m, space=True) for m, v in all_.items()), Row('Add one by its MAC', 'type'), Row('Look again', 'again'), Row(),
                    Row(f'Continue with {n} device{"s" * (n > 1)}' if n else 'Continue without a device', 'go')]
            k, at = self.ui.pick(rows, start=at)
            if k == BACK:
                return False
            if at == 'go':
                if self.name_devices(d):
                    return True
            elif at == 'again':
                found = self.seen(d['port'])
            elif at == 'type':
                x = self.type_device()
                if x:
                    d['devices'].setdefault(x[0], {'name': ''}).update(seen=x[1], typed=True)
                    at = x[0]
            elif d['devices'].pop(at, None) is None:
                d['devices'][at] = {'seen': all_[at], 'name': '', 'typed': False}

    def name_devices(self, d):
        for m, x in d['devices'].items():
            taken = [y['name'] for o in self.drafts.values() for y in o['devices'].values() if y is not x]

            def test(t, taken=taken):
                if t in taken:
                    raise settings.Wrong('Another device has this name')
                return self.free_name()(t)
            if not x['name']:
                n = self.ui.ask([self.line(m, x['seen']), 'A name for this device.'], 'Name', self.suggest(taken), test)
                if not n:
                    return False
                x['name'] = n
        return True

    def ask_vlans(self, d):
        seen = {v for x in self.seen(d['port']).values() for v in x}
        while True:
            if not self.vlans(d['port'], d['open'], {x['name']: x['seen'] for x in d['devices'].values()}, seen):
                return False
            if d['open'] or d['devices']:
                return True
            self.ui.say('Nobody could use this cable.', 'Go back and choose a device, or open a VLAN to anyone.')

    def ask_keys(self, d, back):
        """back: coming from the next question, so from the last device"""
        all_ = list(d['devices'].items())
        i = len(all_) - 1 if back else 0
        while 0 <= i < len(all_):
            m, x = all_[i]
            r = self.key_check(x['name'], m, next((a for a in x['seen'].values() if a), ''))
            x['check'] = r or x.get('check')
            i += 1 if r else -1
        return i >= 0 if all_ else not back

    def ask_mail(self):
        k, x = self.ui.pick([Row('Send a test email?', colour='bold'), Row('The warnings go to root, through the notifications of Proxmox.'), Row(), Row('Send it', 'yes'), Row('Not now', 'no')])
        if k == NEXT and x == 'yes':
            self.mail()
        return k == NEXT

    def mail(self):
        self.ui.busy('Sending…')
        try:
            keys.test_mail()
            self.ui.say('Sent. Look at your inbox.', "If it doesn't arrive, look in Proxmox at Datacenter, Notifications, and at the email address of root@pam.")
        except keys.FAIL as x:
            self.ui.say('Not sent:', keys.short(x), colour='red')

    def take(self, d):
        """a finished draft into the settings"""
        def do(s):
            x = s['cable'][d['name']] = {'port': d['port'], 'open_vlans': sorted(d['open']), 'device': {}}
            for m, v in d['devices'].items():
                x['device'][v['name']] = {'mac': m, 'vlans': sorted(v['seen']), 'check': 'none'}
                self.put_check(s, v['name'], v['check'])
        if not self.set(do):
            return False
        self.keys.update({v['name']: v['check'][2] for v in d['devices'].values() if v['check'][2]})
        return True

    def draft(self, port):
        return self.drafts.setdefault(port, {'port': port, 'name': '', 'devices': {}, 'open': set()})

    def steps(self, plan, leave, names=STEPS):
        """Goes through [(line of the left column, the question)], forwards and back: each is told if it's reached going back. False if the user leaves, going back from the start or with q. leave: asks if that was meant. names: the left column"""
        i, back, left = 0, False, [(f'{n} {t}', '', '') for n, t in enumerate(names, 1)]
        self.ui.leave = leave
        try:
            while i < len(plan()):
                step, ask = plan()[i]
                self.ui.left, self.ui.at = left, step
                back = not ask(back)
                i += -1 if back else 1
                if i < 0:
                    if leave():
                        return False
                    i = 0
            return True
        except screen.Left:
            return False
        finally:
            self.ui.leave = None

    def of_port(self, d):
        return [(1, lambda _: self.ask_name(d)), (1, lambda _: self.ask_devices(d)), (2, lambda _: self.ask_vlans(d)), (3, lambda back: self.ask_keys(d, back))]

    def setup(self):
        """The first time. True if something was applied."""
        chosen, self.drafts = [], {}
        empty = copy.deepcopy(self.s)

        def summary(_):
            self.s, self.keys = copy.deepcopy(empty), {}
            if all(self.take(self.drafts[p]) for p in chosen) and self.apply():
                return True
            self.s, self.keys = copy.deepcopy(empty), {}       # going back to the questions: nothing has their names yet
            return False

        def plan():
            return [(0, lambda _: self.ask_ports(chosen)), *(q for p in chosen for q in self.of_port(self.draft(p))), (4, lambda _: self.ask_mail()), (5, summary)]
        return self.steps(plan, lambda: self.ui.yes('Leave the setup?', 'Your answers are lost. Nothing is locked or saved.'))

    def lock(self, port):
        self.drafts, api = {}, self.api
        d = self.draft(port)
        plan = [(i - 1, ask) for i, ask in self.of_port(d)]
        if self.steps(lambda: plan, lambda: not d['name'] or self.ui.yes(f'Stop locking {port}?', 'Your answers for it are lost.'), (*STEPS[1:4], 'Apply')):
            self.take(d)
        else:
            self.api = api          # not one typed for this port

    # The menu itself

    def switch(self):
        if change.is_off():
            self.ui.busy('Turning on…')
            try:
                change.on()
            except FAIL as x:
                self.ui.say('It can\'t be turned on:', str(x), colour='red')
                return
            self.countdown()
        elif self.ui.yes('Turn cable-lock off?', 'Any device will work on every cable, also after a restart, and nothing is checked.'):
            try:
                change.off()
            except FAIL as x:
                self.ui.say('It didn\'t turn off as it should:', str(x), colour='red')
            self.seen_in_use = self.seen_in_use[0], change.is_off()     # only that part: the settings may be another window's
            self.watch.again.set()

    def main(self):
        try:
            if not self.first():
                return
        except Restart:
            pass
        self.ui.at = 0                  # the first cable: the setup leaves it on its last step
        while True:
            try:
                if not self.once():
                    return
            except Restart:
                pass

    def first(self):
        """What comes before the menu. False if the user left."""
        if change.pending():
            self.ui.left = [(c, '', '') for c in self.s['cable']] or [('Cables', '', '')]
            self.countdown()
            self.edited()
        elif not self.edited() and not self.base['cable'] and not self.setup():
            return False
        return True

    def once(self):
        """One choice in the menu. False to leave."""
        k, item = self.ui.walk(self.items, self.right, '↑↓ - move   Enter or → - go in   q - quit', also=('right', 'q'), tick=lambda: change.pending() and True)
        try:
            return self.do(k, item)
        finally:
            now = [v for _, v in self.items()]
            if item in now:                 # "Apply" may have come or gone above it
                self.ui.at = now.index(item)
            elif item[0] == 'apply':        # the first cable, not the line that takes its place
                self.ui.at = 0

    def do(self, k, item):
        """what was chosen in the left column. False to leave"""
        if k == 'right' and item[0] not in ('cable', 'port'):       # it only goes to the other column: it does nothing by itself
            return True
        if k == TICK:           # applied from another window
            self.countdown()
        elif k == 'q':
            n = len(self.changes())
            if not n or self.ui.yes(f'Leave without applying {n} change{"s" * (n > 1)}?'):
                return False
        elif item[0] == 'apply':
            self.apply()
        elif item[0] == 'cable':
            self.cable(item[1])
        elif item[0] == 'port' and not self.watch.ports.get(item[1], {'why': 1})['why']:
            if self.ui.pick(lambda p=item[1]: self.port_rows(p), '↑↓ - move   Enter - choose   ← - back', also=('left',))[0] == NEXT and not self.watch.ports.get(item[1], {'why': 1})['why']:     # it may be gone by now
                at = self.ui.at
                self.lock(item[1])
                cables = [x['port'] for x in self.s['cable'].values()]
                self.ui.at = 1 + cables.index(item[1]) if item[1] in cables else at
        elif item[0] == 'mail':
            self.mail()
        elif item[0] == 'switch':
            self.switch()
        return True

    def edited(self):
        """The settings file may have been edited by hand: its changes are shown as not applied. False if it has none."""
        if change.damaged():
            self.ui.say('The saved copy of the settings is damaged.', f'What you see comes from {settings.FILE}. Apply it to write that copy again.', colour='red')
        text = change.read(settings.FILE)
        try:
            s = settings.parse(text) if text else self.base
        except settings.Wrong as x:
            self.ui.say(f'{settings.FILE} has a mistake, so the menu shows the settings in use:', str(x), 'Applying a change here writes the file again.', colour='red')
            return bool(self.base['cable'])
        if s == self.base:
            return False
        self.s = s
        return True


def main():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise change.Refused('the menu needs a terminal. As text: cable-lock status')
    screen.run(lambda ui: Menu(ui).main())
    return 0
