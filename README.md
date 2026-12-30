<img src=".github/logo.svg" alt="" width="96">

# CableLock PVE

For Proxmox Virtual Environment: each network cable of the machine lets in only the devices that you choose. If somebody unplugs your NAS and connects a laptop there, the laptop gets nothing. An email warns when a device no longer shows its own key: a MAC address can be copied, a key can't.

```
 CableLock PVE                                                  ● all cables on
─────────────────────────┬──────────────────────────────────────────────────────
  Cables                 │ switch   nic1   on   214 dropped
> switch          ●      │
  ap              ●      │ Devices
  nas             ● key  │ sw-main              untagged       right key
  nic2            ○      │ kvm                  untagged       right key
                         │ laptop               VLAN 20        MAC only
  Test email             │ Add a device
  Turn off               │
                         │ Open to anyone
                         │ VLAN 90
                         │
                         │ Rename
                         │ Unlock this cable
```

## Install

It needs Proxmox VE 9. In the Shell of the machine:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/hfustercabre/cablelock-pve/main/install.sh)"
```

[install.sh](install.sh) is short: it downloads the latest package, compares its checksum and installs it with `apt`. The same line updates it. Without the script:

```bash
wget -O /root/cable-lock.deb https://github.com/hfustercabre/cablelock-pve/releases/latest/download/cable-lock.deb
```

```bash
apt install /root/cable-lock.deb
```

The checksum catches a damaged download, not somebody who takes over the GitHub account.

Installing locks nothing. Run `cable-lock`, and it asks which ports to lock, which devices belong on each, who may use each VLAN and how to check each device's key.

## You can't lock yourself out by accident

New rules undo themselves after 2 minutes unless you say that everything still works. That holds too if the window closes, the connection drops or the machine restarts. The countdown can't notice what you don't: a device that was off is still blocked after your yes.

An update keeps your settings and doesn't count down: the new version's rules load at once, unless a change is waiting for your answer. Then it says what to run after it.

## What it does

- **On a locked cable** a device passes on its own VLANs, and anyone on the VLANs that you open, such as a guest network. Everything else is dropped as it comes in. Ports that you don't lock stay as they are.
- **Every 4 minutes** it asks each device for its SSH key or its certificate and compares it with the saved one. A UniFi device shows neither, so UniFi is asked whether it is online.
- **An email** goes to `root`, through the notifications of Proxmox, after 4 failed checks, and again each day while it keeps failing. Nothing is blocked because of a key.
- **Grafana:** if `node_exporter` is installed, the results are written for it. The dashboard is `/usr/share/doc/cable-lock/grafana.json`; its panel Rules also needs the systemd collector of `node_exporter`.

## What it doesn't do

- A VLAN that you open to anyone is open to whoever connects to that cable. On an access point's cable those are usually the ones of the Wi-Fi.
- It drops what comes in, not what goes out: a stranger on the cable can still hear what the machine sends to everybody.
- A copied MAC passes until the key check notices it, up to about 16 minutes later, or 22 after the machine starts. With "MAC only" nothing notices it.
- The key check proves that the real device still answers, not that it is alone on the cable. Nobody notices a copied MAC while the real device stays connected behind the stranger's machine or, with UniFi, anywhere else. Nor one that is unplugged before each check.
- The cables are open for a moment when the machine starts and shuts down. They also stay open if the rules can't load: then you get an email.
- It drops frames with two VLAN tags (QinQ), also from known devices.
- A device needs a fixed address for its key check. If the address changes, you get an email.
- A device that renews its certificate by itself gives an email at each renewal: use its SSH key instead, or "MAC only".
- Bonds and Open vSwitch are not supported.
- If the network card of a locked cable has virtual functions (SR-IOV), what they receive goes around the rules: don't give one to a VM.
- It never changes the network of Proxmox, its firewall, or your switches.

## Commands

| Command | What |
|---|---|
| `cable-lock` | the menu |
| `cable-lock status` | what is locked, and how its devices are |
| `cable-lock apply` | use `/etc/cable-lock/settings.toml` after editing it by hand |
| `cable-lock learn NAME` | accept the key that a device shows now |
| `cable-lock off`, `cable-lock on` | unlock everything, also after a restart, and lock it again |

`apt remove cable-lock` unlocks everything and keeps your settings. Installed again, it stays off until `cable-lock on`. `apt purge cable-lock` deletes them too.

If you can't reach the machine over the network, use its screen and keyboard: `cable-lock off`.

## The settings file

```toml
[cable.switch]
port = "nic1"
open_vlans = [90]            # anyone may use these

[cable.switch.device.sw-main]
mac = "02:00:00:00:00:10"
check = "unifi"              # ssh, certificate, unifi or none
address = "192.0.2.5:11443"  # UniFi's, not the switch's

[cable.switch.device.kvm]
mac = "02:00:00:00:00:20"
check = "ssh"
address = "192.0.2.20:22"

[cable.switch.device.laptop]
mac = "02:00:00:00:00:30"
vlans = [20]                 # one or several; 0, or no line: untagged
behind = "sw-main"           # it only reaches this cable through that device
check = "none"
```

The menu writes this file again when it saves, so comments added by hand are lost.

## Tests

`tests/run.sh` runs everything in containers of Debian 13, with pretend cables. It needs Docker, and touches nothing of the machine it runs on.

## Licence

MIT. CableLock PVE is an independent project: Proxmox Server Solutions GmbH, who own the registered trademark Proxmox®, neither make nor endorse it.
