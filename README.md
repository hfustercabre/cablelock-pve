<h1 align="center">
  <img src=".github/logo.svg" alt="" width="96" height="96">
  <br>CableLock PVE
</h1>
<p align="center"><strong>Each network cable of your Proxmox machine lets in only its own devices.</strong></p>
<p align="center">
  <a href="https://github.com/hfustercabre/cablelock-pve/releases/latest"><img src="https://img.shields.io/github/v/release/hfustercabre/cablelock-pve" alt="Latest release"></a>
  <a href="https://github.com/hfustercabre/cablelock-pve/releases"><img src="https://img.shields.io/github/downloads/hfustercabre/cablelock-pve/total" alt="Downloads"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Proxmox%20VE-9-blue" alt="For Proxmox VE 9"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/hfustercabre/cablelock-pve" alt="License"></a>
</p>
<p align="center">
  <a href="https://buymeacoffee.com/hfustercabre"><img src=".github/images/buy-me-a-coffee.svg" alt="Buy me a coffee" height="32"></a>
</p>

## What is CableLock PVE?

If somebody unplugs your NAS and connects a laptop there, the laptop gets nothing. You choose which devices may use each cable of the machine, and an email warns you when one no longer shows its own key: a MAC address can be copied, a key can't.

```
 CableLock PVE                                                  ● all cables on
─────────────────────────┬──────────────────────────────────────────────────────
  Cables                 │ office   eno1   on   214 dropped
> office          ●      │
  camera          ●      │ Devices
  backup          ● key  │ sw-office            untagged       right key
  eno4            ○      │ ap-lobby             VLAN 30        right key
                         │ printer              VLAN 30        MAC only
  Test email             │ Add a device
  Turn off               │
                         │ Open to anyone
                         │ VLAN 70
                         │
                         │ Rename
                         │ Unlock this cable
```

- **Cable by cable:** each one lets in the devices you chose, on their own VLANs. The ports you don't lock stay as they are.
- **Checks who it is:** every 4 minutes it compares the devices' SSH keys or certificates with the saved ones.
- **Tells you:** an email when a device fails its checks, and a Grafana dashboard if you use it.
- **Hard to lock yourself out:** new rules undo themselves after 2 minutes unless you say that everything still works.
- **Leaves the rest alone:** it never changes Proxmox's network, its firewall or your switches.

> [!IMPORTANT]
> If you ever can't reach the machine over the network, use its screen and keyboard: `cable-lock off` unlocks everything.

## Contents

- [Install](#install)
- [You can't lock yourself out by accident](#you-cant-lock-yourself-out-by-accident)
- [What it does](#what-it-does)
- [What it doesn't do](#what-it-doesnt-do)
- [Commands](#commands)
- [The settings file](#the-settings-file)
- [Support CableLock PVE](#support-cablelock-pve)
- [Contributing](#contributing)
- [Security](#security)
- [License](#license)

## Install

It needs Proxmox VE 9; it was tried on 9.3. In the Shell of the machine:

```bash
bash -c "$(curl -fsSL https://github.com/hfustercabre/cablelock-pve/releases/latest/download/install.sh)"
```

[install.sh](install.sh) is short: it downloads the latest package, compares its checksum and installs it with `apt`. The same line updates it.

<details>
<summary>Without the script</summary>

```bash
cd /root && curl -fsSL --remote-name-all https://github.com/hfustercabre/cablelock-pve/releases/latest/download/cable-lock.deb{,.sha256} && sha256sum -c cable-lock.deb.sha256
```

```bash
apt install /root/cable-lock.deb
```

From the version after 0.2.1 on, GitHub's own tool, [`gh`](https://cli.github.com), tells on any computer whether a package you downloaded was built here, from this code:

```bash
gh attestation verify cable-lock.deb -R hfustercabre/cablelock-pve
```

</details>

The checksum catches a damaged download, not somebody who takes over the GitHub account.

Installing locks nothing. Run `cable-lock`, and it asks which ports to lock, which devices belong on each, who may use each VLAN and how to check each device's key.

A port is known by its name, such as `eno1`, and an update of Proxmox can change those names. If another port takes that name, the lock moves to it, and no email says so. Proxmox's own `pve-network-interface-pinning` gives them names that stay: use it, and restart, before you lock. If a name changes later, unlock that cable and lock it again, or change its `port` in the settings file and run `cable-lock apply`, which keeps its devices and their keys.

## You can't lock yourself out by accident

New rules undo themselves after 2 minutes unless you say that everything still works. That holds too if the window closes, the connection drops or the machine restarts. The countdown can't notice what you don't: a device that was off is still blocked after your yes.

An update keeps your settings and doesn't count down: the new version's rules load at once, unless a change is waiting for your answer. Then it says what to run after it.

## What it does

- **On a locked cable** a device passes on its own VLANs, and anyone on the VLANs that you open, such as a guest network. Everything else is dropped as it comes in. Ports that you don't lock stay as they are.
- **Every 4 minutes** it asks each device for its SSH key or its certificate and compares it with the saved one. If a device shows an SSH key, choose that one. Some UniFi devices, such as small switches, show neither: for those, UniFi is asked whether they are online. Asking UniFi needs a UniFi console or UniFi OS Server, and an API key that you make there and give in the menu. It is saved for `root` only.
- **An email** goes to `root`, through the notifications of Proxmox, after 4 failed checks, and again each day while it keeps failing. Nothing is blocked because of a key. Send the test email from the menu once, to see that it arrives and not as spam.
- **Grafana:** if Debian's package `prometheus-node-exporter` is installed, the results are written for it. The dashboard is `/usr/share/doc/cable-lock/grafana.json`; its panel Rules also needs the systemd collector of `node_exporter`.

## What it doesn't do

- A VLAN that you open to anyone is open to whoever connects to that cable. On an access point's cable those are usually the ones of the Wi-Fi.
- It drops what comes in, not what goes out: a stranger on the cable can still hear what the machine sends to everybody.
- A copied MAC is never blocked. The key check emails you about it, up to about 16 minutes later, or 22 after the machine starts. With "MAC only" nothing notices it.
- No email comes when a stranger is blocked, nor when a device is only unplugged. The menu and Grafana show how much was dropped.
- The key check proves that the real device still answers, not that it is alone on the cable. Nobody notices a copied MAC while the real device stays connected behind the stranger's machine or, with UniFi, anywhere else. Nor one that is unplugged before each check.
- The cables are open for a moment when the machine starts and shuts down. They also stay open if the rules can't load: then you get an email. They are also open for a moment when Debian's `nftables` service starts, reloads or stops, as it empties all rules. If you empty them yourself (`nft flush ruleset`), run `systemctl reload-or-restart cable-lock`.
- It drops frames with two VLAN tags (QinQ), also from known devices.
- A device needs a fixed IPv4 address, or a name, for its key check. If it is on its cable but no longer answers there, you get an email.
- The key check is for devices that are always on. One that sleeps can give false warnings: use "MAC only" for it.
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

## The settings file

```toml
[cable.office]
port = "eno1"
open_vlans = [70]            # anyone may use these

[cable.office.device.sw-office]
mac = "02:00:00:00:00:10"
check = "ssh"                # ssh, certificate, unifi or none
address = "192.0.2.2:22"

[cable.office.device.ap-lobby]
mac = "02:00:00:00:00:20"
vlans = [30]                 # one or several; 0, or no line: untagged
behind = "sw-office"         # it only reaches this cable through that device
check = "unifi"
address = "192.0.2.5:443"    # UniFi's, not the access point's

[cable.office.device.printer]
mac = "02:00:00:00:00:30"
vlans = [30]
behind = "sw-office"
check = "none"
```

The menu writes this file again when it saves, so comments added by hand are lost.

## Support CableLock PVE

CableLock PVE is free. If it helps you and you'd like to say thanks, you can buy me a coffee.

<p align="center">
  <a href="https://buymeacoffee.com/hfustercabre"><img src=".github/images/buy-me-a-coffee.svg" alt="Buy me a coffee" height="32"></a>
</p>

## Contributing

Ideas, reports and pull requests are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) says how, and how to run the tests.

## Security

Report a security problem privately, as [SECURITY.md](SECURITY.md) says, not in an issue.

## License

Copyright (C) 2026 Héctor Fuster Cabré. [GNU General Public License, version 3](LICENSE); 0.1.0 was MIT.

CableLock PVE is an independent project: Proxmox Server Solutions GmbH, who own the registered trademark Proxmox®, neither make nor endorse it.
