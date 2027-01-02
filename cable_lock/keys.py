"""Do the devices still have their own key, and are the rules on? If not, an email.

A MAC can be copied, a key can't. When a device's MAC is on its cable but its key isn't, an email is sent. Nothing is blocked.
"""
import concurrent.futures
import contextlib
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import change, network, rules, settings

KEY = re.compile(r'[!-~]+ (ssh-ed25519|ecdsa-sha2-nistp[0-9]+|ssh-rsa) [A-Za-z0-9+/]+=*')      # a line of ssh-keyscan with a key
STATE = os.path.join(change.RUN, 'keys.json')       # in memory: a full disk doesn't stop the emails
NUMBERS = os.environ.get('CABLE_LOCK_NUMBERS', '/var/lib/prometheus/node-exporter/cable-lock.prom')   # Prometheus reads this folder through node_exporter
TRIES = 4   # failed checks since it was last right. A device that is switched off can count twice, as a bridge remembers it for 5 minutes, and then it takes time to start
REMIND = 24 * 3600      # seconds until the same email again: one can get lost, or end up in the spam
WAIT = int(os.environ.get('CABLE_LOCK_WAIT', '6'))      # seconds for an answer
LONGEST, LONGEST_UNIFI = 30, 20         # seconds for all of it: the other side could give its answer little by little, and systemd ends the whole check after 120
MOST, MOST_UNIFI = 10000, 4000000       # characters that are kept of what the other side sends
NOBODY = {'user': 'nobody', 'group': 'nogroup', 'extra_groups': []}     # what talks to a device: a flaw in ssh would give it no more rights than these
RULES, SELF = settings.RESERVED     # the rules and this check, among the devices: they can fail too
FAIL = (OSError, ValueError, LookupError, TypeError, http.client.HTTPException, subprocess.SubprocessError)
NO_API_KEY = 'no UniFi API key'


def short(x):
    """An error in a few words. Some have a text of the other side in them: nothing that could move the cursor"""
    return re.sub(r'[^ -~]', '?', str(x))[:80] or type(x).__name__


def saved(name):
    return change.read(os.path.join(change.KEYS, name)).strip()


def outdated(old, new):
    """devices that were changed by hand, and whose saved key is still the one from before"""
    before, renamed = settings.devices(old), settings.same_devices(old, new)        # a renamed one brings its own key, or none
    # With UniFi the saved key is UniFi's own, whatever the device
    return [n for n, (d, _, _) in settings.devices(new).items() if n not in renamed and d['check'] != 'none' and n in before and saved(n)
            and (before[n][0]['check'] != d['check'] or (before[n][0]['mac'] != d['mac'] and d['check'] != 'unifi'))]


def api_key():
    return change.read(change.API_KEY).strip()


# Asking a device

def connect(address):
    """A TLS connection and the fingerprint of the certificate. The other side has proved by then that the certificate is its own."""
    host, port = address.split(':')
    x = ssl.create_default_context()
    x.check_hostname = False
    x.verify_mode = ssl.CERT_NONE
    c = http.client.HTTPSConnection(host, int(port), timeout=WAIT, context=x)
    c.connect()
    return c, hashlib.sha256(c.sock.getpeercert(True)).hexdigest()


def show(how, address):
    """The key that the device shows now, as it is saved. For unifi, the certificate of UniFi itself."""
    if how != 'ssh':
        c, key = connect(address)
        c.close()
        return key
    host, port = address.split(':')
    for kind in ('ed25519', 'ecdsa', 'rsa'):
        r = rules.run('ssh-keyscan', '-T', str(WAIT), '-t', kind, '-p', port, host, **NOBODY)
        for l in r.stdout.split('\n'):
            if KEY.fullmatch(l):    # newer versions add a comment, with a text that the device chooses
                return l
    raise OSError('no SSH key')


def fingerprint(how, key):
    """how people see a key elsewhere"""
    if how == 'ssh':
        words = rules.run('ssh-keygen', '-lf', '-', stdin=key + '\n').stdout.split()
        return words[1] if len(words) > 1 else key
    return 'sha256 ' + key


def cut(*command):
    """(exit code, its errors) of something that talks to a device, which decides how much it says and for how long: only the start is kept, and only for some time"""
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors='replace', **NOBODY) as p:
        late = threading.Timer(LONGEST, p.kill)
        late.start()
        try:
            said = p.stderr.read(MOST)
            if len(said) == MOST:
                p.kill()
            p.wait()
        finally:
            late.cancel()
            p.kill()
    if p.returncode < 0 and len(said) < MOST:
        raise OSError('it takes too long')
    return p.returncode, said


def by_ssh(address, key):
    """ssh checks the key before anything else. 'Permission denied' comes after it: nobody signs in."""
    host, port = address.lower().split(':')     # as ssh writes it in what it says
    who = 'key-check@' + host
    # Beside change.RUN, which only root can enter. ssh reads this file as nobody, and only root can change it
    with tempfile.NamedTemporaryFile('w', dir=os.path.dirname(change.RUN), prefix='cable-lock-known-') as f:
        f.write(key + '\n')
        f.flush()
        os.fchmod(f.fileno(), 0o644)
        code, said = cut('ssh', '-F', '/dev/null', '-n', '-T', '-p', port, '-o', 'BatchMode=yes', '-o', 'PreferredAuthentications=none', '-o', 'StrictHostKeyChecking=yes',
                         '-o', 'UpdateHostKeys=no', '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'UserKnownHostsFile=' + f.name,
                         '-o', 'HostKeyAlias=' + key.split()[0],       # the address it was saved with: it may have another one now
                         '-o', f'ConnectTimeout={WAIT}', '-o', 'LogLevel=ERROR', who, 'exit')
    if code == 0 or re.fullmatch(re.escape(who) + r': Permission denied \([a-z,-]*\)\.\s*', said):
        return ''       # this line and nothing else: an impostor can send a text with a line like it
    return 'wrong key' if re.search('^Host key verification failed', said, re.M) else 'no key'   # also when it shows the right key without having it: ssh says nothing then


def by_certificate(address, key):
    c, now = connect(address)
    c.close()
    return '' if now == key else 'wrong key'


def by_unifi(address, key, mac, api):
    """Each adopted device has a secret of its own with UniFi. The API key is sent only to the UniFi whose certificate was saved."""
    end = time.monotonic() + LONGEST_UNIFI

    def close(s):
        with contextlib.suppress(OSError):
            s.shutdown(socket.SHUT_RDWR)

    def get(path):
        c, now = connect(address)       # a new one each time: http.client would connect again by itself, without looking at the certificate
        late = threading.Timer(max(0, end - time.monotonic()), close, [c.sock])
        late.start()
        try:
            if now != key:
                raise OSError('its certificate is another one')
            c.request('GET', '/proxy/network/integration/v1' + path, headers={'X-API-KEY': api})
            r = c.getresponse()
            t = r.read(MOST_UNIFI + 1)
            if r.status != 200:
                raise OSError(f'it answers {r.status}')
            if len(t) > MOST_UNIFI:
                raise OSError('its answer is too long')
            return json.loads(t)['data']
        finally:
            late.cancel()
            c.close()
    try:
        for s in get('/sites?limit=200'):
            for d in get(f"/sites/{s['id']}/devices?limit=200"):
                if d['macAddress'].lower() == mac:
                    return '' if d['state'] == 'ONLINE' else 'not online in UniFi'
        return 'not in UniFi'
    except Exception as x:      # any: its answer can have any form, and one that nobody catches would end the check of every device
        return f"UniFi can't be asked ({'it takes too long' if time.monotonic() >= end else short(x)})"


def api_refused(why):
    return 'answers 401' in why or 'answers 403' in why


def ask(device, key, api=''):
    """'' if the device has this key, or what is wrong"""
    try:
        if device['check'] == 'unifi':
            return by_unifi(device['address'], key, device['mac'], api)
        return {'ssh': by_ssh, 'certificate': by_certificate}[device['check']](device['address'], key)
    except Exception as x:      # one device can't stop the check of the others
        return f'no answer ({short(x)})'


class Unproven(OSError):
    """It shows an SSH key, but ssh can't confirm that the key is its own."""
    def __str__(self):
        return "ssh can't confirm its key: try again. SSH too old? Use certificate or MAC only"


def proven(how, address):
    """what show() gives, if the check can confirm it later: saved without that, it would only give emails"""
    key = show(how, address)
    why = ask({'check': how, 'address': address}, key) if how == 'ssh' else ''      # a certificate is proved already
    if why:
        raise Unproven if why == 'no key' else OSError(why)
    return key


# Looking at everything

def look(s):
    """{device: None if it isn't connected, '' if its key is right, or what is wrong}, and SELF. Left out: the devices without a check."""
    try:
        on = {(mac, port) for port, who in network.heard().items() for mac in who}
    except FAIL as x:
        return {SELF: f"can't read the network ({short(x)})"}
    # What passed too: a bridge can forget it sooner, and without a bridge only its ARP is heard, which can say another MAC
    with contextlib.suppress(*FAIL):        # locked() says it
        on |= {(mac, port) for mac, port in rules.passed(s) if rules.linked(port)}      # unplugged: a bridge forgets it at once too
    all_ = settings.devices(s)
    api, r, asked = api_key(), {SELF: ''}, {}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for n, (d, _, port) in all_.items():
            if d['check'] == 'none':
                continue
            if (d['mac'], port) not in on:
                through = [m for m, (e, _, p) in all_.items() if e.get('behind') == n and (e['mac'], p) in on]
                r[n] = f'not there, but {through[0]} is' if through else None
            elif d['check'] == 'unifi' and not api:
                r[n] = NO_API_KEY
            elif not saved(n):
                r[n] = 'no saved key'
            else:
                r[n] = asked[n] = pool.submit(ask, d, saved(n), api)
        return r | {n: f.result() for n, f in asked.items()}


def locked(s):
    """what rules.dropped() gives, and '' or what is wrong with it"""
    try:
        d = rules.dropped(s)
    except FAIL as x:
        return {}, f"can't read the rules ({short(x)})"
    off = [c for c, n in d.items() if n is None]
    gone = [s['cable'][c]['port'] for c in off if not rules.there(s['cable'][c]['port'])]
    return d, ('off: ' + ', '.join(off) + (f" (missing: {', '.join(gone)})" if gone else '')) if off else ''


def level(why):
    """1: nothing could be checked. 2: a sign of another device, or a cable that is off: told even after a 1"""
    return 1 if why.startswith(('no ', 'UniFi', "can't")) else 2


def numbers(s, r, d):
    """The results for Prometheus. Names only, no MAC and no key: anyone who reaches node_exporter can read them."""
    def key(n):
        return 2 if n not in r else 3 if r[n] is None else 1 if not r[n] else 2 if level(r[n]) == 1 else 0
    t = ['# HELP cable_lock_rules Are the rules of this cable on?', '# TYPE cable_lock_rules gauge',
         *(f'cable_lock_rules{{cable="{c}"}} {int(n is not None)}' for c, n in d.items()),
         '# HELP cable_lock_dropped_frames_total Frames dropped on this cable since its rules were loaded', '# TYPE cable_lock_dropped_frames_total counter',
         *(f'cable_lock_dropped_frames_total{{cable="{c}"}} {n}' for c, n in d.items() if n is not None),
         '# HELP cable_lock_key The key of this device: 0 wrong, 1 right, 2 not confirmed, 3 not connected', '# TYPE cable_lock_key gauge',
         *(f'cable_lock_key{{device="{n}"}} {key(n)}' for n, (v, _, _) in settings.devices(s).items() if v['check'] != 'none')]
    # The folder belongs to the account of node_exporter, which can put a link in it, or in its place, at any moment:
    # it is opened once, everything is done inside that one, and no link is followed
    folder, name = os.path.split(NUMBERS)
    try:
        at = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return      # no node_exporter
    try:
        with contextlib.suppress(FileNotFoundError):
            os.remove(name + '.new', dir_fd=at)
        with open(os.open(name + '.new', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=at), 'w') as f:
            f.write('\n'.join(t) + '\n')
        os.replace(name + '.new', name, src_dir_fd=at, dst_dir_fd=at)
    finally:
        os.close(at)


def write_numbers(s, r, d):
    """the same, but without them the check goes on"""
    try:
        numbers(s, r, d)
    except OSError as x:
        print(f'the numbers for Grafana were not written: {x}')


# The emails

def letter(s, n, why):
    """the subject and the text"""
    host, brief = socket.gethostname(), why.split(' (')[0]
    if n == SELF and level(why) == 2:
        return f'{brief[0].upper()}{brief[1:]}', (f"Any device works on every cable: the rules didn't load, as the saved copy of the settings can't be read {why[why.index('('):]}.\n"
            f'On {host}, run cable-lock and choose Apply: it writes the saved copy of the settings again.\n')
    if n == SELF:
        return f"cable-lock can't check the devices: {brief}", f'No device on the locked cables is being checked: {why}.\nOn {host}: cable-lock status\n'
    if n == RULES and level(why) == 1:
        return f"cable-lock can't be checked: {brief}", f'It is unknown whether the cables are locked: {why}.\nOn {host}: nft list table netdev cable-lock\n'
    if n == RULES:
        gone = 'A port is missing: it has another name now, or its card is gone. In cable-lock, unlock that cable and lock the new port.\n' if '(missing' in why else ''
        return f'cable-lock is {brief}', ('These cables have no rules, or not the expected ones: any device may work on them.\n' + gone
            + f"If you didn't do it, on {host}: systemctl reload-or-restart cable-lock, then cable-lock status\n")
    d, _, port = settings.devices(s)[n]
    learn = f'cable-lock learn {n}'
    if api_refused(why):
        return f"{n} can't be checked: {brief}", (f"{why}: it doesn't accept the API key.\nMake a new API key in UniFi, in Integrations. Then on {host}, run cable-lock, go to {n}, "
            'choose Change how it is checked, then UniFi, and Apply.\n')
    if why.startswith('UniFi'):
        return f"{n} can't be checked: {brief}", f'{why}.\nIf you reinstalled UniFi, on {host}: {learn}\n'
    if why == NO_API_KEY:
        return f"{n} can't be checked: {brief}", f'The API key of UniFi was never saved, or the file is gone. On {host}, run cable-lock, go to {n} and choose Change how it is checked.\n'
    if why.startswith('no saved'):
        return f"{n} can't be checked: {brief}", f'Its key was never saved, or the file is gone. On {host}: {learn}\n'
    if why.startswith('not there'):
        other = why.split(', but ')[1].removesuffix(' is')
        what = f"{n} isn't on its cable, but {other} is, and it can only come through {n}."
    else:
        what = f"The MAC of {n} is on its cable, but its key can't be confirmed: {why}."
    unifi = d['check'] == 'unifi'
    return f'Check the cable of {n}: {brief}', f'''{what}
It may be another device with a copied MAC. Nothing was blocked.

MAC      {d['mac']}
Port     {port} of {host}
Address  {'asked UniFi, ' if unifi else ''}{d['address'].split(':')[0]}
Time     {time.strftime('%Y-%m-%d %H:%M')}

Look at the cable. If it was you:
- Reset: {'adopt it again in UniFi' if unifi else f'on {host}, {learn}'}
- Replaced: run cable-lock on {host}, go to {n} and choose Replace it
''' + f'- New address: run cable-lock on {host}, go to {n} and choose Change how it is checked\n' * why.startswith(('no answer', 'no key'))


def mail(subject, body):
    """To the local root: Proxmox passes it on through its own notifications."""
    host = socket.getfqdn()
    e = EmailMessage()
    e['From'], e['To'], e['Subject'] = f'cable-lock <root@{host}>', 'root', subject
    e['Date'], e['Message-ID'] = formatdate(localtime=True), make_msgid(domain=host)
    e.set_content(body)
    r = rules.run('sendmail', '-i', 'root', stdin=e.as_string())
    if r.returncode:
        raise OSError('sendmail: ' + r.stderr[:200])


def test_mail():
    mail('Test of cable-lock', f'The emails of cable-lock on {socket.gethostname()} arrive.\n')


# The commands

def check():
    """What the timer runs every 4 minutes: an email after 4 failed checks, and one more when no answer turns into a sign of another device, or when another cable goes off. Again each day while it lasts."""
    if change.pending():
        print('A change is waiting for an answer: not checked this time')
        return
    try:
        st = json.loads(change.read(STATE) or '{}')
    except ValueError:
        st = {}
    try:
        s = change.confirmed()
        if change.is_off() or not s['cable']:
            change.remove(STATE)
            write_numbers(s, {}, dict.fromkeys(s['cable']))
            print('Off: nothing is checked' if change.is_off() else 'Not set up yet')
            return
        try:
            late = rules.unhooked(s)
            if late:
                print('The port came after the rules, which are loaded again: ' + ', '.join(late))
                change.refresh()
        except FAIL as x:
            print(f"The rules can't be loaded again: {short(x)}")
        r = look(s)
        d, r[RULES] = locked(s)
    except settings.Wrong as x:
        why = f"can't read the settings ({short(x)})"
        with contextlib.suppress(*FAIL):        # since the last start of the machine there may be no rules either
            if not change.is_off() and not rules.read()['chain']:
                why = 'nothing is locked: ' + why
        s, d, r = change.EMPTY, {}, {SELF: why}
    off = [c for c, n in d.items() if n is None]
    if not r[SELF]:
        for n in [n for n in st if n not in r]:
            del st[n]
    for n, why in r.items():
        x = st.setdefault(n, {'bad': 0, 'signs': 0, 'told': 0})
        if why is None:         # not connected: no alarm. The count stays: an impostor could unplug before the last check
            continue
        if not why:
            if x['bad']:
                print(n + ': right again')
            del st[n]
            continue
        v = level(why)
        if n == RULES and v == 2 and x['told']:     # one that came back since the email can go off again: that is told too
            x['off'] = [c for c in x['off'] if c in off]
        x['more'] = x.get('more', 0) + 1 if n == RULES and x['told'] == 2 and set(off) - set(x['off']) else 0   # checks with a cable off that the email didn't name
        x['bad'] += 1
        x['signs'] += v - 1
        print(f"{n}: {why}, {x['bad']} since it was right")
        # The signs have a count of their own: a switch that comes back after UniFi was down isn't one yet. A wrong key is one at once: whoever has it could wait, giving no answer first
        new = (x['bad'] if v == 1 or why == 'wrong key' else x['signs']) >= TRIES and v > x['told'] or x['more'] >= TRIES
        if v == x['told'] and not x['more']:
            x['why'] = why
        now = time.monotonic()      # like STATE, it starts again with the machine
        # Failed checks since a reminder is due: a device that was off for days can take time to start. The version before this one saved no time
        x['late'] = x.get('late', 0) + 1 if x['told'] and now - x.setdefault('at', now) >= REMIND else 0
        # A sign or a cable that wasn't told yet is no reminder: it has to count to 4 first
        if new or x['late'] >= TRIES and v <= x['told'] and not x['more']:
            try:
                worst = x.get('why', why) if v < x['told'] else why
                subject, text = letter(s, n, worst)
                mail(subject if new else 'Reminder: ' + subject, text + f'\nThe last check says: {why}.\n' * (worst != why))
                x.update(told=max(v, x['told']), why=worst, at=now, late=0, off=off if v == 2 else x.get('off', []))     # unreadable rules don't say which cables are off
                print(n + ': email sent')
            except (OSError, subprocess.SubprocessError) as e:
                print(f'{n}: email not sent, trying again at the next check: {e}')
    change.write(STATE, json.dumps(st))
    write_numbers(s, r, d)


def say(why):
    return 'not connected' if why is None else why or 'right key'


def status():
    p = change.pending()
    if p:
        print(f'A change is waiting for your answer: undoing in {change.left(p['until'])} seconds. Open cable-lock to give it.')
    try:
        s = change.confirmed()
    except settings.Wrong as x:
        raise change.Refused(f'the saved copy of the settings is damaged, use cable-lock apply to write it again: {x}') from None
    if change.edited():
        print(f'{settings.FILE} has changes that are not in use: cable-lock apply')
    p = p and not p.get('loading') and p
    if p:       # its rules are in use already
        s = settings.parse(p['text'])
    if change.is_off() and not p or not s['cable']:
        print('No cable is locked' if p else 'cable-lock is off' if change.is_off() else 'No cable is locked. Run cable-lock to set it up.')
        return
    r, new = look(s), p.get('keys', {}) if p else {}
    d, why = locked(s)
    if why and not d:
        print(why)
    if r[SELF]:
        print(r[SELF])
    for c, x in s['cable'].items():
        n = d.get(c)
        print(f"{c:<24} {x['port']:<15} " + ('?' if c not in d else ('off' if rules.there(x['port']) else 'off: the port is missing') if n is None else f'on, {n} dropped'))
        for m, v in x['device'].items():
            print(f"  {m:<22} {v['mac']:<15} " + ('only its MAC is checked' if v['check'] == 'none' else 'its key is saved with your yes' if new.get(m) else 'no saved key' if m in new else say(r[m]) if m in r else 'not checked'))


def learn(*names):
    """Accepts the key that these devices show now. 1 if any of their keys was not saved."""
    all_, bad = settings.devices(change.confirmed()), 0
    for n in names:
        if n not in all_:
            raise change.Refused(f'{n} is not a device in use')
        d = all_[n][0]
        if d['check'] == 'none':
            raise change.Refused(f'{n} has no key check')
        try:
            key = proven(d['check'], d['address'])
        except (OSError, http.client.HTTPException, subprocess.SubprocessError) as x:
            print(f'{n}: not saved: {x}')
            bad = 1
            continue
        old = saved(n)
        if d['check'] == 'unifi' and key not in [saved(m) for m, a in settings.with_unifi(all_).items() if a == d['address']]:
            print(f"{n}: UniFi shows a certificate that isn't saved yet: {fingerprint('unifi', key)}")
            if not change.yes('Trust it? It gets the API key of UniFi.'):
                print(f'{n}: not saved')
                bad = 1
                continue
        change.write(os.path.join(change.KEYS, n), key + '\n')
        print(f"{n}: {'same key' if key == old else 'changed' if old else 'saved'}: " + ('UniFi ' if d['check'] == 'unifi' else '') + fingerprint(d['check'], key))
        if d['check'] == 'unifi' and not api_key():
            print(f"{n}: there is {NO_API_KEY}, so it isn't checked yet. In cable-lock, go to {n} and choose Change how it is checked")
    return bad
