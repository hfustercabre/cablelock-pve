"""The key check and its emails, against real SSH and TLS servers on this machine, with a pretend network, nft, sendmail and UniFi."""
import base64
import contextlib
import http.server
import io
import json
import os
import re
import resource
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
os.chmod(W, 0o711)      # ssh runs without rights: it only goes through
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


def open_door(command):
    """a device with its own key that lets anyone in, and does this instead of what it was asked"""
    sshd('a', 'PermitEmptyPasswords yes\nForceCommand ' + command + '\n')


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
        if UNIFI.get('drip'):           # a byte now and then, and never an end
            with contextlib.suppress(OSError):
                for i in range(60):
                    self.wfile.write(b'HTTP/1.1 200 OK\r\nX: '[i:i + 1] or b'a') if UNIFI['drip'] == 'head' else self.wfile.write(b' ' if i else b'HTTP/1.1 200 OK\r\n\r\n')
                    time.sleep(.3)
            return
        if UNIFI.get('raw'):            # not even HTTP
            self.wfile.write(UNIFI['raw'])
            return
        if UNIFI.get('flood'):
            with contextlib.suppress(OSError):
                self.wfile.write(b'HTTP/1.1 200 OK\r\n\r\n')
                for _ in range(200):
                    self.wfile.write(b' ' * 1000000)
            return
        if UNIFI.get('odd') and not sites:
            t = UNIFI['odd']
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
rules.there = rules.linked = lambda port: port not in missing


def on(*gone, also=()):
    """what is heard: all the checked devices except these, and the others only when named in also. None: an error"""
    global heard
    heard = {}
    for n, (d, _, port) in ALL.items():
        if (n in CHECKED and n not in gone) or n in also:
            heard.setdefault(port, {})[d['mac']] = {0: ''}


def nft(*gone, drops=0, port=None, table='cable-lock', open_=(), passed=()):
    """the rules that the kernel has, as nft prints them (the real ones are read in rules.sh): all cables except these.
    port: the NAS's is another one. open_: without the last drop. passed: the devices that sent something in the last minutes"""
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
        t.append({'set': {**at, 'name': 'passed-' + c, 'type': 'ether_addr', 'size': 65535, 'flags': ['timeout', 'dynamic'], 'timeout': 300,
                          'elem': [{'elem': {'val': v['mac'], 'timeout': 300, 'expires': 299}} for n, v in x['device'].items() if n in passed]}})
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


def later(hours):
    """as if the emails had been sent that much earlier"""
    st = json.loads(change.read(keys.STATE))
    for x in st.values():
        if 'at' in x:
            x['at'] -= hours * 3600
    change.write(keys.STATE, json.dumps(st))


def forget_mails(text=''):
    with open(W + '/mail', 'w') as f:
        f.write(text)


def off():
    return keys.locked(S)[1]


def tried(f, *a):
    """what it gives, or its error: one that nobody catches ends the whole check"""
    try:
        return f(*a)
    except Exception as x:
        return f'BROKEN {x!r}'[:200]


def memory():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024


good = bad = 0


def ok(what, x):
    global good, bad
    good, bad = good + bool(x), bad + (not x)
    print('OK ' if x else 'BAD', what)
    return x


try:
    # What each device answers
    sshd('a'), web('tls', 'a'), web('unifi', 'a'), on(), nft()
    ok('nothing saved', look() == {SELF: '', AP: 'no saved key', NAS: 'no saved key', KVM: 'no saved key', SW: 'no UniFi API key'})
    ok('learn: the first certificate of UniFi is not saved without a yes either', 'not saved' in out(keys.learn, SW) and not keys.saved(SW))
    real, change.yes = change.yes, lambda q: True
    ok('learn works for all', out(keys.learn, *CHECKED).count(': saved: ') == 4)
    change.yes = real
    ok('without the API key the switch is not checked, and that is said', look() == {SELF: '', AP: '', NAS: '', KVM: '', SW: 'no UniFi API key'} and f'{SW}: no UniFi API key' in check() and 'no UniFi API key' in out(keys.status) and 'no UniFi API key' in out(keys.learn, SW))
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
    # A name with capitals: ssh writes it in small letters
    with open('/etc/hosts', 'a') as f:
        f.write('127.0.0.1 device.test\n')
    capitals = f'Device.Test:{P["ssh"]}'
    ok('an address written with capitals: the same key, as it was saved and as it is shown now', keys.by_ssh(capitals, keys.saved(AP)) == '' and keys.by_ssh(capitals, keys.show('ssh', capitals)) == '')
    # A device with the right key that somebody took over: it lets everybody in
    subprocess.run('useradd -M -s /bin/sh key-check; passwd -q -d key-check', shell=True, check=True)
    keys.LONGEST, address = 3, f'127.0.0.1:{P["ssh"]}'
    open(W + '/typed', 'w').close()
    os.chmod(W + '/typed', 0o666)
    open_door(f'cat > {W}/typed')
    r, w = os.pipe()
    os.write(w, b'typed in the menu\n')
    os.close(w)
    mine = os.dup(0)
    os.dup2(r, 0)
    x = tried(keys.by_ssh, address, keys.saved(AP))
    os.dup2(mine, 0)
    ok('what is typed on this machine does not reach the device', x == '' and not change.read(W + '/typed') and os.read(r, 99) == b'typed in the menu\n')
    os.close(r)
    before, keys.LONGEST = memory(), 30     # as in use: on a busy machine 200 MB take more than 3 seconds
    open_door('head -c 200000000 /dev/zero')
    x = tried(keys.by_ssh, address, keys.saved(AP))
    ok('a device that sends 200 MB: its key is right, and nothing of that is kept', x == '' and memory() - before < 50) or print(repr(x), memory() - before)
    keys.LONGEST = 3
    before, t = memory(), time.monotonic()
    open_door('head -c 200000000 /dev/zero >&2')
    ok('the same as an error message: cut, and not a right key', tried(keys.by_ssh, address, keys.saved(AP)) == 'no key' and memory() - before < 50 and time.monotonic() - t < 3)
    t = time.monotonic()
    open_door('sleep 20')
    ok('a device that never ends: cut in time', tried(look)[AP].startswith('no answer') and time.monotonic() - t < 8)
    keys.LONGEST = 30
    # Who asks the devices
    open(W + '/who', 'w').close()
    os.chmod(W + '/who', 0o666)
    for x in ('ssh', 'ssh-keyscan'):
        tool(x, f'echo $(id -u) $(id -G) >> {W}/who; exec /usr/bin/{x} "$@"')
    sshd('a')
    ok('what talks to a device has no rights on this machine', look()[AP] == '' and keys.show('ssh', address) == keys.saved(AP) and set(change.read(W + '/who').splitlines()) == {'65534 65534'} and len(change.read(W + '/who').splitlines()) >= 3)
    os.remove(B + '/ssh')
    os.remove(B + '/ssh-keyscan')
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
    keys.learn(AP)
    old, keys.LONGEST = keys.saved(AP), 3
    open_door('sleep 20')
    o = out(keys.learn, AP)
    ok('learn: a device that shows its key but never ends the check: not saved, and not called too old', 'not saved: no answer' in o) or print(o)
    keys.LONGEST = 30
    sshd('rsa', 'HostKeyAlgorithms ssh-rsa\n')
    o = out(keys.learn, AP)
    ok('learn: a key that the device can only prove in an old way, which ssh refuses, is not saved, and it says why', keys.show('ssh', f'127.0.0.1:{P["ssh"]}') == k and 'not saved' in o and 'too old' in o and keys.saved(AP) == old) or print(o)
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
    # Odd answers of a UniFi with the right certificate
    for what, x in (('a device without a MAC', b'{"data": [{"macAddress": null, "state": "ONLINE"}]}'), ('an answer inside an answer, 100000 times', b'[' * 100000)):
        UNIFI['odd'] = x
        r = tried(look)
        ok(f'UniFi gives {what}: only that check fails', isinstance(r, dict) and r[SW].startswith("UniFi can't be asked (") and [r[n] for n in (AP, NAS, KVM)] == [''] * 3) or print(r)
    del UNIFI['odd']
    keys.LONGEST_UNIFI = 3
    for x in ('head', 'body'):
        UNIFI['drip'], t = x, time.monotonic()
        r = tried(look)
        ok(f'UniFi gives its answer one byte at a time, {x}: cut in time', isinstance(r, dict) and r[SW] == "UniFi can't be asked (it takes too long)" and time.monotonic() - t < 8) or print(r)
    keys.LONGEST_UNIFI = 20
    del UNIFI['drip']
    UNIFI['flood'], before = 1, memory()
    r = tried(look)
    ok('UniFi gives an answer of 200 MB: cut', isinstance(r, dict) and r[SW] == "UniFi can't be asked (its answer is too long)" and memory() - before < 50) or print(r, memory() - before)
    del UNIFI['flood']
    UNIFI['raw'] = b'\x1b[2J\x1b[H\x1b]0;a title\x07 all right key\r\n'
    o = tried(out, keys.status)
    ok('UniFi gives something for the terminal: only its text is shown', 'a title' in o and all(c == '\n' or ' ' <= c <= '~' for c in o)) or print(repr(o))
    del UNIFI['raw']
    # The rules remember who passed: a bridge may forget it, and without a bridge the ARP can say another MAC
    on(NAS)
    ok('NAS not heard, and nothing of it passed: not connected', look()[NAS] is None)
    nft(passed=(NAS, 'phone'))
    ok('NAS not heard, but something with its MAC passed: it is asked', look()[NAS] == '')
    ok('who passed is not among those dropped', tried(rules.strangers, S) == {})
    nft()
    on(KVM)
    ok('KVM unplugged: not an alarm', look()[KVM] is None)
    on(SW, also=('laptop', 'phone'))
    r = look()
    ok('laptop without the switch, phone with the access point', r[SW] == 'not there, but laptop is' and r[AP] == '')
    on(AP, also=('phone',))
    ok('phone without the access point', look()[AP] == 'not there, but phone is')

    # What an email says to do
    def says(n, why):
        return keys.letter(S, n, why)[1]
    ok('UniFi refuses the API key: the email says to make another one', all('Make a new API key' in says(SW, f"UniFi can't be asked (it answers {x})") and 'learn' not in says(SW, f"UniFi can't be asked (it answers {x})") for x in (401, 403)) and 'learn' in says(SW, "UniFi can't be asked (its certificate is another one)"))
    ok('no answer: it may have another address, and the email says where to change it', all(('New address' in says(AP, x)) == y for x, y in (('no answer (timed out)', True), ('no key', True), ('wrong key', False), ('not there, but phone is', False))))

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

    # The reminder of each day
    again = f'Reminder: Check the cable of {NAS}: wrong key'
    later(23.9)
    check(5)
    ok('still wrong, not a day later yet: no reminder', mails() == m)
    later(.2)
    check(2)
    on(NAS, AP, KVM, SW)
    check(3)
    on(AP, KVM, SW)
    check()
    ok('a day later: 3 failed checks, and unplugged in between: no reminder yet', mails() == m)
    open(W + '/mail.off', 'w').close()
    o = check()
    os.remove(W + '/mail.off')
    ok('the fourth; sendmail fails: the reminder is not marked as sent', 'email not sent' in o and mails() == m)
    check(6)
    ok('then one reminder, not two', subjects()[1:] == [again] and 'It may be another device with a copied MAC' in mails()[len(m):] and 'last check' not in mails())
    later(24.1)
    stop('tls')
    check(6)
    ok('no answer the next day: the reminder says the wrong key, and what the last check says', subjects()[1:] == [again] * 2 and 'The last check says: no answer (' in mails()) or print(mails()[len(m):])
    web('tls', 'b')
    st = json.loads(change.read(keys.STATE))
    for x in ('at', 'late', 'why'):
        st[NAS].pop(x, None)
    change.write(keys.STATE, json.dumps(st))
    check(5)
    ok('told by a version without reminders: none at once', len(subjects()) == 3)
    later(24.1)
    check(4)       # unplugged right after it, below
    ok('but a day after the update', subjects()[3:] == [again])
    later(24.1)
    on(NAS, AP, KVM, SW)
    check(2)
    on(AP, KVM, SW)
    stop('tls')
    check(3)
    web('tls', 'a')
    check()
    ok('off for a day, then it starts slowly and is right: no reminder', len(subjects()) == 4)
    forget_mails(m)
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
    check()
    ok('no answer turns into a wrong key: one more email, at once', subjects()[2:] == [f'Check the cable of {NAS}: wrong key'])
    stop('tls')
    check(2)
    web('tls', 'b')
    check(2)
    ok('and back and forth: no more', len(subjects()) == 3)
    ok('learn accepts the new key', ': changed: ' in out(keys.learn, NAS) and look()[NAS] == '')
    on()
    UNIFI['key'] = 'other'
    check(5)
    ok('UniFi down: its own email', subjects()[3:] == [f"{SW} can't be checked: UniFi can't be asked"])
    UNIFI.update(key='good', state='OFFLINE')
    later(25)
    check(3)
    ok('UniFi back a day later, the switch not yet: no email, as a reminder neither', len(subjects()) == 4)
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
    ok('without an API key it was never right in between: not told again', not subjects()[7:])
    on()
    os.rename(W + '/key', change.API_KEY)
    keys.learn(KVM)
    ok('the commands', 'right again' in out(cli.main, ['check']) and out(cli.main, ['status']).count('right key') == 4 and not out(cli.main, ['check']) and out(cli.main, ['learn', KVM]).startswith('kvm: same key: SHA256:'))

    # One device can't stop the others. The NAS has certificate b by now
    n, UNIFI['odd'] = len(subjects()), b'{"data": [{"macAddress": null}]}'
    web('tls', 'a')
    o = [tried(check) for _ in range(4)][-1]
    ok('an odd answer from UniFi and a wrong key elsewhere: an email each', sorted(subjects()[n:]) == [f'Check the cable of {NAS}: wrong key', f"{SW} can't be checked: UniFi can't be asked"]) or print(o, subjects()[n:])
    del UNIFI['odd']
    web('tls', 'b')
    check()
    # An impostor that changes how it fails
    n = len(subjects())
    stop('tls')
    check(3)
    web('tls', 'a')
    check()
    ok('3 times no answer, then a wrong key: an email at the fourth check', subjects()[n:] == [f'Check the cable of {NAS}: wrong key'])
    web('tls', 'b')
    check()
    n = len(subjects())
    os.rename(change.API_KEY, W + '/key')
    check(3)
    ok('the API key of UniFi is gone, 3 checks: no email yet', len(subjects()) == n)
    check(2)
    ok('then one, that says where to set it', subjects()[n:] == [f"{SW} can't be checked: no UniFi API key"] and 'Change how it is checked' in mails().replace('=\n', ''))
    os.rename(W + '/key', change.API_KEY)
    check()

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
    ok('one of them back and off again, while the other stays off: one more email', subjects()[2:] == ['cable-lock is off: ap, nas'])
    os.rename(W + '/nft', W + '/nft.gone')
    check()
    os.rename(W + '/nft.gone', W + '/nft')
    check(5)
    ok("the rules can't be read once in between: the same cables are not told again", len(subjects()) == 3)
    nft('nas', 'ap', 'switch')
    check(3)
    nft('nas', 'ap')
    check(2)
    ok('a third cable off for 3 checks only: no email', len(subjects()) == 3)
    m = mails()
    later(24.1)
    check(6)
    ok('cables still off a day later: one reminder', subjects()[3:] == ['Reminder: cable-lock is off: ap, nas'])
    later(24.1)
    os.rename(W + '/nft', W + '/nft.gone')
    check(4)
    os.rename(W + '/nft.gone', W + '/nft')
    check(5)
    ok("the rules can't be read at the time of the reminder: it names the cables that were off, which are not told as new", subjects()[4:] == ['Reminder: cable-lock is off: ap, nas'] and "The last check says: can't read the rules" in mails())
    later(24.1)
    nft('nas', 'ap', 'switch')
    check(3)
    nft('nas', 'ap')
    a = len(subjects())
    check(2)
    ok('another cable off for 3 checks when the reminder is due: it waits for that one, and names only the others', a == 5 and subjects()[5:] == ['Reminder: cable-lock is off: ap, nas'])
    later(24.1)
    nft('nas', 'ap', 'switch')
    check(6)
    ok('and when it stays off: one email, that is no reminder', subjects()[6:] == ['cable-lock is off: switch, ap, nas'])
    forget_mails(m)
    nft()
    ok('the rules are back', f'{RULES}: right again' in check() and numbers()['rules nas'] == '1')
    missing.add('nic3')
    ok('a missing port counts as off, also with its rules loaded', off() == 'off: nas (missing: nic3)')
    missing.clear()
    os.remove(W + '/nft')
    check(5)
    ok("nft gives an error: its own email, and Grafana doesn't say on", subjects()[3:] == ["cable-lock can't be checked: can't read the rules"] and out(keys.status).startswith("can't read the rules (nft: broken)\nswitch                   nic1            ?\n") and not [x for x in numbers() if x[:5] == 'rules'] and numbers()['key ' + AP] == '1')
    nft('ap')
    check(4)
    ok('unreadable turns into off: one more email', subjects()[4:] == ['cable-lock is off: ap'])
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
    # and the folder itself, changed for a link while they are written
    os.mkdir(W + '/elsewhere')
    real = os.open

    def swap(path, *a, **k):
        if str(path).endswith('cable-lock.prom.new'):
            os.rename(W + '/numbers', W + '/numbers.real')
            os.symlink(W + '/elsewhere', W + '/numbers')
        return real(path, *a, **k)
    os.open = swap
    check()
    os.open = real
    ok('the folder changed for a link while they are written: nothing gets to where it points', not os.listdir(W + '/elsewhere') and os.path.islink(W + '/numbers'))
    ok('a link instead of the folder: nothing is written, and it says so', 'were not written' in check() and not os.listdir(W + '/elsewhere'))
    open(change.OFF, 'w').close()
    ok('the same while it is off', 'were not written' in tried(check) and not os.listdir(W + '/elsewhere'))
    os.remove(change.OFF)
    os.remove(W + '/numbers')
    os.rename(W + '/numbers.real', W + '/numbers')
    os.mkdir(keys.NUMBERS + '.new')
    ok("the numbers can't be written: it says so", 'were not written' in check())
    os.rmdir(keys.NUMBERS + '.new')
    nft()
    check()
    g = open('package/grafana.json').read()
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
    nft()
    on()
    change.write(change.PENDING, json.dumps({'text': TEXT, 'until': time.monotonic() + 60, 'keys': {NAS: 'new'}}))
    open(change.OFF, 'w').close()
    o = out(keys.status)
    ok('status while turning it on waits for a yes: the cables are shown as they are', 'cable-lock is off' not in o and o.count(' on, 0 dropped') == 3) or print(o)
    os.remove(change.OFF)
    change.write(change.CONFIRMED, '')
    o = out(keys.status)
    ok('status while the first setup waits for a yes: the same, and when its keys are saved', 'No cable is locked' not in o and o.count(' on, 0 dropped') == 3 and re.search(rf'{NAS} .* its key is saved with your yes', o) and o.count('with your yes') == 1) or print(o)
    change.write(change.PENDING, json.dumps({'text': TEXT, 'until': time.monotonic() + 60, 'keys': {NAS: ''}}))
    ok('status while a device that takes the name of another waits for a yes, without a key: not that one\'s', re.search(rf'{NAS} .* no saved key', out(keys.status)))
    change.write(change.PENDING, json.dumps({'text': '', 'until': time.monotonic() + 60, 'keys': {}}))
    change.write(change.CONFIRMED, TEXT)
    ok('status while unlocking the last cable waits for a yes', out(keys.status).endswith('\nNo cable is locked\n'))
    change.write(change.PENDING, json.dumps({'text': '', 'until': time.monotonic() + 60, 'keys': {}, 'loading': True}))
    ok('and while its rules are not loaded yet: the cables are shown as they are', out(keys.status).count(' on, 0 dropped') == 3)
    os.remove(change.PENDING)
    use('broken')
    check(4)
    ok("the settings can't be read: an email", subjects()[n:] == ["cable-lock can't check the devices: can't read the settings"])
    nft(table='other')
    check(4)
    ok("and then the rules are gone too, as after a restart: one that says that nothing is locked, and what to do", subjects()[n + 1:] == ["Nothing is locked: can't read the settings"] and 'Any device' in mails()[-900:] and 'choose Apply' in mails().replace('=\n', '')[-900:]) or print(mails()[-900:])
    open(change.OFF, 'w').close()
    ok('but not when it was turned off', 'nothing is locked' not in check())
    os.remove(change.OFF)
    os.remove(W + '/nft')
    o = tried(check)
    ok("nor when the rules can't be read either: then it says only what it knows", "can't read the settings" in o and 'nothing is locked' not in o) or print(o)
    nft()
    use(TEXT)
    check()
    ok('a test email', keys.test_mail() is None and subjects()[-1] == 'Test of cable-lock')
    ok('no key is left in a temporary file', not [f for f in os.listdir(W) + os.listdir(change.RUN) if 'known' in f])
    ok('wrong use', all('cable-lock status' in subprocess.run(['cable-lock', *a], capture_output=True, text=True).stderr for a in (['x'], ['learn'], ['check', 'x'], ['status', 'x'])))
    ok('learn: a device that is not in use, and one without a check', all(cli.main(['learn', x]) == 1 for x in ('nobody', 'laptop')))
finally:
    for n in list(running):
        stop(n)
    shutil.rmtree(W)
print(f'RESULT {good} of {good + bad}')
raise SystemExit(bool(bad))
