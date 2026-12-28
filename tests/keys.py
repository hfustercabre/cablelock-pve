"""The key check and its emails, against real SSH and TLS servers on this machine, with a pretend network, nft, sendmail and UniFi."""
import base64
import contextlib
import http.server
import io
import json
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time

W = tempfile.mkdtemp(prefix='cable-lock-')
B = W + '/bin'
for d in (B, W + '/etc', W + '/lib', W + '/run', W + '/numbers'):
    os.makedirs(d)
os.environ.update(CABLE_LOCK_ETC=W + '/etc', CABLE_LOCK_LIB=W + '/lib', CABLE_LOCK_RUN=W + '/run', CABLE_LOCK_NUMBERS=W + '/numbers/cable-lock.prom',
                  CABLE_LOCK_WAIT='2', PATH=B + ':' + os.environ['PATH'])
sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import change, cli, keys, network, rules, settings     # noqa: E402

RULES, SELF = keys.RULES, keys.SELF
AP, NAS, KVM, SW = 'ap-main', 'backup', 'kvm', 'sw-main'


def tool(name, text):
    with open(f'{B}/{name}', 'w') as f:
        f.write('#!/bin/sh\n' + text)
    os.chmod(f'{B}/{name}', 0o755)


tool('nft', f'[ -e {W}/nft ] || {{ echo broken >&2; exit 1; }}; cat {W}/nft')
tool('sendmail', f'[ -e {W}/mail.off ] && exit 1; echo "ARGS $*" >> {W}/args; cat >> {W}/mail')


def free():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


for n in 'ab':
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', f'{W}/host{n}'], check=True)
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=' + n, '-keyout', f'{W}/{n}.key', '-out', f'{W}/{n}.crt'], check=True, capture_output=True)
subprocess.run(['ssh-keygen', '-q', '-t', 'rsa', '-N', '', '-f', f'{W}/hostrsa'], check=True)
P = {n: free() for n in ('ssh', 'tls', 'unifi')}
running = {}


# The servers

def stop(n):
    x = running.pop(n, None)
    if x:
        x()


def up(n):
    for _ in range(50):
        try:
            socket.create_connection(('127.0.0.1', P[n]), 1).close()
            return
        except OSError:
            time.sleep(.1)
    raise SystemExit(n + ' does not start: ' + open(W + '/sshd.log').read()[-500:])


def sshd(key, more=''):
    stop('ssh')
    os.makedirs('/run/sshd', exist_ok=True)
    with open(W + '/sshd', 'w') as f:       # PerSourcePenalties: two devices share this server
        f.write(f'ListenAddress 127.0.0.1\nPort {P["ssh"]}\nHostKey {W}/host{key}\nPidFile none\nUsePAM no\nStrictModes no\nPerSourcePenalties no\n' + more)
    p = subprocess.Popen(['/usr/sbin/sshd', '-D', '-e', '-f', W + '/sshd'], stderr=open(W + '/sshd.log', 'a'))
    running['ssh'] = lambda: (p.terminate(), p.wait())
    up('ssh')


def copycat():
    """an impostor that shows the access point's public key without having the private one: an ssh-agent that signs with random bytes"""
    stop('ssh')
    blob = base64.b64decode(open(W + '/hosta.pub').read().split()[1])

    def st(b):
        return struct.pack('>I', len(b)) + b
    s = socket.socket(socket.AF_UNIX)
    s.bind(W + '/agent')
    s.listen()

    def one(c):
        f = c.makefile('rb')
        while True:
            n = f.read(4)
            if len(n) < 4:
                return
            m = f.read(struct.unpack('>I', n)[0])
            c.sendall(st(b'\x0c' + struct.pack('>I', 1) + st(blob) + st(b'')) if m[0] == 11 else
                      st(b'\x0e' + st(st(b'ssh-ed25519') + st(os.urandom(64)))) if m[0] == 13 else st(b'\x05'))

    def go():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            threading.Thread(target=one, args=(c,), daemon=True).start()
    threading.Thread(target=go, daemon=True).start()
    sshd('a.pub', f'HostKeyAgent {W}/agent\n')
    real = running['ssh']
    running['ssh'] = lambda: (real(), s.close(), os.remove(W + '/agent'))


def liar(text):
    """an impostor that sends a text instead of a key"""
    stop('ssh')
    s = socket.create_server(('127.0.0.1', P['ssh']))
    running['ssh'] = s.close

    def go():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            with c:
                b = text.encode()
                m = b'\x01' + struct.pack('>II', 2, len(b)) + b + struct.pack('>I', 0)
                pad = 8 - (len(m) + 5) % 8
                pad += 8 * (pad < 4)
                with contextlib.suppress(OSError):
                    c.sendall(b'SSH-2.0-x\r\n' + struct.pack('>IB', len(m) + pad + 1, pad) + m + bytes(pad))
                    time.sleep(.3)
                    c.recv(9999)
    threading.Thread(target=go, daemon=True).start()


UNIFI = {'state': 'ONLINE', 'adopted': 1, 'key': 'good', 'asked': []}


class Web(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        UNIFI['asked'].append(self.headers.get('X-API-KEY'))
        right = self.headers.get('X-API-KEY') == UNIFI['key']
        sites = self.path.split('?')[0].endswith('/sites')
        t = json.dumps({'data': [{'id': 's1'}] if sites else [{'macAddress': '02:00:00:00:00:1A', 'state': UNIFI['state']}][:UNIFI['adopted']]}).encode()
        self.send_response(200 if right else 401)
        self.send_header('Content-Length', str(len(t)))
        self.end_headers()
        if UNIFI.pop('swap', 0):        # the next connection meets another certificate
            running['unifi'].ctx.load_cert_chain(W + '/b.crt', W + '/b.key')
        self.wfile.write(t)


def web(n, crt):
    stop(n)
    h = http.server.ThreadingHTTPServer(('127.0.0.1', P[n]), Web)
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.load_cert_chain(f'{W}/{crt}.crt', f'{W}/{crt}.key')
    h.handle_error = lambda *a: None
    h.socket = c.wrap_socket(h.socket, server_side=True)
    threading.Thread(target=h.serve_forever, daemon=True).start()

    def end():
        h.shutdown()
        h.server_close()
    end.ctx = c
    running[n] = end


# The settings, the network and the rules

TEXT = f'''[cable.switch]
port = "nic1"
[cable.switch.device.{SW}]
mac = "02:00:00:00:00:1a"
check = "unifi"
address = "127.0.0.1:{P['unifi']}"
[cable.switch.device.{KVM}]
mac = "02:00:00:00:00:20"
check = "ssh"
address = "127.0.0.1:{P['ssh']}"
[cable.switch.device.laptop]
mac = "02:00:00:00:00:30"
behind = "{SW}"
[cable.ap]
port = "nic2"
[cable.ap.device.{AP}]
mac = "02:00:00:00:00:40"
check = "ssh"
address = "127.0.0.1:{P['ssh']}"
[cable.ap.device.phone]
mac = "02:00:00:00:00:50"
behind = "{AP}"
[cable.nas]
port = "nic3"
[cable.nas.device.{NAS}]
mac = "02:00:00:00:00:60"
check = "certificate"
address = "127.0.0.1:{P['tls']}"
'''


def use(text):
    for f in (change.CONFIRMED, settings.FILE):
        change.write(f, text)


use(TEXT)
S = change.confirmed()
ALL = settings.devices(S)
CHECKED = [n for n, (d, _, _) in ALL.items() if d['check'] != 'none']
heard, missing = {}, set()


def network_heard():
    if heard is None:
        raise OSError('broken')
    return heard


network.heard = network_heard
rules.there = lambda port: port not in missing


def on(*gone, also=()):
    """what is heard: all the checked devices except these, and the others only when named in also. None: an error"""
    global heard
    heard = {}
    for n, (d, _, port) in ALL.items():
        if (n in CHECKED and n not in gone) or n in also:
            heard.setdefault(port, {})[d['mac']] = {0: ''}


def nft(*gone, drops=0, port=None, table='cable-lock', open_=()):
    """the rules that the kernel has, as nft prints them (the real ones are read in rules.sh): all cables except these.
    port: the NAS's is another one. open_: without the last drop"""
    t = [{'metainfo': {'version': '1.1.3', 'json_schema_version': 1}}, {'table': {'family': 'netdev', 'name': table, 'handle': 1}}]
    for c, x in S['cable'].items():
        if c in gone:
            continue
        at = {'family': 'netdev', 'table': table, 'handle': 1}
        t.append({'chain': {**at, 'name': 'cable-' + c, 'dev': port if port and c == 'nas' else x['port'], 'type': 'filter', 'hook': 'ingress', 'prio': -500, 'policy': 'accept'}})
        t.append({'rule': {**at, 'chain': 'cable-' + c, 'expr': [{'match': {'op': '==', 'left': {'payload': {'protocol': 'ether', 'field': 'saddr'}}, 'right': '02:00:00:00:00:01'}}, {'accept': None}]}})
        drop = [{'counter': {'packets': drops, 'bytes': 64}}, {'drop': None}]
        if c == 'switch':
            t.append({'rule': {**at, 'chain': 'cable-' + c, 'expr': [{'match': {'op': '==', 'left': {'payload': {'protocol': 'ether', 'field': 'type'}}, 'right': '8021q'}}, *drop]}})
        if c not in open_:
            t.append({'rule': {**at, 'chain': 'cable-' + c, 'expr': drop}})
    with open(W + '/nft', 'w') as f:
        json.dump({'nftables': t}, f)


# What comes out

def numbers():
    """what Prometheus reads: {'rules switch': '1', …}"""
    return {f'{a} {b}': c for a, b, c in re.findall(r'^cable_lock_(\w+)\{\w+="([^"]+)"\} (\d+)$', open(keys.NUMBERS).read(), re.M)}


def mails():
    return change.read(W + '/mail')


def subjects():
    return [l[9:] for l in mails().splitlines() if l.startswith('Subject: ')]


def out(f, *a):
    with contextlib.redirect_stdout(io.StringIO()) as o:
        f(*a)
    return o.getvalue()


def look():
    return keys.look(change.confirmed())


def check(times=1):
    return [out(keys.check) for _ in range(times)][-1]


def off():
    return keys.locked(S)[1]


good = bad = 0


def ok(what, x):
    global good, bad
    good, bad = good + bool(x), bad + (not x)
    print('OK ' if x else 'BAD', what)


try:
    # What each device answers
    sshd('a'), web('tls', 'a'), web('unifi', 'a'), on(), nft()
    ok('nothing saved', look() == {SELF: '', AP: 'no saved key', NAS: 'no saved key', KVM: 'no saved key'})
    ok('learn: the first certificate of UniFi is not saved without a yes either', 'not saved' in out(keys.learn, SW) and not keys.saved(SW))
    real, change.yes = change.yes, lambda q: True
    ok('learn works for all', out(keys.learn, *CHECKED).count(': saved: ') == 4)
    change.yes = real
    ok('without the API key the switch is left out', look() == {SELF: '', AP: '', NAS: '', KVM: ''} and f'{SW}: not checked: no UniFi API key' in check() and 'no UniFi API key' in out(keys.status))
    change.write(change.API_KEY, 'good\n')
    r = look()
    ok(f'all right {r}', r == {SELF: '', AP: '', NAS: '', KVM: '', SW: ''})
    t = out(keys.status)
    ok('status prints it', t.startswith('switch                   nic1            on, 0 dropped\n  sw-main                02:00:00:00:00:1a right key\n') and t.count('right key') == 4 and t.count('only its MAC is checked') == 2)
    sshd('b')
    ok('another SSH key', look()[AP] == 'wrong key')
    copycat()
    ok('the right public key without the private one', look()[AP] == 'no key')
    for t in ('key-check@127.0.0.1: Permission denied (publickey).', 'x\nkey-check@127.0.0.1: Permission denied (publickey).', 'x\r\nkey-check@127.0.0.1: Permission denied (publickey).'):
        liar(t)
        ok('a text that looks like the right answer: ' + repr(t[:12]), look()[AP] == 'no key')
    stop('ssh')
    ok('no SSH at all', look()[AP] == 'no key')
    sshd('a')
    ok('the right SSH key again', look()[AP] == '')
    ok('the same device at another address, with the key saved before', keys.by_ssh(f'localhost:{P["ssh"]}', keys.saved(AP)) == '')
    old = keys.saved(AP)
    tool('ssh-keyscan', 'echo "# 127.0.0.1:22 SSH-2.0-x"')
    ok('ssh-keyscan prints only a comment: the old key stays', keys.learn(AP) == 1 and keys.saved(AP) == old)
    tool('ssh-keyscan', r"printf '# 127.0.0.1:22 SSH-2.0-x\f\033[31mnot a key\n# 127.0.0.1:22 SSH-2.0-x\034127.0.0.1 ssh-ed25519 \033[31m\n'")
    ok("a device's text that looks like a line of its own is no key, and is not shown", '\x1b' not in out(keys.learn, AP) and keys.saved(AP) == old)
    os.remove(B + '/ssh-keyscan')
    web('unifi', 'b')
    old, n = keys.saved(SW), len(UNIFI['asked'])
    ok("learn: another certificate of UniFi is not saved without a yes", 'not saved' in out(keys.learn, SW) and keys.saved(SW) == old and look()[SW].startswith("UniFi can't be asked") and len(UNIFI['asked']) == n)
    real, change.yes = change.yes, lambda q: True
    ok('and with a yes it is', ': changed: UniFi ' in out(keys.learn, SW) and look()[SW] == '')
    web('unifi', 'a')
    keys.learn(SW)
    change.yes = real
    ok('the same one again: nothing is asked', ': same key: UniFi ' in out(keys.learn, SW))
    both = settings.parse(TEXT + f'[cable.nas.device.sw-new]\nmac = "02:00:00:00:00:1b"\ncheck = "unifi"\naddress = "127.0.0.1:{P["unifi"]}"\n')
    change.write(change.CONFIRMED, settings.text(both))
    ok('nor for another device of the same UniFi', 'sw-new: saved: UniFi ' in out(keys.learn, 'sw-new'))
    os.remove(os.path.join(change.KEYS, 'sw-new'))
    change.write(change.CONFIRMED, TEXT)
    old = keys.saved(AP)
    sshd('rsa')
    k = keys.show('ssh', f'127.0.0.1:{P["ssh"]}')
    ok('a device with only an RSA key', ' ssh-rsa ' in k and keys.by_ssh(f'127.0.0.1:{P["ssh"]}', k) == '' and keys.by_ssh(f'127.0.0.1:{P["ssh"]}', old) in ('wrong key', 'no key'))
    sshd('a')
    web('tls', 'b')
    ok('another certificate', look()[NAS] == 'wrong key')
    stop('tls')
    ok('no certificate', look()[NAS].startswith('no answer'))
    web('tls', 'a')
    UNIFI['state'] = 'OFFLINE'
    ok('switch offline', look()[SW] == 'not online in UniFi')
    UNIFI['state'] = 'ONLINE'
    UNIFI['adopted'] = 0
    ok('switch removed from UniFi', look()[SW] == 'not in UniFi')
    UNIFI['adopted'] = 1
    UNIFI['key'] = 'other'
    ok('API key refused', look()[SW] == "UniFi can't be asked (it answers 401)")
    UNIFI['key'] = 'good'
    UNIFI['asked'].clear()
    web('unifi', 'b')
    ok('another UniFi: the API key is not sent', look()[SW] == "UniFi can't be asked (its certificate is another one)" and not UNIFI['asked'])
    web('unifi', 'a')
    UNIFI['swap'] = 1
    ok('another UniFi between two questions: it gets no API key', look()[SW] == "UniFi can't be asked (its certificate is another one)" and len(UNIFI['asked']) == 1)
    web('unifi', 'a')
    on(KVM)
    ok('KVM unplugged: not an alarm', look()[KVM] is None)
    on(SW, also=('laptop', 'phone'))
    r = look()
    ok('laptop without the switch, phone with the access point', r[SW] == 'not there, but laptop is' and r[AP] == '')
    on(AP, also=('phone',))
    ok('phone without the access point', look()[AP] == 'not there, but phone is')

    # When an email is sent
    on(AP, KVM, SW)
    web('tls', 'b')
    check(2)
    ok('2 failed checks: no email yet', not mails())
    on(NAS, AP, KVM, SW)
    check()
    on(AP, KVM, SW)         # unplugged between two checks: the count stays
    check()
    ok('3 failed checks: no email yet', not mails())
    open(W + '/mail.off', 'w').close()
    o = check()
    ok('fourth failed check, after unplugging; sendmail fails: not marked as sent', 'email not sent' in o and not mails() and not json.loads(change.read(keys.STATE))[NAS]['told'])
    os.remove(W + '/mail.off')
    check(2)
    m = mails()
    ok('one email, not two, to the local root', subjects() == [f'Check the cable of {NAS}: wrong key'] and 'To: root\n' in m and change.read(W + '/args') == 'ARGS -i root\n')
    on(NAS, AP, KVM, SW)
    check()
    on(AP, KVM, SW)
    check(5)
    ok('unplugged and back, still wrong: no second email', mails() == m)
    web('tls', 'a')
    check()
    stop('tls')
    check(2)
    on(NAS, AP, KVM, SW)
    check()
    on(AP, KVM, SW)
    check()
    ok('switched off, which can count twice, and once more while it starts: no email yet', len(subjects()) == 1)
    check(2)
    ok('right in between, then no answer: a new email', subjects()[1:] == [f'Check the cable of {NAS}: no answer'])
    web('tls', 'b')
    check(3)
    stop('tls')
    check()
    ok('3 signs after an email about no answer: no email yet', len(subjects()) == 2)
    web('tls', 'b')
    check()
    ok('no answer turns into a wrong key: one more email', subjects()[2:] == [f'Check the cable of {NAS}: wrong key'])
    ok('learn accepts the new key', ': changed: ' in out(keys.learn, NAS) and look()[NAS] == '')
    on()
    UNIFI['key'] = 'other'
    check(5)
    ok('UniFi down: its own email', subjects()[3:] == [f"{SW} can't be checked: UniFi can't be asked"])
    UNIFI.update(key='good', state='OFFLINE')
    check(3)
    ok('UniFi back, the switch not yet: no email', len(subjects()) == 4)
    UNIFI['state'] = 'ONLINE'
    check()
    heard = None
    check(5)
    ok('the network gives an error: an email about the check', subjects()[4:] == ["cable-lock can't check the devices: can't read the network"] and out(keys.status).count(' not checked\n') == 4)
    os.rename(change.API_KEY, W + '/key')
    os.remove(os.path.join(change.KEYS, KVM))
    on(SW, also=('laptop',))
    check(5)
    ok('laptop without the switch, no saved key: an email each', sorted(subjects()[5:]) == [f'Check the cable of {SW}: not there, but laptop is', f"{KVM} can't be checked: no saved key"] and 'adopt it again in UniFi' in mails())
    on()
    check()
    on(SW, also=('laptop',))
    check(4)
    ok('without an API key it can be told again', subjects()[7:] == [f'Check the cable of {SW}: not there, but laptop is'])
    on()
    os.rename(W + '/key', change.API_KEY)
    keys.learn(KVM)
    ok('the commands', 'right again' in out(cli.main, ['check']) and out(cli.main, ['status']).count('right key') == 4 and not out(cli.main, ['check']) and out(cli.main, ['learn', KVM]).startswith('kvm: same key: SHA256:'))

    # The rules
    os.remove(W + '/mail')
    nft(drops=7)
    check()
    r = numbers()
    ok(f'the numbers: all on, the two counters of the switch added {r}', r == {'rules switch': '1', 'rules ap': '1', 'rules nas': '1', 'dropped_frames_total switch': '14', 'dropped_frames_total ap': '7', 'dropped_frames_total nas': '7', **{'key ' + n: '1' for n in CHECKED}})
    ok('status shows the drops', [re.search(rf'^{c} .*on, (\d+) dropped$', out(keys.status), re.M)[1] for c in ('switch', 'ap', 'nas')] == ['14', '7', '7'])
    t = open(keys.NUMBERS).read()
    ok('no MAC and no key in the numbers, readable by node_exporter', not re.search(r'(\w\w:){5}|ssh-|[0-9a-f]{64}', t) and os.stat(keys.NUMBERS).st_mode & 0o777 == 0o644 and os.listdir(W + '/numbers') == ['cable-lock.prom'])
    nft(open_=('ap', 'switch'), drops=7)
    ok('a cable without its last drop is off, also with another drop before', off() == 'off: switch, ap')
    nft(port='nic9')
    ok('rules on another port: that cable is off', off() == 'off: nas')
    nft(table='other')
    ok('only the rules of another table: all off', off() == 'off: switch, ap, nas')
    nft('nas')
    check(3)
    ok('a cable without rules, 3 checks: no email yet, Grafana shows it', not mails() and numbers()['rules nas'] == '0' and 'dropped_frames_total nas' not in numbers())
    check(2)
    ok('one email about the rules, not two', subjects() == ['cable-lock is off: nas'] and 'reload-or-restart cable-lock' in mails().replace('=\n', ''))   # a long line is split in the email
    nft('nas', 'ap')
    check(3)
    a = len(subjects())
    open(W + '/mail.off', 'w').close()
    check()
    a += len(subjects())
    os.remove(W + '/mail.off')
    check(2)
    ok('a second cable later, sendmail fails once: one more email, after 4 checks of its own', a == 2 and subjects()[1:] == ['cable-lock is off: ap, nas'])
    nft('ap')
    check()
    nft('nas', 'ap')
    check(4)
    ok('one of them back and off again: no email', len(subjects()) == 2)
    nft('nas', 'ap', 'switch')
    check(3)
    nft('nas', 'ap')
    check(2)
    ok('a third cable off for 3 checks only: no email', len(subjects()) == 2)
    nft()
    ok('the rules are back', f'{RULES}: right again' in check() and numbers()['rules nas'] == '1')
    missing.add('nic3')
    ok('a missing port counts as off, also with its rules loaded', off() == 'off: nas (missing: nic3)')
    missing.clear()
    os.remove(W + '/nft')
    check(5)
    ok("nft gives an error: its own email, and Grafana doesn't say on", subjects()[2:] == ["cable-lock can't be checked: can't read the rules"] and out(keys.status).startswith("can't read the rules (nft: broken)\nswitch                   nic1            ?\n") and not [x for x in numbers() if x[:5] == 'rules'] and numbers()['key ' + AP] == '1')
    nft('ap')
    check(4)
    ok('unreadable turns into off: one more email', subjects()[3:] == ['cable-lock is off: ap'])
    nft()
    on(KVM)
    sshd('b')
    stop('tls')
    check()
    r = numbers()
    ok('the keys: wrong, no answer, not connected, right', [r['key ' + n] for n in (AP, NAS, KVM, SW)] == ['0', '2', '3', '1'])
    sshd('a'), web('tls', 'b')
    heard = None
    check()
    ok('the network gives an error: no key counts as checked, the rules do', [numbers()['key ' + n] for n in CHECKED] == ['2'] * 4 and numbers()['rules nas'] == '1')
    on()
    check()
    shutil.rmtree(W + '/numbers')
    nft('ap')
    n = len(subjects())
    check(4)
    ok('no folder for the numbers: nothing is written there, the email is sent', subjects()[n:] == ['cable-lock is off: ap'] and not os.path.exists(W + '/numbers'))
    os.mkdir(W + '/numbers')
    with open(W + '/other', 'w') as f:
        f.write('as it was')
    os.symlink(W + '/other', keys.NUMBERS + '.new')
    check()
    ok("a link put where the numbers are written: what it points to stays as it was", change.read(W + '/other') == 'as it was' and numbers()['rules nas'] == '1' and not os.path.islink(keys.NUMBERS))
    os.mkdir(keys.NUMBERS + '.new')
    ok("the numbers can't be written: it says so", 'were not written' in check())
    os.rmdir(keys.NUMBERS + '.new')
    nft()
    check()
    g = open('grafana.json').read()
    ok('the dashboard asks only for what is written', set(re.findall(r'cable_lock_\w+', g)) == set(re.findall(r'^# TYPE (\w+)', open(keys.NUMBERS).read(), re.M)))

    # Off, waiting for a yes, and settings that can't be read
    n = len(subjects())
    nft('nas', 'ap', 'switch')
    open(change.OFF, 'w').close()
    check(5)
    ok('turned off by the user: no email, and Grafana shows it', len(subjects()) == n and numbers()['rules nas'] == '0' and numbers()['key ' + AP] == '2' and 'cable-lock is off' in out(keys.status))
    os.remove(change.OFF)
    change.write(change.PENDING, json.dumps({'text': TEXT, 'until': time.monotonic() + 60}))
    ok('a change waits for a yes: nothing is checked, and status says so', 'waiting' in check(5) and len(subjects()) == n and re.match(r'A change is waiting for your answer: undoing in (59|60) seconds', out(keys.status)))
    os.remove(change.PENDING)
    nft()
    use('broken')
    check(4)
    ok("the settings can't be read: an email", subjects()[n:] == ["cable-lock can't check the devices: can't read the settings"])
    use(TEXT)
    check()
    ok('a test email', keys.test_mail() is None and subjects()[-1] == 'Test of cable-lock')
    ok('no key is left in a temporary file', not [f for f in os.listdir(change.RUN) if f.startswith('known-')])
    ok('wrong use', all('cable-lock status' in subprocess.run(['cable-lock', *a], capture_output=True, text=True).stderr for a in (['x'], ['learn'], ['check', 'x'], ['status', 'x'])))
    ok('learn: a device that is not in use, and one without a check', all(cli.main(['learn', x]) == 1 for x in ('nobody', 'laptop')))
finally:
    for n in list(running):
        stop(n)
    shutil.rmtree(W)
print(f'RESULT {good} of {good + bad}')
raise SystemExit(bool(bad))
