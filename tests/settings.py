"""The settings file: what is refused, with its line, and what is written comes back the same."""
import os
import subprocess
import sys

sys.path.insert(0, '/usr/lib/cable-lock')
from cable_lock import settings     # noqa: E402

GOOD = '''[cable.switch]
port = "nic1"
open_vlans = [90]

[cable.switch.device.sw-main]
mac = "02:00:00:00:00:10"
check = "unifi"
address = "192.0.2.5:11443"

[cable.switch.device.kvm]
mac = "02:00:00:00:00:20"
check = "ssh"
address = "192.0.2.20:22"

[cable.switch.device.laptop]
mac = "02:00:00:00:00:30"
vlans = [20]
behind = "sw-main"

[cable.nas]
port = "nic2"

[cable.nas.device.nas]
mac = "02:00:00:00:00:40"
'''
good = bad = 0


def ok(what, x):
    global good, bad
    good, bad = good + bool(x), bad + (not x)
    print('OK ' if x else 'BAD', what)


def change(a, b, times=1):
    assert GOOD.count(a) >= 1, a
    return GOOD.replace(a, b, times)


# what is wrong: (the file, what the reason says, its line)
WRONG = [
    (change('"nic1"', '"nic1'), 'line 2', None),
    (change('00:10', '00:1'), 'not a MAC', 6),
    (change('02:00:00:00:00:10', '03:00:00:00:00:10'), 'one device', 6),
    (change('02:00:00:00:00:10', '00:00:00:00:00:00'), 'one device', 6),
    (change('02:00:00:00:00:20', '02:00:00:00:00:10'), 'same MAC', 11),
    (change('"nic2"', '"nic1"'), 'already the port', 21),
    (change('"nic2"', '"nic2; drop"'), 'not the name of a port', 21),
    (change('"nic2"', '"../nic2"'), 'not the name of a port', 21),
    (change('"nic2"', '5'), 'not the name of a port', 21),
    (change('port = "nic2"\n', ''), 'port is missing', 20),
    (change('open_vlans = [90]', 'open_vlan = [90]'), 'unknown word', 3),
    (change('open_vlans = [90]', 'open_vlans = 90'), 'list of VLANs', 3),
    (change('open_vlans = [90]', 'open_vlans = [4095]'), 'list of VLANs', 3),
    (change('[20]', '[true]'), 'list of VLANs', 17),
    (change('[20]', '[]'), 'at least one', 17),
    (change('"ssh"', '"shh"'), 'ssh, certificate', 12),
    (change('address = "192.0.2.20:22"\n', ''), 'needs an address', 10),
    (change('192.0.2.20:22', '192.0.2.20'), 'with its port', 13),
    (change('192.0.2.20:22', '192.0.2.20:99999'), 'with its port', 13),
    (change('192.0.2.20:22', '-oProxyCommand=x:22'), 'with its port', 13),
    (change('behind = "sw-main"', 'behind = "nas"'), 'not a device of this cable', 18),
    (change('behind = "sw-main"', 'behind = "laptop"'), 'in a circle', 18),
    (change('check = "unifi"', 'check = "none"'), 'nothing would warn', None),
    (change('device.kvm', 'device."kv m"'), 'a name has', 10),
    (change('device.kvm', 'device."kvm\\n"'), 'a name has', None),
    (change('device.kvm', 'device."../kvm"'), 'a name has', None),
    (change('device.kvm', 'device.cable-lock'), 'taken by the program', 10),
    (change('device.kvm', 'device.nas'), 'another device has this name', None),
    (change('cable.nas]', 'cable."n a s"]'), 'a name has', None),
    (GOOD + '[cable.empty]\nport = "nic3"\n', 'nobody could use this cable', 25),
    (GOOD + 'device = 3\n', 'unknown word', 25),
    ('cables = 1\n', 'unknown word', None),
    ('cable = 1\n', 'a section is needed', None),
]


def loaded():
    return subprocess.run(['nft', '-s', 'list', 'ruleset'], capture_output=True, text=True).stdout


os.makedirs('/etc/cable-lock', exist_ok=True)
os.makedirs('/var/lib/cable-lock', exist_ok=True)
open('/var/lib/cable-lock/confirmed.toml', 'w').write(GOOD)
subprocess.run('ip link add nic1 type dummy; ip link add nic2 type dummy; systemctl restart cable-lock', shell=True, check=True)
before, refused = loaded(), 0
ok('the rules of a right file load', 'cable-switch' in before)
for text, why, line in WRONG:
    open(settings.FILE, 'w').write(text)
    r = subprocess.run(['cable-lock', 'apply'], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    x = r.returncode == 1 and why in r.stderr and (line is None or f'line {line}: ' in r.stderr) and len(r.stderr.splitlines()) == 1
    refused += x
    if not x:
        print('BAD not refused as expected:', why, line, repr(r.stderr[:300]), r.stdout[:200])
ok(f'refused: {refused} of {len(WRONG)} wrong files, rules unchanged', refused == len(WRONG) and loaded() == before)
s = settings.parse(GOOD)
ok('written and read again: the same', settings.parse(settings.text(s)) == s)
ok('a MAC as other systems write it', settings.parse(change('02:00:00:00:00:10', '02-00-00-00-00-1A'))['cable']['switch']['device']['sw-main']['mac'] == '02:00:00:00:00:1a')
ok('the order of the file and its empty lines change no rule', settings.passes(settings.parse(change('[20]', '[20, 20]'))) == settings.passes(s))
new = settings.parse(change('device.kvm', 'device.kvm2').replace('[90]', '[10]').replace('00:40', '00:41').replace('"nic2"', '"nic3"').replace('behind = "sw-main"\n', ''))
said = settings.changes(s, new)
ok(f'the changes, as the user reads them {said}', said == ['nas: unlock nic2', 'switch: anyone on VLAN 10', 'switch: VLAN 90 only for its devices', 'switch: rename kvm to kvm2',
                                                      'laptop: behind no other device', 'nas: lock nic3', 'nas: add nas, 02:00:00:00:00:41, untagged, MAC only'])
ok('a new device: said what it is behind', 'switch: add laptop, 02:00:00:00:00:30, VLAN 20, MAC only, behind sw-main' in settings.changes({'cable': {}}, s))
one = settings.parse(GOOD.split('[cable.nas]')[0].replace('behind = "sw-main"\n', ''))
two = settings.parse('[cable.switch]\nport = "nic1"\n[cable.switch.device.kvm]\nmac = "02:00:00:00:00:30"\n')
ok('a device with the MAC of one that is gone, under a name that was there: not that one renamed', settings.same_devices(one, two) == {} and settings.same_devices(one, settings.parse(settings.text(two).replace('.kvm', '.box'))) == {'box': 'laptop'})
ok('nor one that is on another port now', settings.same_devices(one, settings.parse(settings.text(two).replace('.kvm', '.box').replace('nic1', 'nic3'))) == {})
ok('a new device: said how it is checked', 'switch: add kvm, 02:00:00:00:00:20, untagged, check ssh at 192.0.2.20:22' in settings.changes({'cable': {}}, s))
ok('no changes, nothing said', settings.changes(s, s) == [])
print(f'RESULT {good} of {good + bad}')
sys.exit(bool(bad))
