"""The menu and the guided setup, with real keys in a pretend terminal of 80 by 24.
Use: menu.py setup|change|windows|limits   the setup and replacing a device, every other change, two windows and what fails, or long lists and going back. With --show, prints the screens."""
import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time

import pyte

sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import change, settings     # noqa: E402

UP, DOWN, LEFT, RIGHT, ENTER, ESC = '\x1bOA', '\x1bOB', '\x1bOD', '\x1bOC', '\r', '\x1b'
SW, KVM, PC, X = '02:00:00:00:00:10', '02:00:00:00:00:20', '02:00:00:00:00:30', '02:00:00:00:00:66'
FILE, CONFIRMED = settings.FILE, '/var/lib/cable-lock/confirmed.toml'
good = bad = 0


def ok(what, x):
    global good, bad
    good, bad = good + bool(x), bad + (not x)
    print('OK ' if x else 'BAD', what)
    return x


def sh(c):
    return subprocess.run(c, shell=True, capture_output=True, text=True).stdout


def read(f):
    try:
        return open(f).read()
    except FileNotFoundError:
        return ''


# a pretend UniFi, that knows one device
UNIFI = f"""
import http.server, json, os, ssl
class W(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def do_GET(s):
        open('/tmp/k/asked', 'a').write(str(s.headers.get('X-API-KEY')) + '\\n')
        t = json.dumps({{'data': [{{'id': 's'}}] if s.path.split('?')[0].endswith('/sites') else [{{'macAddress': '{X}', 'state': 'ONLINE'}}]}}).encode()
        s.send_response(200 if s.headers.get('X-API-KEY') == 'good' and not os.path.exists('/tmp/k/refuse') else 401); s.send_header('Content-Length', str(len(t))); s.end_headers(); s.wfile.write(t)
h = http.server.ThreadingHTTPServer(('127.0.0.1', 8443), W)
c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); c.load_cert_chain('/tmp/k/u.crt', '/tmp/k/u.key')
h.socket = c.wrap_socket(h.socket, server_side=True); h.serve_forever()
"""


class Pretend(pyte.Screen):
    def scroll_up(self, n=1, **_):
        """several lines at once: real terminals know it, pyte doesn't"""
        y = self.cursor.y
        self.cursor.y = self.margins.bottom if self.margins else self.lines - 1
        for _ in range(n or 1):
            self.index()
        self.cursor.y = y

    def scroll_down(self, n=1, **_):
        y = self.cursor.y
        self.cursor.y = self.margins.top if self.margins else 0
        for _ in range(n or 1):
            self.reverse_index()
        self.cursor.y = y


pyte.Stream.csi = {**pyte.Stream.csi, 'S': 'scroll_up', 'T': 'scroll_down'}
pyte.Stream.events = pyte.Stream.events | {'scroll_up', 'scroll_down'}


class Terminal:
    # Not as xterm: pyte doesn't know its way of repeating a character, and would leave old text on the screen
    def __init__(self, columns=80, lines=24, command=('cable-lock',), **env):
        self.screen = Pretend(columns, lines)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if not self.pid:
            os.environ.update({'TERM': 'screen-256color', 'LANG': 'C', 'CABLE_LOCK_WAIT': '2'} | env)
            os.execvp(command[0], command)
        self.size(columns, lines)

    def size(self, columns, lines):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack('HHHH', lines, columns, 0, 0))
        self.screen.resize(lines, columns)
        os.kill(self.pid, signal.SIGWINCH)

    def read(self, seconds=.15):
        end = time.time() + seconds
        while time.time() < end:
            if select.select([self.fd], [], [], .05)[0]:
                try:
                    self.stream.feed(os.read(self.fd, 65536))
                except OSError:
                    return

    def text(self):
        return '\n'.join(l.rstrip() for l in self.screen.display)

    def see(self, text, seconds=12):
        """waits until the screen has this text"""
        end = time.time() + seconds
        while text not in self.text():
            if time.time() > end:
                print(self.text())
                raise SystemExit(f'BAD never seen: {text}')
            self.read()
        self.read(.05)
        if '--show' in sys.argv:
            print(self.text(), '\n' + '=' * 80)

    def press(self, *keys):
        for k in keys:
            os.write(self.fd, k.encode())
            self.read(.12)

    def type(self, text):
        self.press('\x15', text, ENTER)

    def go(self, text):
        """moves the choice down to the line with this text"""
        for _ in range(40):
            self.read(.05)
            if any(text in l and self.screen.buffer[y][x].reverse for y, l in enumerate(self.screen.display) for x in [l.find(text)] if x >= 0):
                return
            self.press(DOWN)
        print(self.text())
        raise SystemExit(f'BAD can not be chosen: {text}')

    def on(self, line='Continue'):
        """goes on to the next question"""
        self.go(line)
        self.press(ENTER)

    def apply(self):
        """in the menu: the list of what will be applied"""
        self.on('Apply ')

    def ended(self):
        end = time.time() + 5
        while time.time() < end:
            self.read(.05)
            if os.waitpid(self.pid, os.WNOHANG)[0]:
                return True
        return False


# Two ports of a bridge with VLANs, and one without a bridge. Outside: a switch with a KVM behind it, and a computer
sh('''ip netns add outside; ip netns exec outside sysctl -qw net.ipv6.conf.default.disable_ipv6=1 net.ipv4.conf.all.arp_ignore=1; systemctl stop ssh
ip link add vmbr1 type bridge vlan_filtering 1; ip link set vmbr1 up; ip addr add 192.0.2.1/24 dev vmbr1
for p in nic1 nic2; do ip link add $p type veth peer name c-$p netns outside; ip link set $p master vmbr1; ip link set $p up; ip -n outside link set c-$p up; bridge vlan add vid 2-4094 dev $p; done
ip link add nic3 type veth peer name c-nic3 netns outside; ip link set nic3 up
bridge vlan add vid 20 dev vmbr1 self; ip link add link vmbr1 name vmbr1.20 type vlan id 20; ip link set vmbr1.20 up; ip addr add 198.51.100.1/24 dev vmbr1.20
ip link add bond0 type bond; ip link add nic4 type veth peer name c-nic4 netns outside; ip link set nic4 down; ip link set nic4 master bond0''')
# a real SSH server at the KVM's address
sh(f'''ip netns exec outside true; ip -n outside link add kvm link c-nic1 address {KVM} type macvlan mode bridge; ip -n outside addr add 192.0.2.20/24 dev kvm; ip -n outside link set kvm up; ip -n outside link set lo up
mkdir -p /run/sshd /tmp/k; ssh-keygen -q -t ed25519 -N '' -f /tmp/k/key; printf 'HostKey /tmp/k/key\\nPidFile none\\nUsePAM no\\nPerSourcePenalties no\\n' > /tmp/k/conf; ip netns exec outside /usr/sbin/sshd -f /tmp/k/conf''')


def talk(port, mac, vlan=0, ip='192.0.2.50'):
    """yes if a device with this MAC gets an answer from this machine"""
    n = int(time.time() * 1000) % 100000
    base = f'x{n}'
    sh(f'ip -n outside link add {base} link c-{port} address {mac} type macvlan mode bridge; ip -n outside link set {base} up')
    dev = base
    if vlan:
        dev = f'y{n}'
        sh(f'ip -n outside link add {dev} link {base} type vlan id {vlan}; ip -n outside link set {dev} up')
    sh(f'ip -n outside addr add {ip}/24 dev {dev}; ip neigh flush all')
    r = subprocess.run(['ip', 'netns', 'exec', 'outside', 'ping', '-c1', '-W.5', '-q', '-I', dev, '198.51.100.1' if vlan == 20 else '192.0.2.1'], capture_output=True).returncode == 0
    sh(f'ip -n outside link del {base}')
    return r


talk('nic1', SW)
talk('nic1', PC, 20, '198.51.100.30')
sh('ip netns exec outside ping -c1 -W1 -I kvm 192.0.2.1')
fingerprint = sh('ssh-keygen -lf /tmp/k/key').split()[1]

def name_of(t):
    """the device whose key is being asked for"""
    return next(l for l in t.text().splitlines() if 'show that' in l).split('How can ')[1].split()[0]


def setup():
    """the guided setup, and replacing a device"""
    t = Terminal()
    t.see('Which ports do you want to lock?')
    t.press(ESC)
    t.see('Leave the setup?')
    t.press('y')
    ok('setup: Esc and y leave it, with nothing saved', t.ended() and not read(FILE))
    t = Terminal()
    t.see('Which ports do you want to lock?')
    t.go('nic1')
    t.press(ENTER)
    t.on()
    t.see('A name for this cable')
    t.type('quick')
    t.see('Which devices belong on quick?')
    ok('setup: q is a letter where something is typed, and a key where something is chosen', '↑↓ - move   Enter - choose   Esc - back   q - cancel' in t.text())
    t.press('q')
    t.see('Leave the setup?')
    t.press('q', 'n')
    t.see('Which devices belong on quick?')
    t.size(70, 20)
    t.see('Make this window bigger')
    t.press('q')
    t.read(.5)
    t.size(80, 24)
    t.read(1)
    ok('setup: q in a window too small to show the question does nothing', 'Leave the setup?' not in t.text())
    t.press('q')
    t.see('Leave the setup?')
    t.press('y')
    ok('setup: q and y leave it from the middle, with nothing saved', t.ended() and not read(FILE))
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('Which ports do you want to lock?')
    ok('setup: the last line has each key, a separator and what it does', '↑↓ - move   Enter - choose   q - cancel' in t.text())
    ok('setup: the ports, the one of Proxmox, and what is not supported', all(x in t.text() for x in ('nic1', 'you manage Proxmox through this one', 'in a bond: not supported')))
    t.press(RIGHT, LEFT)
    t.see('Choose at least one port to continue.')
    ok('setup: left and right do nothing', 'Which ports do you want to lock?' in t.text() and '[x]' not in t.text())
    seen = []
    for how in ('down', 'up'):
        sh(f'ip -n outside link set c-nic2 {how}')
        t.read(4)
        seen.append(next(l for l in t.text().splitlines() if 'nic2' in l).split()[-1])
    ok('setup: a cable that is unplugged, and back, is seen without a key: so its port is found', seen == ['cable', 'devices']) or print(seen)
    t.go('nic1')
    t.press(ENTER)
    t.see('Continue with 1 port')
    t.press(ESC)
    t.see('Leave the setup?')
    t.press('n')
    t.see('Continue with 1 port')
    ok('setup: Enter chooses, and Esc on the first screen asks before leaving', '[x] nic1' in t.text())
    t.on()
    t.see('A name for this cable')
    t.type('bad name')
    t.see('a name has 1 to 24')
    t.type('switch')
    t.see('Which devices belong on switch?')
    ok('setup: the devices seen, with their address and VLAN', all(x in t.text() for x in (SW, f'{KVM}  192.0.2.20', PC, 'VLAN 20')))
    t.go(SW)
    t.press(' ')
    t.go(KVM)
    t.press(' ')
    t.go(PC)
    t.press(ENTER, RIGHT, LEFT)
    t.see('Continue with 3 devices')
    t.on()
    for mac, name in sorted(((SW, 'sw'), (KVM, 'kvm'), (PC, 'pc')), key=lambda x: 0) and [(None, None)] * 3:
        t.see('A name for this device.')
        line = next(l for l in t.text().splitlines() if '02:00' in l)
        t.type({SW: 'sw', KVM: 'kvm', PC: 'pc'}[line.split('│')[1].split()[0]])
        t.read(.2)
    t.see('Who may use each VLAN of nic1?')
    ok('setup: who may use each VLAN', 'only pc' in t.text() and 'untagged' in t.text())
    t.go('Another VLAN')
    t.press(ENTER)
    t.see('Which VLAN may anyone use?')
    t.type('90')
    t.see('VLAN 90')
    ok('setup: a VLAN for anyone', 'VLAN 90    anyone' in t.text())
    t.on()
    for _ in range(3):
        t.see('show that it is itself?', 20)
        name = last = name_of(t)
        if name == 'kvm':
            t.go('SSH key at 192.0.2.20:22')
            t.press(ENTER)
            t.see('kvm shows its SSH key')
            ok('setup: the key is shown before it is trusted', fingerprint in t.text().replace('\n', '').replace(' ', '').replace('│', '') or fingerprint[:40] in t.text())
            t.press(ENTER)
        else:
            t.go('No key: only its MAC')
            t.press(ENTER)
        t.read(.3)
    t.see('Send a test email?')
    t.press(ESC)
    t.see(f'How can {last} show that', 20)
    t.press(ESC)
    t.see('show that it is itself?', 20)
    first = name_of(t)
    t.press(ESC)
    t.see('show that it is itself?', 20)
    t.press(ESC)
    t.see('Who may use each VLAN of nic1?')
    ok('setup: back over the keys, one device at a time, to the VLANs', first != last)
    t.on()
    for _ in range(3):
        t.see('show that it is itself?', 20)
        if name_of(t) == 'kvm':
            t.go('SSH key at 192.0.2.20:22')
            t.press(ENTER)
            t.see('kvm shows its SSH key')
            t.press(ENTER)
        else:
            t.go('No key: only its MAC')
            t.press(ENTER)
        t.read(.3)
    t.see('Send a test email?')
    t.press(ENTER)
    t.see('Sent. Look at your inbox.')
    ok('setup: the test email', 'Subject: Test of cable-lock' in read('/tmp/mail'))
    t.press(ENTER)
    t.see('These changes will be applied')
    ok('setup: nothing is saved before Apply', not read(FILE) and not read(CONFIRMED) and 'cable-lock' not in sh('nft list tables') and sh('ls /etc/cable-lock /var/lib/cable-lock 2>/dev/null').strip() == '/etc/cable-lock:')
    t.press(RIGHT, ' ', 'q')
    t.see('Leave the setup?')
    t.press('n')
    t.see('These changes will be applied')
    t.press(ENTER)
    t.see('Does everything still work?')
    t.see('Undoing in 0:')
    ok('setup: the new rules are in use during the countdown', not talk('nic1', X) and talk('nic1', SW))
    top = t.text().splitlines()[0]
    ok('countdown: the same for y and n', all(x in t.text() for x in ('y - yes, keep them', 'n - no, undo them now', 'y - yes   n - no')))
    ok('countdown: the top line says what it waits for', 'waiting for your yes' in top and 'not' not in top)
    t.press(ENTER, ' ', 'q', LEFT, RIGHT, ESC)
    t.read(.5)
    ok('countdown: only y and n are an answer', 'Does everything still work?' in t.text() and not read(CONFIRMED))
    t.press('y')
    t.see('all cables on')
    want = {'cable': {'switch': {'port': 'nic1', 'open_vlans': [90], 'device': {
        'sw': {'mac': SW, 'vlans': [0], 'check': 'none'}, 'kvm': {'mac': KVM, 'vlans': [0], 'check': 'ssh', 'address': '192.0.2.20:22'}, 'pc': {'mac': PC, 'vlans': [20], 'check': 'none'}}}}}
    got = settings.parse(read(FILE))
    ok('setup: settings.toml as chosen', got == want and read(CONFIRMED) == read(FILE)) or print(got)
    ok('setup: the key of the KVM is saved', '192.0.2.20 ssh-ed25519' in read('/etc/cable-lock/keys/kvm') and sh('ls /etc/cable-lock/keys').split() == ['kvm'])
    t.see('right key')
    ok('menu: the cable, its devices and their keys', all(x in t.text() for x in ('switch', 'nic1   on', 'MAC only', 'VLAN 90', '○')))

    # Replace a device: the new one was blocked, and is in the list
    talk('nic1', X)
    t.press(ENTER)
    t.go('sw ')
    t.press(ENTER)
    t.go('Replace it')
    t.press(ENTER)
    t.see('takes the place of sw')
    ok('replace: a device that was blocked is in the list', X in t.text() and KVM not in t.text())
    t.go(X)
    t.press(ENTER)
    t.see('show that it is itself?', 20)
    t.go('No key')
    t.press(ENTER)
    t.see(f'MAC      {X}')
    t.press(ESC, LEFT)
    t.see('1 change not applied')
    before = read(FILE)
    t.press('q')
    t.see('Leave without applying')
    t.press('y')
    ok('left without Apply: nothing changed', t.ended() and read(FILE) == before == read(CONFIRMED) and talk('nic1', SW) and not talk('nic1', X))
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('right key')


    def replace(t):
        t.press(ENTER)
        t.go('sw ')
        t.press(ENTER)
        t.go('Replace it')
        t.press(ENTER)
        t.see('takes the place of sw')
        t.go(X)
        t.press(ENTER)
        t.see('show that it is itself?', 20)
        t.go('No key')
        t.press(ENTER)
        t.see(f'MAC      {X}')
        t.press(ESC, LEFT)
        t.apply()
        t.see(f'sw: MAC {SW} to')
        t.press(ENTER)
        t.see('Does everything still work?')


    replace(t)
    t.press('n')
    t.see('Undone: the earlier rules are back.')
    ok('answered no in the menu: earlier rules, the change is still there', talk('nic1', SW) and not talk('nic1', X) and read(FILE) == before)
    t.press(ENTER)
    t.see('1 change not applied')
    t.apply()
    t.press(ENTER)
    t.see('Does everything still work?')
    os.kill(t.pid, signal.SIGKILL)
    t.ended()
    t = Terminal()
    t.see('Does everything still work?')
    ok('opened again during the countdown: the question', 'Undoing in' in t.text())
    t.press('y')
    t.see('all cables on')
    ok('replace: new MAC passes, old one dropped', talk('nic1', X) and not talk('nic1', SW) and X in read(FILE))


def locked():
    """a cable that is locked already"""
    os.makedirs('/etc/cable-lock/keys', exist_ok=True)
    os.makedirs('/var/lib/cable-lock', exist_ok=True)
    text = settings.text({'cable': {'switch': {'port': 'nic1', 'open_vlans': [90], 'device': {
        'sw': {'mac': X, 'vlans': [0], 'check': 'none'}, 'kvm': {'mac': KVM, 'vlans': [0], 'check': 'ssh', 'address': '192.0.2.20:22'}}}}})
    for f in (FILE, CONFIRMED):
        with open(f, 'w') as o:
            o.write(text)
    with open('/etc/cable-lock/keys/kvm', 'w') as o:
        o.write('192.0.2.20 ' + ' '.join(read('/tmp/k/key.pub').split()[:2]) + '\n')
    sh('systemctl restart cable-lock')


def changes():
    """every other change"""
    locked()
    t = Terminal()

    # Names and keys need no countdown, and the key goes with the name
    t.see('right key')
    t.press(ENTER)
    t.go('kvm ')
    t.press(ENTER)
    t.go('Rename')
    t.press(ENTER)
    t.see('Now: kvm')
    t.type('sw')
    t.see('Another device has this name')
    t.type('console')
    t.see('console')
    t.see('Key      not applied')
    ok('behind: a device without a key check is not offered', 'Rename' in t.text() and 'Behind which' not in t.text())
    t.press(ESC)
    t.go('sw ')
    t.press(ENTER)
    t.go('Behind which')
    t.press(ENTER)
    t.go('console')
    t.press(ENTER)
    t.see('Behind   console')
    ok('outside the setup there is nothing to cancel', 'cancel' not in t.text())
    t.press(ESC, LEFT)
    t.apply()
    t.see('No rule changes: they are saved at once.')
    ok('rename: said as such', 'switch: rename kvm to console' in t.text() and 'sw: behind console' in t.text())
    t.press(ENTER)
    t.see('right key')
    ok('rename: saved without a countdown, with its key', sh('ls /etc/cable-lock/keys').split() == ['console'] and 'device.console' in read(CONFIRMED))

    # Another device on the cable, of which only an IPv6 address is known, then its VLANs
    new = '02:00:00:00:00:79'
    talk('nic1', new, 90)
    sh(f'sysctl -qw net.ipv6.conf.vmbr1.disable_ipv6=0; ip -6 neigh replace fe80::79 lladdr {new} dev vmbr1 nud stale')
    t.press(ENTER)
    t.go('Add a device')
    t.press(ENTER)
    t.see('Which device may use switch?')
    t.go(new)
    t.press(ENTER)
    t.see('Name: device-1')
    t.type('tablet')
    t.see('show that it is itself?', 20)
    ok('a device with only an IPv6 address: not called one that does not answer', 'fe80::79' in t.text() and 'Only its IPv6 address is known' in t.text() and 'Nothing answered' not in t.text()) or print(t.text())
    t.go('Ask at another address')
    t.press(ENTER)
    t.see('Its address, with a port')
    ok('and that address is not offered to ask at', 'Address: _' in t.text()) or print(t.text())
    t.press(ESC)
    t.go('No key')
    t.press(ENTER)
    t.go('tablet')
    t.press(ENTER)
    t.go('Change its VLANs')
    t.press(ENTER)
    t.see('0 is untagged. Several')
    t.type('0, 20')
    t.see('Network  untagged, 20')
    t.press(ESC, LEFT)
    t.apply()
    t.see('switch: add tablet')
    t.press(ENTER)
    t.see('Does everything still work?')
    ok('a device added from the menu: it passes on the VLANs it was given', talk('nic1', new) and talk('nic1', new, 20, '198.51.100.79'))
    t.press('y')
    t.see('all cables on')
    ok('and is saved with them', settings.parse(read(FILE))['cable']['switch']['device'].get('tablet') == {'mac': new, 'vlans': [0, 20], 'check': 'none'})
    n = read('/tmp/mail').count('Subject: Test of cable-lock')
    t.go('Test email')
    t.press(ENTER)
    t.see('Sent. Look at your inbox.')
    ok('the test email from the menu', read('/tmp/mail').count('Subject: Test of cable-lock') == n + 1)
    t.press(ENTER)

    # Lock another port from the menu, with a device typed by hand
    t.go('nic3')
    t.see('not locked')
    t.press(ENTER, ENTER)
    t.see('A name for this cable')
    ok('one port locked from the menu: only the steps that come', '4 Apply' in t.text() and '> 1 Devices' in t.text() and 'Test email' not in t.text()) or print(t.text())
    t.type('desk')
    t.see('Which devices belong on desk?')
    t.go('Add one by its MAC')
    t.press(ENTER)
    t.see('The MAC address is on')
    t.type('nonsense')
    t.see('not a MAC address')
    t.type('02-00-00-00-00-77')
    t.see('On which VLAN?')
    t.type('0, 20')
    t.see('02:00:00:00:00:77')
    t.on()
    t.see('A name for this device.')
    t.press(ENTER)
    t.see('Who may use each VLAN of nic3?')
    t.on()
    t.see('show that it is itself?')
    t.press(ENTER)
    t.see('Its address, with a port')
    t.type('192.0.2.99:1')
    t.see('Nothing answered at 192.0.2.99:1')
    t.go('No key')
    t.press(ENTER)
    t.see('Apply 2 changes')
    t.apply()
    t.see('desk: add device-1, 02:00:00:00:00:77, untagged')
    t.press(ENTER)
    t.see('Does everything still work?')
    t.press('y')
    t.see('all cables on')
    ok('a port locked from the menu', settings.parse(read(FILE))['cable']['desk'] == {'port': 'nic3', 'open_vlans': [], 'device': {'device-1': {'mac': '02:00:00:00:00:77', 'vlans': [0, 20], 'check': 'none'}}})

    # What the settings don't allow, unlocking, off and on
    t.go('desk')
    t.press(ENTER)
    t.go('device-1')
    t.press(ENTER)
    t.go('Remove')
    t.press(ENTER)
    t.see('Remove device-1?')
    t.press('y')
    t.see('nobody could use this cable')
    t.press(ENTER, ESC)
    t.go('Unlock this cable')
    t.press(ENTER)
    t.see('Unlock desk?')
    t.press('y')
    t.see('1 change not applied')
    t.apply()
    t.see('desk: unlock nic3')
    t.press(ENTER)
    t.see('Does everything still work?')
    t.press('y')
    t.see('all cables on')
    ok('a cable unlocked', list(settings.parse(read(FILE))['cable']) == ['switch'])
    t.go('Turn off')
    t.press(ENTER)
    t.see('Turn cable-lock off?')
    t.press(ENTER, 'n')
    t.see('all cables on')
    t.press(ENTER)
    t.see('Turn cable-lock off?')
    t.press('y')
    t.see('○ off')
    ok('turned off: open', talk('nic1', SW))
    t.go('Turn on')
    t.press(ENTER)
    t.see('Does everything still work?')
    t.press('y')
    t.see('all cables on')
    ok('turned on: locked', not talk('nic1', SW) and talk('nic1', X))

    # A device that can prove its key only in an old way, which ssh refuses
    sh('''ssh-keygen -q -t rsa -N "" -f /tmp/k/rsa; printf 'HostKey /tmp/k/rsa\\nHostKeyAlgorithms ssh-rsa\\nPidFile none\\nUsePAM no\\nPerSourcePenalties no\\n' > /tmp/k/old
pkill -x sshd; sleep .3; ip netns exec outside /usr/sbin/sshd -f /tmp/k/old; ip netns exec outside ping -c1 -W1 -I kvm 192.0.2.1''')
    t.go('switch')
    t.press(ENTER)
    t.go('console ')
    t.press(ENTER)
    t.go('Accept the key')
    t.press(ENTER)
    t.see('No key:', 20)
    ok('the key it shows now: not taken when ssh can not confirm it, and it says so', 'too old' in t.text()) or print(t.text())
    t.press(ENTER)
    t.go('Change how it')
    t.press(ENTER)
    t.see('show that it is itself?', 20)
    ok('how to check it: the same, in place of no answer', 'too old' in ' '.join(l.split('│')[-1].strip() for l in t.text().splitlines()) and 'Nothing answered' not in t.text() and 'SSH key at' not in t.text()) or print(t.text())
    t.press(ESC, ESC, LEFT)

    # Another key, another name for the cable, another open VLAN
    sh(f'rm /tmp/k/key*; ssh-keygen -q -t ed25519 -N "" -f /tmp/k/key; pkill -x sshd; sleep .3; ip netns exec outside /usr/sbin/sshd -f /tmp/k/conf; ip netns exec outside ping -c1 -W1 -I kvm 192.0.2.1')
    old = read('/etc/cable-lock/keys/console')
    t.go('switch')
    t.press(ENTER)
    t.go('console ')
    t.press(ENTER)
    t.go('Accept the key')
    t.press(ENTER)
    t.see('console shows its SSH key', 20)
    t.press(ENTER)
    t.see('Key      not applied')
    t.press(ESC)
    t.go('Rename')
    t.press(ENTER)
    t.type('rack')
    t.see('rack   nic1')
    t.go('VLAN 90')
    t.press(ENTER)
    t.see('Who may use each VLAN of nic1?')
    t.go('VLAN 90')
    t.press(' ')
    t.see('VLAN 90    nobody')
    t.on('Done')
    t.see('nothing')
    t.press(LEFT)
    t.apply()
    t.see('console: new key')
    ok('a new key, the name of the cable and a VLAN: said before applying', 'switch: rename to rack' in t.text() and 'rack: VLAN 90 only for its devices' in t.text())
    t.press(ENTER)
    t.see('Does everything still work?')
    ok('the new key is not saved before the yes', read('/etc/cable-lock/keys/console') == old)
    t.press('y')
    t.see('all cables on')
    s = settings.parse(read(FILE))['cable']
    ok('and in use after it', list(s) == ['rack'] and s['rack']['open_vlans'] == [] and read('/etc/cable-lock/keys/console') not in ('', old))

    # UniFi: a saved API key that it no longer accepts
    sh('openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=u -keyout /tmp/k/u.key -out /tmp/k/u.crt')
    web = subprocess.Popen([sys.executable, '-c', UNIFI], stderr=subprocess.DEVNULL)
    with open('/etc/cable-lock/unifi-api-key', 'w') as o:
        o.write('revoked\n')
    t.press(LEFT)
    t.go('rack')
    t.press(ENTER)
    t.go('sw ')
    t.press(ENTER)
    t.go('Change how it')
    t.press(ENTER)
    for asks in ('twice', None, True):
        t.see('show that it is itself?', 20)
        t.go('UniFi says')
        t.press(ENTER)
        t.see('The address of UniFi')
        if asks == 'twice':         # the second Enter is there before the certificate
            os.write(t.fd, b'\x15127.0.0.1:8443\r\r')
            t.read(2)
            ok('UniFi: an Enter typed before its certificate is shown does not trust it', 'UniFi shows its certificate' in t.text() and not read('/tmp/k/asked'))
            t.press(ESC)
            continue
        t.type('127.0.0.1:8443')
        if asks is None:
            t.see('UniFi shows its certificate')
            t.press(ESC)
            t.see('show that it is itself?', 20)
            ok('UniFi: a certificate that is not trusted gets no API key', not read('/tmp/k/asked'))
        else:
            t.see('UniFi shows its certificate')
            t.press(ENTER)
            t.see('it answers 401', 20)
            ok('UniFi: a refused API key is said in words', "UniFi doesn't accept this API key." in t.text())
            t.press(ENTER)
            t.see('An API key of UniFi')
            t.press(ESC)
            t.see('show that it is itself?', 20)
            t.go('UniFi says')
            t.press(ENTER)
            t.see('The address of UniFi')
            t.type('127.0.0.1:8443')
            t.see('An API key of UniFi', 20)        # its certificate, trusted before, isn't asked about again
            t.press('good')
            t.see('••••')
            ok('UniFi: a refused API key is asked for again at once, and never shown', 'good' not in t.text())
            t.press(ENTER)
    t.see('unifi at 127.0.0.1:8443', 20)
    ok('UniFi: the API key goes to the certificate trusted before, without asking again', set(read('/tmp/k/asked').split()) == {'revoked', 'good'})
    t.press(ESC, LEFT)
    t.apply()
    t.see('A new UniFi API key')
    t.press(ENTER)
    t.see('all cables on')
    ok('UniFi: saved with its key, for root only', read('/etc/cable-lock/unifi-api-key') == 'good\n' and os.stat('/etc/cable-lock/unifi-api-key').st_mode & 0o777 == 0o600)
    os.remove('/etc/cable-lock/unifi-api-key')
    for pending in (False, True):           # one that waits for Apply since before stays
        if pending:
            t.press(LEFT)
            t.go('rack')
            t.press(ENTER)
            t.go('sw ')
            t.press(ENTER)
            t.go('Change how it')
            t.press(ENTER)
            t.see('show that it is itself?')
            t.go('UniFi says')
            t.press(ENTER)
            t.see('The address of UniFi')
            t.type('127.0.0.1:8443')
            t.see('An API key of UniFi')
            t.type('good')
            t.see('1 change not applied', 20)
            open('/tmp/k/refuse', 'w').close()
            t.press(ESC)
        t.press(LEFT)
        t.go('nic2')
        t.press(ENTER)
        t.go('Lock it')
        t.press(ENTER)
        t.see('A name for this cable')
        t.press(ENTER)
        t.see('Which devices belong on nic2?')
        t.go('Add one by its MAC')
        t.press(ENTER)
        t.see('The MAC address is on')
        t.type('02-00-00-00-00-78')
        t.see('On which VLAN?')
        t.type('0')
        t.see('02:00:00:00:00:78')
        t.on()
        t.see('A name for this device.')
        t.press(ENTER)
        t.see('Who may use each VLAN of nic2?')
        t.on()
        t.see('show that it is itself?')
        t.go('UniFi says')
        t.press(ENTER)
        t.see('The address of UniFi')
        t.type('127.0.0.1:8443')
        if not pending:
            t.see('An API key of UniFi')
            t.type('good')
        t.see('it answers 401' if pending else 'not in UniFi', 20)
        t.press(ENTER)
        if pending:
            t.see('An API key of UniFi')
            t.press(ESC)
        t.see('show that it is itself?')
        t.press('q', 'y')
        t.see('q - quit')
        ok('UniFi: an API key ' + ('that waited before is still there after cancelling another port' if pending else 'typed for a port that is not locked in the end is forgotten'), ('Apply 1 change' in t.text()) == pending) or print(t.text())
    t.apply()
    t.see('A new UniFi API key')
    t.press(ENTER)
    t.see('all cables on')
    os.remove('/tmp/k/refuse')
    os.remove('/etc/cable-lock/unifi-api-key')
    t.press(LEFT)
    t.go('rack')
    t.press(ENTER)
    t.go('sw ')
    t.press(ENTER)
    for how in ('UniFi says', 'No key'):
        t.go('Change how it')
        t.press(ENTER)
        t.see('show that it is itself?', 20)
        t.go(how)
        t.press(ENTER)
        if how == 'UniFi says':
            t.see('The address of UniFi')
            t.type('127.0.0.1:8443')
            t.see('An API key of UniFi')
            t.type('good')
            t.see('1 change not applied', 20)
    t.see('Change how it')
    t.press(ESC, LEFT)
    t.apply()
    t.see('sw: MAC only')
    ok('UniFi: an API key that no device needs in the end is not among the changes', 'API key' not in t.text())
    t.press(ENTER)
    t.see('all cables on')
    ok('nor saved', not read('/etc/cable-lock/unifi-api-key'))
    web.kill()

    # Two windows
    def add_vlan(w, v):
        w.press(LEFT)
        w.go('rack')
        w.press(ENTER)
        w.go('nothing' if v == 91 else 'VLAN 91')
        w.press(ENTER)
        w.see('Who may use each VLAN')
        w.go('Another VLAN')
        w.press(ENTER)
        w.type(str(v))
        w.see(f'VLAN {v}')
        w.on('Done')
        w.see('Apply 1 change')
        w.press(LEFT)
    other = Terminal(CABLE_LOCK_SECONDS='30')
    other.see('all cables on')
    add_vlan(t, 91)
    t.apply()
    t.press(ENTER)
    t.see('Does everything still work?')
    other.see('Does everything still work?')
    t.press('y')
    t.see('all cables on')
    other.see('It was confirmed in another window.')
    ok('two windows: the other one says that it was confirmed', True)
    other.press(ENTER)
    other.see('all cables on')
    add_vlan(other, 92)
    text = read(FILE).replace('[91]', '[91, 93]')
    for f in (FILE, CONFIRMED):
        with open(f, 'w') as o:
            o.write(text)
    other.apply()
    other.see('The settings were changed in another window.')
    ok('two windows: a change made in one is not lost by applying in the other', read(CONFIRMED) == text)
    other.press(ENTER)
    other.see('> rack')         # not the line that takes the place of "Apply"
    other.press('q')
    other.ended()
    t.press(LEFT, 'q')
    t.ended()
    for env in ({'LC_ALL': 'es_ES.UTF-8'}, {'LC_TIME': 'xx_XX.UTF-8'}):
        t = Terminal(**env)
        t.see('all cables on')
        ok(f'a language that this machine does not have: {env}', '─┬─' in t.text())
        t.press('q')
        t.ended()
    t = Terminal(TERM='nonsense')
    t.see("isn't known here")
    ok('an unknown terminal: says what to do', 'TERM=xterm-256colorcable-lock' in ''.join(t.text().split()) and 'Traceback' not in t.text())
    t.ended()
    with open(CONFIRMED, 'wb') as o:
        o.write(b'broken\xff')
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('The saved copy of the settings is damaged.')
    t.press(ENTER)
    t.see('  nic2')
    ok('a damaged copy of the settings: the ports that are not locked are still there', True)
    t.apply()
    t.press(ENTER)
    t.see('Does everything still work?')
    t.press('y')
    t.see('all cables on')
    ok('a damaged copy of the settings: put right by applying', read(CONFIRMED) == read(FILE) != '')

    # The window, and a file edited by hand
    t.size(70, 20)
    t.see('Make this window bigger: 80 by 24, now 70 by 20')
    t.size(120, 40)
    t.see('all cables on')
    ok('a small window says so, a bigger one works', True)
    t.press('q')
    ok('q leaves', t.ended())
    right = read(FILE)
    open(FILE, 'w').write(right.replace('[91, 93]', '[91, 93, 94]'))
    t = Terminal()
    t.see('1 change not applied')
    t.apply()
    t.see('rack: anyone on VLAN 94')
    ok('the file edited by hand: its change is shown as not applied', True)
    t.press(ESC, 'q', 'y')
    t.ended()
    open(FILE, 'w').write(right.replace('[91, 93]', '[9000]'))
    t = Terminal()
    t.see('has a mistake')
    ok('a mistake in the file: said, with its line', 'line 5' in t.text())
    t.press(ENTER)
    t.see('all cables on')
    t.press('q')
    t.ended()
    ok('and the file is left as it is', '9000' in read(FILE))
    ok('without a terminal: says what to use', 'cable-lock status' in subprocess.run(['cable-lock'], capture_output=True, text=True, stdin=subprocess.DEVNULL).stderr)


def windows():
    """two windows at once, no answer, and what fails"""
    def open_vlan(w, v):
        w.go('switch')
        w.press(ENTER)
        w.go('VLAN 90')
        w.press(ENTER)
        w.see('Who may use each VLAN')
        w.go('Another VLAN')
        w.press(ENTER)
        w.type(str(v))
        w.see(f'VLAN {v}')
        w.on('Done')
        w.see('not applied')
        w.press(LEFT)

    def turn(w, on):
        w.go('Turn on' if on else 'Turn off')
        w.press(ENTER)
        w.see('Does everything still work?' if on else 'Turn cable-lock off?')
        if not on:
            w.press('y')
            w.see('○ off')

    locked()
    t = Terminal()
    t.see('right key')
    turn(t, False)
    turn(t, True)
    t.see('No answer in time: cable-lock is off again')
    ok('turned on without an answer: said as such, and still off', talk('nic1', SW) and '○ off' in t.text())
    t.press(ENTER)
    open_vlan(t, 91)
    t.apply()
    t.see('cable-lock is off: they are saved')
    t.press(ENTER)
    t.see('VLAN 90, 91')
    ok('a change after turning off in the same window: saved', '[90, 91]' in read(CONFIRMED) and 'another window' not in t.text())
    turn(t, True)
    t.press('y')
    t.see('all cables on')

    # The other window has changes of its own
    other = Terminal(CABLE_LOCK_SECONDS='30')
    other.see('all cables on')
    open_vlan(other, 92)
    other.go('Apply ')
    t.press('q')
    t.ended()
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('all cables on')
    open_vlan(t, 93)
    t.apply()
    t.press(ENTER)
    t.see('Does everything still work?')
    other.see('Does everything still work?')
    t.press('y')
    other.see('It was confirmed in another window.')
    ok('the changes of the other window: it says that they are gone', 'The other changes that you had here are gone.' in other.text() and ', 92' not in read(CONFIRMED))
    other.press(ENTER)
    other.see('all cables on')
    other.see('> switch')
    open_vlan(other, 94)
    other.apply()
    other.press(ENTER)
    other.see('Does everything still work?')
    t.see('Does everything still work?')
    t.press('y')
    other.see('It was confirmed in another window.')
    ok('its own change, confirmed in the other one: not called gone', 'gone' not in other.text() and '94' in read(CONFIRMED))
    other.press(ENTER, 'q')
    other.ended()

    # A yes in the window with other changes
    t.see('all cables on')
    other = Terminal(CABLE_LOCK_SECONDS='30')
    other.see('all cables on')
    open_vlan(t, 95)
    t.go('Test email')
    open_vlan(other, 96)
    other.apply()
    other.press(ENTER)
    t.see('Does everything still work?')
    t.press('y')
    t.see('Saved.')
    other.see('It was confirmed in another window.')
    ok('a yes to the change of another window: this one says that its own are gone', 'are gone' in t.text() and 'gone' not in other.text() and ', 95' not in read(CONFIRMED) and ', 96' in read(CONFIRMED))
    t.press(ENTER)
    t.see('q - quit')
    t.see('> Test email')       # not "Turn off", now that "Apply" is gone from above it
    other.press(ENTER)

    # Refused because a change waits, then a yes elsewhere
    other.see('all cables on')
    other.go('switch')
    other.press(ENTER)
    other.go('Rename')
    other.press(ENTER)
    other.type('uplink')
    other.see('uplink   nic1')
    other.press(LEFT)
    other.apply()
    other.see('These changes will be applied')
    open_vlan(t, 97)
    t.apply()
    t.press(ENTER)
    t.see('Does everything still work?')
    other.press(ENTER)
    other.see('A change is waiting for your answer')
    t.press('y')
    t.see('all cables on')
    other.press(ENTER)
    other.read(.5)
    ok('refused, then a yes elsewhere: the changes are still shown', '1 change not applied' in other.text())
    other.apply()
    other.see('The settings were changed in another window.')
    ok('and applying them says what happened', ', 97' in read(CONFIRMED) and 'uplink' not in read(CONFIRMED))
    other.press(ENTER, 'q')
    other.ended()

    # Turned off and on with changes: they stay
    turn(t, False)
    open_vlan(t, 98)
    turn(t, True)
    t.press('y')
    t.see('1 change not applied   ● all cables on')
    ok('turned on with changes: they stay', ', 98' not in read(CONFIRMED) and not talk('nic1', SW))
    t.apply()
    t.see('They are undone in 30 seconds unless')
    ok('the list says the time that there is', [change.how_long(s) for s in (60, 90, 120, 300)] == ['1 minute', '90 seconds', '2 minutes', '5 minutes'])
    subprocess.run(['cable-lock', 'off'], input='y\n', text=True, capture_output=True)
    t.press(ENTER)
    t.see('cable-lock is off: they are saved')
    ok('turned off elsewhere while the list is shown: the list again, with what happens now', ', 98' not in read(CONFIRMED) and 'VLAN 98' in t.text())
    t.press(ENTER)
    t.go('switch')
    t.see('VLAN 90, 91, 93, 94, 96')
    ok('and then saved', ', 98' in read(CONFIRMED))
    turn(t, True)
    t.press('y')
    t.see('all cables on')
    t.press('q')
    t.ended()

    # The command, answered in the menu
    for answer in ('n', 'y'):
        text = read(FILE)
        with open(FILE, 'w') as o:
            o.write(text.replace('90, ', '90, 70, ', 1) if answer == 'n' else text.replace('90, 70, ', '90, ', 1))
        c = subprocess.Popen(['cable-lock', 'apply'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {'CABLE_LOCK_SECONDS': '30'})
        t = Terminal()
        t.see('Does everything still work?')
        t.press('y')
        t.see('all cables on')
        out = c.communicate(answer + '\n', timeout=10)[0]
        ok(f'the command answered with {answer} after a yes in the menu: says so', 'confirmed in another window' in out and 'Undone' not in out and 'Too late' not in out and c.returncode == 0 and read(CONFIRMED) == read(FILE) != text) or print(out)
        t.press('q')
        t.ended()

    # A window that ended before the rules of its change loaded, and a yes in the menu
    text = read(FILE)
    with open(FILE, 'w') as o:
        o.write(text.replace('[90, ', '[90, 99, ', 1))
    c = subprocess.Popen(['cable-lock', 'apply'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {'CABLE_LOCK_SECONDS': '60'})
    t = Terminal(CABLE_LOCK_SECONDS='60')
    t.see('Does everything still work?')
    c.kill()
    c.communicate()
    p = change.pending()
    change.write(change.PENDING, json.dumps(p | {'loading': True}))
    t.read(1.5)
    ok('rules that never loaded: the menu does not ask if everything still works', 'The new rules are loading.' in t.text() and 'still work' not in t.text() and 'y - yes' not in t.text()) or print(t.text())
    top = t.text().splitlines()[0]
    ok('and the top line does not wait for a yes', 'loading the rules' in top and 'your yes' not in top) or print(top)
    t.press('y')
    t.read(1)
    ok('and a yes does nothing', 'The new rules are loading.' in t.text() and change.pending() and read(CONFIRMED) == text) or print(t.text())
    change.write(change.PENDING, json.dumps(p))
    t.see('Does everything still work?')
    change.write(change.PENDING, json.dumps(p | {'loading': True}))
    t.see('The new rules are loading.')
    t.press('n')
    t.see('Undone: the earlier rules are back.')
    ok('loaded after all: the question; and a no undoes them at any moment', not change.pending() and read(CONFIRMED) == text)
    t.press(ENTER, 'q', 'y')
    t.ended()

    # The command asks about a change that is undone in the menu, where another one waits by then
    for answer in ('y', 'n'):
        with open(FILE, 'w') as o:
            o.write(text.replace('[90, ', '[90, 99, ', 1))
        c = subprocess.Popen(['cable-lock', 'apply'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {'CABLE_LOCK_SECONDS': '60'})
        t = Terminal(CABLE_LOCK_SECONDS='60')
        t.see('Does everything still work?')
        t.press('n')
        t.see('Undone: the earlier rules are back.')
        t.press(ENTER)
        open_vlan(t, 89)
        t.apply()
        t.press(ENTER)
        t.see('Does everything still work?')
        out = c.communicate(answer + '\n', timeout=10)[0]
        t.read(1)
        ok(f'the command answered with {answer} when another change waits in the menu: that one still waits', 'another one waits' in out and c.returncode == 1 and 'Does everything still work?' in t.text() and read(CONFIRMED) == text) or print(out, t.text())
        t.press('n')
        t.see('Undone')
        t.press(ENTER, 'q', 'y')
        t.ended()
    # and where another one was even confirmed
    with open(FILE, 'w') as o:
        o.write(text.replace('[90, ', '[90, 99, ', 1))
    c = subprocess.Popen(['cable-lock', 'apply'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {'CABLE_LOCK_SECONDS': '60'})
    t = Terminal(CABLE_LOCK_SECONDS='60')
    t.see('Does everything still work?')
    t.press('n')
    t.see('Undone: the earlier rules are back.')
    t.press(ENTER)
    open_vlan(t, 89)
    t.apply()
    t.press(ENTER)
    t.see('Does everything still work?')
    t.press('y')
    t.see('all cables on')
    out = c.communicate('y\n', timeout=10)[0]
    ok('the command answered when another change was confirmed in the menu: not called its own', 'Other settings are in use now, confirmed in another window.' in out and 'It was confirmed' not in out and c.returncode == 1 and '89' in read(CONFIRMED)) or print(out)
    t.press('q')
    t.ended()
    for f in (FILE, CONFIRMED):
        with open(f, 'w') as o:
            o.write(text)
    sh('systemctl restart cable-lock')

    # A y that was typed before the question is no answer to it
    t = Terminal(CABLE_LOCK_SECONDS='60')
    t.see('all cables on')
    open_vlan(t, 88)
    t.apply()
    slow = ("mv /usr/sbin/nft /usr/sbin/nft.real; printf '#!/bin/sh\\nsleep 1\\nexec /usr/sbin/nft.real \"$@\"\\n' > /usr/sbin/nft; chmod +x /usr/sbin/nft")
    sh(slow)
    t.press(ENTER)
    t.see('Applying')
    t.press('y', 'y')
    ok('a y while the rules load: typed before the question', 'still work' not in t.text())
    t.see('Does everything still work?', 30)
    sh('mv /usr/sbin/nft.real /usr/sbin/nft')
    t.read(1.5)
    ok('and the question still waits', 'Does everything still work?' in t.text() and change.pending() and read(CONFIRMED) == text) or print(t.text())
    t.press('n')
    t.see('Undone: the earlier rules are back.')
    t.press(ENTER, 'q', 'y')
    t.ended()
    with open(FILE, 'w') as o:
        o.write(text.replace('[90, ', '[90, 99, ', 1))
    sh(slow)
    t = Terminal(command=('cable-lock', 'apply'), CABLE_LOCK_SECONDS='60')
    t.read(.8)
    t.press('y\n')
    ok('the same with the command: typed before the question', 'still work' not in t.text())
    t.see('Does everything still work?', 30)
    sh('mv /usr/sbin/nft.real /usr/sbin/nft')
    t.read(1.5)
    ok('and its question still waits', 'Saved' not in t.text() and change.pending() and read(CONFIRMED) == text) or print(t.text())
    t.press('n\n')
    t.see('Undone: the earlier rules are back.')
    t.ended()
    with open(FILE, 'w') as o:
        o.write(text)

    t = Terminal(CABLE_LOCK_SECONDS='30')

    # A device behind one that has no key check any more
    t.see('all cables on')
    t.go('switch')
    t.press(ENTER)
    t.go('sw ')
    t.press(ENTER)
    t.go('Behind which')
    t.press(ENTER)
    t.go('kvm')
    t.press(ENTER)
    t.see('Behind   kvm')
    t.press(ESC)
    t.go('kvm ')
    t.press(ENTER)
    t.go('Change how it')
    t.press(ENTER)
    t.see('show that it is itself?', 20)
    t.go('No key')
    t.press(ENTER)
    t.see('MAC only')
    t.press(ESC)
    t.go('sw ')
    t.press(ENTER)
    t.see('MAC      ' + X)
    ok('behind a device without a key check any more: cleared, since nothing would warn', 'Behind' not in t.text())
    t.press(ESC, LEFT)
    t.apply()
    t.press(ENTER)
    t.see('all cables on')

    # The rules fail after the settings are saved
    t.go('switch')
    t.press(ENTER)
    t.go('sw ')
    t.press(ENTER)
    t.go('Rename')
    t.press(ENTER)
    t.type('core')
    t.see('core')
    t.press(ESC, LEFT)
    t.apply()
    t.see('rename sw to core')
    sh('mv /usr/sbin/nft /usr/sbin/nft.gone')
    t.press(ENTER)
    t.see("It didn't work:")
    ok('the rules fail after saving: the reason, not another window', 'the settings were saved' in t.text() and 'another window' not in t.text())
    sh('mv /usr/sbin/nft.gone /usr/sbin/nft')
    t.press(ENTER)
    t.see('all cables on')
    ok('and the window shows what was saved', 'not applied' not in t.text() and 'core' in read(CONFIRMED))
    t.press('q')
    t.ended()

    # Turning off with a disk that can't be written to
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('all cables on')
    sh('mount --bind /var/lib/cable-lock /var/lib/cable-lock; mount -o remount,ro,bind /var/lib/cable-lock')
    t.go('Turn off')
    t.press(ENTER)
    t.see('Turn cable-lock off?')
    t.press('y')
    t.see("It didn't turn off as it should:")
    ok('turned off with a disk that can not be written to: open, and it says so', talk('nic1', SW))
    sh('umount /var/lib/cable-lock; systemctl restart cable-lock')
    t.press(ENTER)

    # Another kind of check, by hand
    t.press('q')
    t.ended()
    text = read(FILE)
    changed = text.replace('check = "ssh"', 'check = "certificate"')
    if changed == text:         # no device has a check any more: give one back, with an old key
        changed = text.replace('check = "none"', 'check = "ssh"\naddress = "192.0.2.20:22"', 1)
    with open(FILE, 'w') as o:
        o.write(changed)
    name = next(n for n, (d, _, _) in settings.devices(settings.parse(changed)).items() if d['check'] != 'none')
    os.makedirs('/etc/cable-lock/keys', exist_ok=True)
    with open(f'/etc/cable-lock/keys/{name}', 'w') as o:
        o.write('old\n')
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('not applied')
    t.apply()
    t.see(f'{name} keeps the key saved before')
    ok('another kind of check by hand: the menu says that the saved key stays', True)
    t.press(ESC, 'q', 'y')
    t.ended()
    with open(FILE, 'w') as o:
        o.write(text)

    # A damaged copy, and no
    with open(CONFIRMED, 'w') as o:
        o.write('broken')
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('The saved copy of the settings is damaged.')
    t.press(ENTER)
    t.apply()
    t.see('your yes, nothing stays locked.')
    t.on('Apply')
    t.see('Does everything still work?')
    ok('a damaged copy: the countdown says what no answer does', 'nothing stays locked' in ' '.join(l.split('│')[-1].strip() for l in t.text().splitlines()))
    t.press('n')
    t.see('Undone: the earlier rules can')
    ok('a damaged copy and no: says that nothing is locked', talk('nic1', SW) and 'nothing is locked now' in ' '.join(l.split('│')[-1].strip() for l in t.text().splitlines()))
    t.press(ENTER, 'q', 'y')
    t.ended()

    # The guided setup, while the settings are made elsewhere
    os.remove(FILE)
    os.remove(CONFIRMED)
    sh('systemctl restart cable-lock')
    talk('nic2', PC)
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('Which ports do you want to lock?')
    t.go('nic2')
    t.press(' ')
    t.on()
    t.see('A name for this cable')
    t.type('mine')
    t.see('Which devices belong on mine?')
    t.on('Continue without a device')
    t.see('Who may use each VLAN of nic2?')
    t.go('Another VLAN')
    t.press(ENTER)
    t.type('90')
    t.see('VLAN 90    anyone')
    t.on()
    t.see('Send a test email?')
    t.go('Not now')
    t.press(ENTER)
    t.see('mine')
    t.see('These changes will be applied')
    locked()
    os.remove(CONFIRMED)
    c = subprocess.Popen(['cable-lock', 'apply'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, env=os.environ | {'CABLE_LOCK_SECONDS': '30'})
    for _ in range(50):
        if os.path.exists('/run/cable-lock/pending.json'):
            break
        time.sleep(.1)
    t.press(ENTER)
    t.see('A change is waiting for your answer')
    c.communicate('y\n', timeout=10)
    t.press(ENTER)
    t.see('Send a test email?')
    t.go('Not now')
    t.press(ENTER)
    t.see('The settings were changed in another window.')
    t.press(ENTER)
    t.see('all cables on')
    s = settings.parse(read(CONFIRMED))['cable']
    ok('the guided setup does not replace settings made meanwhile', list(s) == ['switch'] and 'not applied' not in t.text() and 'Test email' in t.text())
    t.press('q')
    t.ended()


def limits():
    """long lists, ports that go, and going back"""
    locked()
    right = read(CONFIRMED)
    with open(FILE, 'w') as o:
        o.write(right.replace('[90]', str([90, *range(101, 121)])))
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('20 changes not applied')
    t.apply()
    t.see('These changes will be applied')
    first = 'anyone on VLAN 101' in t.text() and 'more ↓' in t.text() and 'more ↑' not in t.text()
    ok('Apply is further down: the last line says that Enter shows more', 'Enter - show more' in t.text())
    t.press(ENTER)
    t.see('more ↑')
    ok('Enter applies only when Apply is in sight: it shows more first', 'These changes will be applied' not in t.text() and 'Does everything' not in t.text())
    t.press(*[DOWN] * 40)
    t.see('unless you confirm')
    ok('Apply in sight: Enter chooses it', 'Enter - choose' in t.text() and 'VLAN 101' not in t.text())
    ok('a list longer than the window: from its start, and up and down move through it', first and 'more ↑' in t.text() and 'more ↓' not in t.text() and 'VLAN 101' not in t.text())
    t.press(ESC, 'q', 'y')
    t.ended()
    with open(FILE, 'w') as o:
        o.write(right)

    # One line to choose, at the top of a long list
    t = Terminal(command=[sys.executable, '-c', f'''import sys; sys.path[:0] = {sys.path!r}
from cable_lock.screen import Row, run
run(lambda ui: ui.pick([Row('the only one', 1), *(Row(f'line {{i}}') for i in range(60))]))'''])
    t.see('the only one')
    t.press(*[DOWN] * 25)
    t.see('Enter - show more')
    gone = 'the only one' not in t.text()
    t.press(ENTER)
    t.see('Enter - choose')
    back = 'the only one' in t.text()
    t.press(ENTER)
    ok('the line to choose is further up: Enter goes back to it, and then chooses it', gone and back and t.ended())

    # Another device in its place, on another VLAN
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('right key')
    t.press(ENTER)
    t.go('sw ')
    t.press(ENTER)
    t.go('Replace it')
    t.press(ENTER)
    t.see('takes the place of sw')
    t.go('Type its MAC')
    t.press(ENTER)
    t.type(PC)
    t.see('On which VLAN?')
    t.type('20')
    t.see('show that it is itself?', 20)
    t.press(' ')
    t.read(.5)
    ok('the space bar is no way back', 'show that it is itself?' in t.text())
    t.go('No key')
    t.press(ENTER)
    t.see(f'MAC      {PC}')
    ok('replaced by a typed one: on the VLAN that was typed', 'Network  VLAN 20' in t.text())
    t.press(ESC)

    # The same key chosen again is no change
    t.go('kvm ')
    t.press(ENTER)
    t.go('Change how it')
    t.press(ENTER)
    t.see('show that it is itself?', 20)
    t.go('SSH key at 192.0.2.20:22')
    t.press(ENTER)
    t.see('kvm shows its SSH key')
    t.press(ENTER)
    t.see('MAC      ' + KVM)
    t.press(ESC, LEFT)
    t.apply()
    t.see('These changes will be applied')
    ok('the key that was saved already: no new key', 'new key' not in t.text() and f'sw: MAC {X} to {PC}' in t.text())

    # A no in the other window
    other = Terminal()
    other.see('all cables on')
    t.press(ENTER)
    t.see('Does everything still work?')
    other.see('Does everything still work?')
    other.press('n')
    t.see('It was undone elsewhere: the earlier rules are back.')
    ok('a no in another window: not called no answer', True)
    other.press(ENTER, 'q')
    other.ended()
    t.press(ENTER)

    # A port that goes into a bond while it is open, and one of a bridge that hides VLANs
    t.go('nic3')
    t.press(ENTER)
    t.go('Lock it')
    sh('ip link set nic3 down; ip link set nic3 master bond0')
    t.see('in a bond: not supported')
    t.press(ENTER)
    t.read(1)
    ok('a port that can not be locked any more: no questions about it', 'A name for this cable' not in t.text() and 'Test email' in t.text())
    sh('ip link set nic3 nomaster; ip link add vmbr9 type bridge; ip link set vmbr9 up; ip link set nic3 master vmbr9; ip link set nic3 up')
    top = t.text().splitlines()[0]          # with how many changes there are
    for named in (False, True):
        t.go('nic3')
        t.see('vmbr9')
        t.press(ENTER)
        t.go('Lock it')
        t.press(ENTER)
        t.see('A name for this cable')
        if named:
            t.press(ENTER)
            t.see('Which devices belong on nic3?')
            t.press(ESC, ESC)
            t.see('Stop locking nic3?')
            t.press('y')
        else:
            t.press(ESC)
        t.see('q - quit')
    ok('a port half-way to locked: leaving asks only if something was answered', 'nic3   not locked' in t.text() and t.text().splitlines()[0] == top) or print(t.text())
    t.go('nic3')
    t.see('vmbr9')
    t.press(ENTER)
    t.go('Lock it')
    t.press(ENTER)
    t.see('A name for this cable')
    t.press(ENTER)
    t.see('Which devices belong on nic3?')
    t.press(ESC, ESC)
    t.see('Stop locking nic3?')
    t.press('n', ENTER)
    t.see('Which devices belong on nic3?')
    ok('a port locked from the menu: Esc at its first question asks before leaving', True)
    t.press('q')
    t.see('Stop locking nic3?')
    t.press('y')
    t.see('q - quit')
    ok('a port locked from the menu: q stops it, and the menu stays open', 'nic3   not locked' in t.text() and t.text().splitlines()[0] == top) or print(t.text())
    t.press(ENTER, ENTER)
    t.see('A name for this cable')
    t.press(ENTER)
    t.see('Which devices belong on nic3?')
    ok('a bridge that hides VLANs: said where the devices are chosen', "vmbr9 doesn't keep VLANs" in t.text())
    t.go('Continue without a device')
    t.press(' ')
    t.read(.3)
    stays = 'Which devices belong on nic3?' in t.text()
    t.press(ENTER)
    t.see('Who may use each VLAN of nic3?')
    t.press(ENTER)
    t.see('Which VLAN may anyone use?')
    t.type('0')
    t.see('untagged   anyone')
    t.on()
    t.see('not applied yet')
    ok('a port without devices: locked with only a VLAN for anyone', stays and 'none' in t.text() and 'untagged' in t.text())
    t.press(LEFT)
    t.go('Turn off')
    t.press(RIGHT)
    t.read(.3)
    ok('the menu: right only goes to the other column', 'Turn cable-lock off?' not in t.text())
    for line, there in (('switch', 'Unlock this cable'), ('nic2', 'Lock it')):
        t.go(line)
        t.press(RIGHT)
        t.go(there)
        t.press(LEFT)
        t.see('q - quit')
    ok('the menu: right goes into a cable and into a free port, left comes back', True)
    t.press('q', 'y')
    t.ended()

    # More to say than fits in the top line
    names = ['office-switch-upstairs', 'living-room-access-point', 'garage-camera-recorder']
    s = {'cable': {n: {'port': f'nic{i}', 'open_vlans': [90], 'device': {}} for i, n in enumerate(names, 1)}}
    with open(CONFIRMED, 'w') as o:
        o.write(settings.text(s))
    with open(FILE, 'w') as o:
        o.write(settings.text(s))
    sh('systemctl restart cable-lock; nft delete table netdev cable-lock')
    t = Terminal(columns=85)
    t.see('● off: office-switch')
    ok('a long state is cut, not left out, and the title stays whole', '…' in t.text().splitlines()[0] and t.text().startswith(' CableLock PVE  ●'))
    t.press('q')
    t.ended()

    # The guided setup: a port that was not meant, a device seen on another VLAN later, and back from the summary
    os.remove(FILE)
    os.remove(CONFIRMED)
    sh('systemctl restart cable-lock')
    talk('nic2', X)
    t = Terminal(CABLE_LOCK_SECONDS='30')
    t.see('Which ports do you want to lock?')
    t.go('nic1')
    t.press(' ')
    t.on()
    t.see('A name for this cable')
    t.type('switch')
    t.see('Which devices belong on switch?')
    t.press(ESC)
    t.see('A name for this cable')
    t.press(ESC)
    t.see('Which ports do you want to lock?')
    t.go('nic1')
    t.press(' ')
    t.go('nic2')
    t.press(' ')
    t.on()
    t.see('nic2: vmbr1')
    t.type('switch')
    t.see('Which devices belong on switch?')
    ok('a name given to a port that was unchosen is free again', True)
    t.go(X)
    t.press(ENTER)
    t.see('Continue with 1 device')
    t.press(' ')
    t.see('Continue without a device')
    ok('Enter and the space bar choose a device, and stay', 'Which devices belong on switch?' in t.text())
    t.press(ENTER)
    talk('nic2', X, 20, '198.51.100.40')
    t.go('Look again')
    t.press(ENTER)
    t.see(X)
    t.on()
    t.see('A name for this device.')
    t.type('box')
    t.see('Who may use each VLAN of nic2?')
    ok('a VLAN seen after the device was chosen counts', 'VLAN 20    only box' in t.text() and 'untagged   only box' in t.text())
    t.on()
    t.see('show that it is itself?', 20)
    t.go('No key')
    t.press(ENTER)
    t.see('Send a test email?')
    t.go('Not now')
    t.press(ENTER)
    t.see('These changes will be applied')
    t.press(ESC)
    t.see('Send a test email?')
    t.press(ESC)
    t.see('show that it is itself?', 20)
    t.press(ESC)
    t.see('Who may use each VLAN of nic2?')
    t.press(ESC)
    t.see('Which devices belong on switch?')
    t.press(ESC)
    t.see('A name for this cable')
    t.press(ENTER)
    t.see('Which devices belong on switch?')
    ok('back from the summary to the name: its own name is not taken', True)
    t.press('\x03')
    t.ended()


{'setup': setup, 'change': changes, 'windows': windows, 'limits': limits}[sys.argv[1]]()
print(f'RESULT {good} of {good + bad}')
sys.exit(bool(bad))
